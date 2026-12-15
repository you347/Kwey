"""整库备份与恢复路由（``/api/backup``）。

- ``GET  /api/backup``：列出备份（清单元数据 + 文件大小 + 合法性）。
- ``POST /api/backup``：立即创建一份整库备份（zip + sha256 侧车）。
- ``POST /api/backup/restore``：按备份名恢复；必须 ``confirm=true``，恢复前自动
  生成 ``pre-restore`` 备份，恢复后整库重建索引。
- ``POST /api/backup/restore-upload``：上传 zip 归档并恢复（同上 confirm）；
  上传成功的归档会留在备份列表里（``uploaded-*``），无效归档自动删除。
- ``GET  /api/backup/file?name=``：下载备份 zip（走令牌鉴权，前端用 blob 取回）。

全部路由用同步 ``def``：压缩/解压/重建索引是阻塞 IO，由 FastAPI 放进线程池，
不阻塞事件循环。鉴权由 ``guard_write_routes / guard_read_routes`` 在装配处统一挂载。
"""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api import deps
from app.vault.backup import BackupError, VaultBackupService

router = APIRouter(prefix="/api/backup", tags=["backup"])

SCOPE_NOTE = (
    "备份包含笔记、附件、模板、视图、画布等用户文件；"
    "不含 .kwey（索引、设置、模型凭据、令牌）、.git（快照历史）、.trash（回收站）与临时文件。"
)


class RestoreRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    confirm: bool = False


def _service() -> VaultBackupService:
    return VaultBackupService(deps.require_vault())


def _http_error(exc: BackupError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.message)


def _list_payload(svc: VaultBackupService, items: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"items": items, "dir": str(svc.dir), "scope": SCOPE_NOTE}


@router.get("")
def list_backups():
    svc = _service()
    return {"code": 0, "data": _list_payload(svc, svc.list()), "message": "ok"}


@router.post("")
def create_backup():
    svc = _service()
    try:
        item = svc.create("manual")
    except BackupError as exc:
        raise _http_error(exc) from exc
    return {"code": 0, "data": item, "message": "ok"}


@router.post("/restore")
def restore_backup(req: RestoreRequest):
    if not req.confirm:
        raise HTTPException(
            status_code=400,
            detail="恢复会替换当前知识库的用户文件；确认后请带 confirm=true 重试",
        )
    svc = _service()
    try:
        data = svc.restore(req.name)
    except BackupError as exc:
        raise _http_error(exc) from exc
    return {"code": 0, "data": data, "message": "ok"}


@router.post("/restore-upload")
def restore_upload(file: UploadFile = File(...), confirm: bool = Form(False)):
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="恢复会替换当前知识库的用户文件；确认后请带 confirm=true 重试",
        )
    svc = _service()
    saved = None
    try:
        saved = svc.save_upload(file.file, file.filename or "")
        try:
            data = svc.restore_archive(saved)
        except BackupError:
            # 无效/损坏的上传归档不留在备份列表里
            try:
                saved.unlink()
            except OSError:
                pass
            raise
    except BackupError as exc:
        raise _http_error(exc) from exc
    finally:
        try:
            file.file.close()
        except Exception:  # noqa: BLE001
            pass
    data["uploaded"] = saved.name
    return {"code": 0, "data": data, "message": "ok"}


@router.get("/file")
def download_backup(name: str):
    svc = _service()
    try:
        path = svc.path_for(name)
    except BackupError as exc:
        raise _http_error(exc) from exc
    return FileResponse(str(path), media_type="application/zip", filename=path.name)
