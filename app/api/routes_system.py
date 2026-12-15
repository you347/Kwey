"""系统路由：health、vault 打开/信息、文件树、设置、附件上传、静态直出。"""

from __future__ import annotations

import mimetypes
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from app.api import deps
from app.api.ws import hub
from app.models import ExternalOpenRequest, SettingsUpdateRequest, VaultOpenRequest
from app.paths import is_ignored, normalize_rel, validate_relative

router = APIRouter(prefix="/api", tags=["system"])

THEMES = {"light", "dark"}
SKINS = {"ink", "slate", "aurora"}
EDITOR_MODES = {"source", "preview", "split"}
EDITOR_ENGINES = {"cm6", "cm5"}


@router.get("/health")
async def health(request: Request):
    vault = deps.get_vault()
    return {
        "code": 0,
        "data": {
            "status": "ok",
            # 启动复用判定依赖该字段：closing 实例的线程池已关闭，不能再处理打开库。
            "lifecycle": getattr(request.app.state, "lifecycle", "running"),
            "vault": str(vault.paths.root) if vault else None,
            "indexed": vault.db.count_notes() if vault else 0,
        },
        "message": "ok",
    }


@router.post("/vault/inspect")
async def vault_inspect(req: VaultOpenRequest):
    """打开前的快速预检：文件规模 / 是否已有 .kwey / 是否盘根。"""
    import asyncio

    from app.vault.inspector import inspect_candidate

    root = Path(req.path).resolve()
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"目录不存在: {req.path}")
    return {"code": 0, "data": await asyncio.to_thread(inspect_candidate, root), "message": "ok"}


@router.post("/vault/open")
async def vault_open(req: VaultOpenRequest):
    """打开知识库：先预检规模，再在线程池里全量扫描（避免阻塞事件循环导致界面卡死）。"""
    import asyncio

    from app.vault.inspector import DEFAULT_FILE_LIMIT, inspect_candidate

    root = Path(req.path).resolve()
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"目录不存在: {req.path}")
    # 已经是当前知识库：直接复用（不 reset、不重扫）。
    # 否则「重新载入当前知识库」/重复点击当前库会先清空服务再全量扫描，
    # 期间所有预览与设置都报 vault 未打开，大库还会长时间不可用。
    current = deps.get_vault()
    if current is not None:
        try:
            same = os.path.normcase(str(Path(current.paths.root).resolve())) == os.path.normcase(str(root))
        except Exception:  # noqa: BLE001 —— 路径比较失败按不同库处理
            same = False
        if same:
            try:
                from app.vault.registry import VaultRegistry

                VaultRegistry().record(str(root))
            except Exception:  # noqa: BLE001
                pass
            return {"code": 0, "data": current.info(), "message": "ok"}
    check = await asyncio.to_thread(inspect_candidate, root, DEFAULT_FILE_LIMIT + 1)
    if check["is_root"]:
        raise HTTPException(status_code=400, detail="不能把磁盘根目录作为知识库，请选择具体的笔记文件夹")
    if not check["has_kwey"] and check["truncated"] and not req.force:
        raise HTTPException(
            status_code=409,
            detail=(
                f"该文件夹包含超过 {DEFAULT_FILE_LIMIT} 个文件，可能不是知识库，"
                "首次扫描会很久并在该目录生成 .kwey 索引；确认后请重试（force=true）"
            ),
        )
    # 全量建索引可能耗时（大库/慢盘）：放线程池，事件循环继续响应 UI 与状态查询
    service = await asyncio.to_thread(deps.init_services, root, True)
    hub.bind_eventbus()  # EventBus 随 vault 重建，WS 出口重新订阅
    service.start_watcher()
    deps.start_duty()    # A0 值班：新库 generation、Timer/worker 重新订阅
    # F2：切换 vault 后启动自动推送（补推 + 定时器）；内部 daemon 线程非阻塞
    from app.api.routes_autopush import start_autopush
    start_autopush()
    # 打开成功即写入最近历史（失败降级为不记录，绝不影响打开结果）
    try:
        from app.vault.registry import VaultRegistry

        VaultRegistry().record(str(root))
    except Exception:  # noqa: BLE001 —— 历史记录是增强能力，不能拖垮打开结果
        pass
    return {"code": 0, "data": service.info(), "message": "ok"}


@router.get("/vault/info")
async def vault_info():
    vault = deps.require_vault()
    return {"code": 0, "data": vault.info(), "message": "ok"}


@router.get("/tree")
async def tree():
    vault = deps.require_vault()
    return {"code": 0, "data": vault.tree(), "message": "ok"}


@router.get("/settings")
async def get_settings():
    config = deps.require_config()
    return {"code": 0, "data": config.all(), "message": "ok"}


@router.put("/settings")
async def put_settings(req: SettingsUpdateRequest):
    config = deps.require_config()
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    if "theme" in updates and updates["theme"] not in THEMES:
        raise HTTPException(status_code=400, detail="theme 仅支持 light/dark")
    if "skin" in updates and updates["skin"] not in SKINS:
        raise HTTPException(status_code=400, detail="skin 仅支持 ink/slate/aurora")
    if "editor_mode" in updates and updates["editor_mode"] not in EDITOR_MODES:
        raise HTTPException(status_code=400, detail="editor_mode 仅支持 source/preview/split")
    if "editor_engine" in updates and updates["editor_engine"] not in EDITOR_ENGINES:
        raise HTTPException(status_code=400, detail="editor_engine 仅支持 cm6/cm5")
    if "attachment_dir" in updates:
        updates["attachment_dir"] = normalize_rel(str(updates["attachment_dir"])) or "attachments"
    data = config.set(updates)
    return {"code": 0, "data": data, "message": "ok"}


# 附件上传上限：与静态直出一致，避免一次性读入内存撑爆进程
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
_UPLOAD_CHUNK = 1024 * 1024


@router.post("/attachments")
async def upload_attachment(file: UploadFile = File(...)):
    vault = deps.require_vault()
    chunks = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"附件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限，请直接复制到 vault 目录",
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    rel = vault.save_attachment(file.filename or "upload.bin", data)
    return {"code": 0, "data": {"path": rel}, "message": "ok"}


@router.post("/system/open-external")
async def open_external(req: ExternalOpenRequest):
    """系统资源管理器打开：文件默认用关联应用打开；目录直接打开；reveal 时定位选中文件。"""
    vault = deps.require_vault()
    rel = validate_relative(req.path)
    abs_path = vault.paths.to_abs(rel)
    if not (abs_path.is_file() or abs_path.is_dir()):
        raise HTTPException(status_code=404, detail=f"文件或文件夹不存在: {rel}")
    reveal = bool(req.reveal and abs_path.is_file())
    if sys.platform == "win32":
        if reveal:
            subprocess.Popen(["explorer", f"/select,{abs_path}"])
        else:
            os.startfile(str(abs_path))  # noqa: S606 - 本机桌面能力，路径已过白名单校验
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(abs_path)] if reveal else ["open", str(abs_path)])
    else:
        target = abs_path.parent if reveal else abs_path
        subprocess.Popen(
            ["xdg-open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return {"code": 0, "data": {"opened": rel, "reveal": reveal}, "message": "ok"}


# ---------------------------------------------------------------- 静态直出
# 注意：静态直出必须挂根路径（/file/...、/attachments/...），不能带 /api 前缀
static_router = APIRouter(tags=["static"])


# 静态直出上限：超大文件不允许整包塞进浏览器内存，也不允许拖垮 WebView
MAX_SERVE_BYTES = 200 * 1024 * 1024
# 这些类型直接内联会在应用 origin 里执行脚本（SVG/HTML），强制下载
_FORCE_DOWNLOAD_EXTS = {".svg", ".html", ".htm", ".xhtml", ".xml"}


def _serve_vault_file(raw_rel: str) -> FileResponse:
    vault = deps.require_vault()
    rel_norm = normalize_rel(raw_rel)
    # 保留目录/临时文件先拦（404），再做完整合法性校验
    if is_ignored(rel_norm) or rel_norm.endswith(".kwey-tmp"):
        raise HTTPException(status_code=404, detail="文件不存在")
    rel = validate_relative(raw_rel)
    abs_path = vault.paths.to_abs(rel)
    if not abs_path.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")
    size = abs_path.stat().st_size
    if size > MAX_SERVE_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"文件超过 {MAX_SERVE_BYTES // (1024 * 1024)}MB，请用本地应用打开",
        )
    media_type = mimetypes.guess_type(abs_path.name)[0] or "application/octet-stream"
    headers = {"X-Content-Type-Options": "nosniff"}
    if abs_path.suffix.lower() in _FORCE_DOWNLOAD_EXTS:
        # 响应头只能 latin-1：非 ASCII 文件名需走 RFC 5987 的 filename*，否则构造响应时 500
        ascii_stem = abs_path.stem.encode("ascii", "ignore").decode().strip()
        ascii_name = f"{ascii_stem}{abs_path.suffix}" if ascii_stem else f"download{abs_path.suffix}"
        headers["Content-Disposition"] = (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(abs_path.name)}'
        )
    return FileResponse(str(abs_path), media_type=media_type, headers=headers)


@static_router.get("/file/{file_path:path}", include_in_schema=False)
async def serve_file(file_path: str):
    """任意 vault 内文件直出（预览图片/嵌入附件用）。"""
    return _serve_vault_file(file_path)


@static_router.get("/attachments/{file_path:path}", include_in_schema=False)
async def serve_attachment(file_path: str):
    """附件目录直出（等价 /file/<attachment_dir>/...）。"""
    config = deps.require_config()
    attach_dir = normalize_rel(str(config.get("attachment_dir") or "attachments"))
    return _serve_vault_file(f"{attach_dir}/{file_path}")
