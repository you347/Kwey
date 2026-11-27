"""值班 Agent API（INNOVATION-PLAN §4.9）。

统一 ``{code,data,message}`` 信封；全部端点经 ``guard.require_token``：
读取 read，写配置/试跑/决策 write。

批准采用两步确认，浏览器与桌面 webview 行为一致：

1. ``decision=approve`` 且不带 ``approval_grant``：返回 ``409`` +
   ``data.confirm_required=true``（含动作清单 / version / proposal_hash），
   **不写入**；前端据此渲染应用内确认框。
2. 同一端点带 ``confirm=true`` 且 version / proposal_hash 与当前提案一致：
   服务端自行签发一次性 grant 并立即消费、落盘；版本或哈希不符返回 409。

兼容旧客户端：仍可携带桌面原生桥签发的 ``approval_grant``，行为不变。
grant 始终一次性、绑定 proposal_id + version + proposal_hash。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api import deps
from app.api.guard import require_token
from app.duty.policy import DutyPolicyError
from app.duty.recipes import DutyRecipeError
from app.duty.store import DutyConflictError, DutyStateError

router = APIRouter(prefix="/api/duty", tags=["duty"])


class DutyUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    scope: Optional[Union[str, List[str]]] = None
    schedule: Optional[Dict[str, Any]] = None
    limits: Optional[Dict[str, int]] = None
    config_version: Optional[int] = None


class RunRequest(BaseModel):
    config_version: Optional[int] = None


class DecisionRequest(BaseModel):
    version: int
    proposal_hash: str = ""
    decision: str
    reason: str = ""
    approval_grant: Optional[str] = None
    # 两步确认：显式人工确认后由服务端签发一次性 grant（仍绑定版本/哈希）。
    confirm: bool = False


class PauseRequest(BaseModel):
    all: bool = False
    duty_id: Optional[str] = None


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "data": data, "message": "ok"}


def _supervisor():
    return deps.require_duty_supervisor()


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=f"不存在: {exc.args[0] if exc.args else exc}")
    if isinstance(exc, (DutyConflictError, DutyStateError)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (DutyPolicyError, DutyRecipeError, ValueError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"值班服务错误: {exc}")


def _confirm_required(context: Dict[str, Any], *, message: str) -> JSONResponse:
    """409 + 确认预览：前端据此渲染确认框，此时尚未写入任何文件。"""
    data = {
        "confirm_required": True,
        "actions": list(context.get("actions") or []),
        "version": context.get("version"),
        "proposal_hash": str(context.get("proposal_hash") or ""),
    }
    if context.get("proposal_id"):
        data["proposal_id"] = str(context["proposal_id"])
    return JSONResponse(
        status_code=409, content={"code": 409, "data": data, "message": message}
    )


# ---------------------------------------------------------------------- 概览
@router.get("")
async def duty_overview(request: Request):
    require_token(request, "read")
    try:
        return _ok(_supervisor().overview())
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.put("/{duty_id}")
async def duty_update(duty_id: str, req: DutyUpdateRequest, request: Request):
    require_token(request, "write")
    patch = {key: value for key, value in req.model_dump().items() if value is not None}
    try:
        definition = _supervisor().update_definition(duty_id, patch)
        return _ok(definition)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.post("/{duty_id}/run")
async def duty_run(duty_id: str, req: RunRequest, request: Request):
    require_token(request, "write")
    supervisor = _supervisor()
    try:
        supervisor.ensure_seeded()
        definition = supervisor.store.get_definition(duty_id)
        if definition is None:
            raise HTTPException(status_code=404, detail=f"职责不存在: {duty_id}")
        if req.config_version is not None and int(req.config_version) != int(
            definition["config_version"]
        ):
            raise HTTPException(status_code=409, detail="配置版本已变化，请刷新后重试")
        result = supervisor.runtime.enqueue(duty_id, trigger="manual")
        if not result.get("queued"):
            reason = str(result.get("reason") or "")
            code = 429 if reason in ("queue_full", "rate_limited") else 409
            raise HTTPException(status_code=code, detail=f"未入队: {reason}")
        return _ok(
            {
                "run_id": str(result["run"]["run_id"]),
                "status": str(result["run"]["status"]),
                "queued": True,
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


# ---------------------------------------------------------------------- 运行记录
@router.get("/runs")
async def duty_runs(
    request: Request,
    limit: int = Query(default=30, ge=1, le=200),
    cursor: Optional[int] = Query(default=None, ge=0),
):
    require_token(request, "read")
    try:
        return _ok(_supervisor().list_runs(limit=limit, cursor=int(cursor or 0)))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


# ---------------------------------------------------------------------- 提案
@router.get("/proposals")
async def duty_proposals(
    request: Request,
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[int] = Query(default=None, ge=0),
):
    require_token(request, "read")
    try:
        return _ok(
            _supervisor().list_proposals(
                status=status, limit=limit, cursor=int(cursor or 0)
            )
        )
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.get("/proposals/{proposal_id}")
async def duty_proposal_detail(proposal_id: str, request: Request):
    require_token(request, "read")
    try:
        return _ok(_supervisor().proposal_detail(proposal_id))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


@router.post("/proposals/{proposal_id}/decision")
async def duty_decision(proposal_id: str, req: DecisionRequest, request: Request):
    require_token(request, "write")
    supervisor = _supervisor()
    decision = str(req.decision or "").strip().lower()
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="decision 仅支持 approve / reject")

    if decision == "reject":
        try:
            return _ok(
                supervisor.applier.reject(
                    proposal_id,
                    version=int(req.version),
                    reason=req.reason,
                )
            )
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc

    # approve：两步确认。旧客户端仍可携带原生桥签发的一次性 grant。
    grant = req.approval_grant
    if not grant:
        context = supervisor.grant_context(proposal_id)
        if context is None:
            proposal = supervisor.store.get_proposal(proposal_id)
            if proposal is None:
                raise HTTPException(status_code=404, detail=f"提案不存在: {proposal_id}")
            raise HTTPException(status_code=409, detail="提案当前状态不可批准，请刷新后重试")
        if not req.confirm:
            return _confirm_required(
                context, message="批准需要人工确认：请核对将应用的改动后再次提交 confirm"
            )
        # 只对当前版本/哈希签发；不匹配直接 409，不写任何文件。
        if int(req.version) != int(context["version"]):
            raise HTTPException(status_code=409, detail="提案版本已变化，请重新载入")
        if req.proposal_hash and str(req.proposal_hash) != str(context["proposal_hash"]):
            raise HTTPException(status_code=409, detail="提案哈希已变化，请重新载入")
        grant = supervisor.issue_grant(proposal_id)
        if not grant:
            raise HTTPException(status_code=409, detail="提案当前状态不可批准，请刷新后重试")
    try:
        result = supervisor.applier.apply(
            proposal_id,
            version=int(req.version),
            proposal_hash=req.proposal_hash,
            grant=grant,
        )
        if result.get("status") in ("applied", "partial"):
            try:
                detail = supervisor.store.get_proposal(proposal_id) or {}
                paths = [
                    str(op.get("path") or "")
                    for op in (detail.get("ops") or [])
                ]
                supervisor.mark_applied_paths(paths)
            except Exception:  # noqa: BLE001
                pass
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


# ---------------------------------------------------------------------- 暂停
@router.post("/pause")
async def duty_pause(req: PauseRequest, request: Request):
    require_token(request, "write")
    try:
        if not req.all and not req.duty_id:
            raise HTTPException(status_code=400, detail="必须指定 all 或 duty_id")
        return _ok(_supervisor().pause(all=req.all, duty_id=req.duty_id))
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc
