"""跨 Agent 会话蒸馏草案：预览、提交、人工确认落地（C §6.2 / §6.6 D7–D8）。

- 预览 / 提交复用 ``kwey.session.distill`` 的校验与提取，不新增 contract 工具。
- 确认入口与值班提案共用同一人工审批边界，但改为两步：先返回
  ``409 confirm_required``（动作清单 / version / build_hash），人类显式
  ``confirm=true`` 后才由服务端签发一次性 grant（仍绑定 draft_id + version +
  build_hash），随后消费并落盘；旧的原生桥 grant 路径保持兼容。
- 批准后由 ``approve_draft`` 经 VaultService 统一写路径创建最小证据笔记与
  蒸馏笔记；状态机 pending_review → approved / rejected / expired 幂等。
- 过期草案在读取时即清理引用段，之后不可恢复、不可批准。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.agent import session_distill as sd
from app.api import deps
from app.api.guard import require_token
from app.duty.approval import GrantError

router = APIRouter(prefix="/api/session", tags=["session"])


class DraftSubmitRequest(BaseModel):
    payload: Dict[str, Any]


class DraftDecisionRequest(BaseModel):
    decision: str
    version: Optional[int] = None
    build_hash: str = ""
    reason: str = ""
    approval_grant: Optional[str] = None
    # 两步确认：显式人工确认后由服务端签发一次性 grant。
    confirm: bool = False


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "data": data, "message": "ok"}


def _root():
    return deps.require_vault().paths.root


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, sd.DraftNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, sd.DraftStateError):
        return HTTPException(status_code=exc.code, detail=str(exc))
    if isinstance(exc, sd.DistillError):
        return HTTPException(status_code=400, detail=f"会话输入校验失败: {exc}")
    if isinstance(exc, GrantError):
        return HTTPException(status_code=exc.code, detail=str(exc))
    return HTTPException(status_code=500, detail=f"会话蒸馏错误: {exc}")


def _confirm_required(context: Dict[str, Any], *, message: str) -> JSONResponse:
    """409 + 确认预览：此时尚未创建任何笔记。"""
    build_hash = str(context.get("proposal_hash") or "")
    data = {
        "confirm_required": True,
        "actions": list(context.get("actions") or []),
        "version": context.get("version"),
        "proposal_hash": build_hash,
        "build_hash": build_hash,
        "draft_id": str(context.get("draft_id") or ""),
    }
    return JSONResponse(
        status_code=409, content={"code": 409, "data": data, "message": message}
    )


# ---------------------------------------------------------------------- 预览 / 草案
@router.post("/drafts/preview")
async def preview_draft(req: DraftSubmitRequest, request: Request):
    """纯计算预览：返回候选 / 来源 / 遗漏 / build_hash，不落盘、不产生 draft_id。"""
    require_token(request, "read")
    try:
        return _ok(sd.preview(req.payload))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.post("/drafts")
async def submit_draft(req: DraftSubmitRequest, request: Request):
    """持久提交：写 .kwey 控制文件并返回待审 draft_id（幂等）。"""
    require_token(request, "write")
    try:
        return _ok(sd.create_draft(_root(), req.payload))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.get("/drafts")
async def list_drafts(
    request: Request,
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    require_token(request, "read")
    try:
        rows = sd.list_drafts(_root(), status=status, limit=limit)
        return _ok({"drafts": rows, "total": len(rows)})
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.get("/drafts/{draft_id}")
async def draft_detail(draft_id: str, request: Request):
    require_token(request, "read")
    try:
        draft = sd.load_draft(_root(), draft_id)
        data = sd.draft_summary(draft)
        data.update(
            {
                "schema_version": draft.get("schema_version"),
                "parser_version": draft.get("parser_version"),
                "retention": draft.get("retention"),
                "export_hash": draft.get("export_hash"),
                "client_export_hash": draft.get("client_export_hash"),
                "candidates": draft.get("candidates") or {},
                "sources": draft.get("sources") or {},
                "omissions": draft.get("omissions") or [],
                "stats": draft.get("stats") or {},
            }
        )
        return _ok(data)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


# ---------------------------------------------------------------------- 决策
@router.post("/drafts/{draft_id}/decision")
async def draft_decision(draft_id: str, req: DraftDecisionRequest, request: Request):
    """拒绝只改队列状态；批准走两步确认，确认后经 VaultService 落笔记。"""
    record = require_token(request, "write")
    decision = str(req.decision or "").strip().lower()
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="decision 仅支持 approve / reject")
    root = _root()

    if decision == "reject":
        try:
            current = sd.load_draft(root, draft_id)
            if req.version is not None and int(req.version) != int(
                current.get("version") or 1
            ):
                raise HTTPException(
                    status_code=409, detail="草案版本已变化，请重新载入"
                )
            return _ok(sd.reject_draft(root, draft_id, reason=req.reason))
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc

    try:
        draft = sd.load_draft(root, draft_id)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc

    status = str(draft.get("status") or "")
    if status == sd.STATUS_APPROVED:
        # 终态幂等：重复确认不再要求 grant，也不会重复建笔记。
        return _ok(sd.approved_result(draft, duplicate=True))
    if status == sd.STATUS_REJECTED:
        raise HTTPException(status_code=409, detail="草案已被拒绝，不能批准")
    if status == sd.STATUS_EXPIRED:
        raise HTTPException(status_code=410, detail="草案已过期，不可恢复")

    version = int(draft.get("version") or 1)
    if req.version is not None and int(req.version) != version:
        raise HTTPException(status_code=409, detail="草案版本已变化，请重新载入")
    current = sd.draft_build_hash(draft)
    if req.build_hash and str(req.build_hash) != current:
        raise HTTPException(status_code=409, detail="构建 hash 已变化，请重新载入草案")

    supervisor = deps.require_duty_supervisor()
    grant = req.approval_grant
    if not grant:
        try:
            context = supervisor.session_grant_context(draft_id)
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc
        if context is None:
            raise HTTPException(status_code=409, detail="草案当前状态不可批准，请刷新后重试")
        if not req.confirm:
            return _confirm_required(
                context, message="批准需要人工确认：请核对将创建的笔记后再次提交 confirm"
            )
        # 只对当前版本 / 构建 hash 签发；不匹配直接 409，不写任何笔记。
        if context.get("version") is not None and int(req.version or version) != int(
            context["version"]
        ):
            raise HTTPException(status_code=409, detail="草案版本已变化，请重新载入")
        grant = supervisor.issue_session_grant(draft_id)
        if not grant:
            raise HTTPException(status_code=409, detail="草案当前状态不可批准，请刷新后重试")
    try:
        supervisor.consume_session_grant(
            grant,
            draft_id=draft_id,
            version=version,
            build_hash=current,
        )
    except GrantError as exc:
        raise _translate(exc) from exc

    try:
        result = sd.approve_draft(
            root,
            draft_id,
            vault=deps.require_vault(),
            expected_build_hash=current,
            approved_by=str(record.get("name") or "local-ui"),
        )
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc
