"""图片基础编辑（旋转/翻转/裁剪/缩放）与本地离线 OCR 路由。

均为计算密集的同步 def 路由：FastAPI 自动放线程池执行，不阻塞事件循环。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.api import deps
from app.models import ImageOcrRequest, ImageTransformRequest
from app.paths import PathError, normalize_rel, validate_relative
from app.vault.provenance import LOCAL_UI_ACTOR
from app.viewers import preview_cache_dir
from app.viewers.image_edit import ImageEditError, transform_image
from app.viewers.ocr import OcrError, ocr_image

router = APIRouter(prefix="/api", tags=["image"])


def _image_abs(path: str):
    vault = deps.require_vault()
    rel = normalize_rel(path)
    if not rel:
        raise HTTPException(status_code=400, detail="缺少文件路径")
    try:
        rel = validate_relative(rel)
        abs_path = vault.paths.to_abs(rel)
    except PathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not abs_path.is_file():
        raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")
    return vault, rel, abs_path


@router.post("/image/transform")
def image_transform(req: ImageTransformRequest):
    """执行单个图片变换；save_as 另存副本，缺省覆盖原图（409 乐观锁+自动备份）。"""
    _vault, rel, abs_path = _image_abs(req.path)
    try:
        data = transform_image(abs_path, req.op, req.params or {})
    except ImageEditError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = _vault.write_image(
        rel,
        data,
        base_mtime=req.base_mtime,
        save_as=req.save_as,
        actor=LOCAL_UI_ACTOR,
    )
    return {"code": 0, "data": result, "message": "ok"}


@router.post("/image/ocr")
def image_ocr(req: ImageOcrRequest):
    """本地离线 OCR：结果含逐行文本与置信度，按源图 mtime/size 缓存。"""
    vault, _rel, abs_path = _image_abs(req.path)
    try:
        data = ocr_image(
            abs_path,
            preview_cache_dir(vault.paths).parent / "ocr",
            refresh=req.refresh,
        )
    except OcrError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 0, "data": data, "message": "ok"}