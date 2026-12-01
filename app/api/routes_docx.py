"""docx 应用内富文本编辑：读取消毒 HTML，写回时以原文件为模板重建并自动备份。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api import deps
from app.models import DocxUpdateRequest
from app.vault.provenance import LOCAL_UI_ACTOR

router = APIRouter(prefix="/api", tags=["docx"])


@router.get("/docx")
async def read_docx(path: str):
    vault = deps.require_vault()
    return {"code": 0, "data": vault.read_docx(path), "message": "ok"}


@router.put("/docx")
async def write_docx(req: DocxUpdateRequest):
    vault = deps.require_vault()
    data = vault.write_docx(
        req.path,
        req.html,
        base_mtime=req.base_mtime,
        actor=LOCAL_UI_ACTOR,
    )
    return {"code": 0, "data": data, "message": "ok"}