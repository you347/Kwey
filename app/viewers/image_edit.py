"""图片基础编辑：旋转 / 翻转 / 裁剪 / 缩放。

只支持静态位图写回（png/jpg/jpeg/webp/bmp/tif/tiff）；动图 gif、矢量 svg、
heic/avif 等格式不提供写回（可下载后用本地应用处理），避免动画丢失或编码缺
失。所有操作在内存中完成并返回编码后的字节流，落盘统一走 VaultService。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict

from PIL import Image

from app.viewers.images import MAX_IMAGE_PIXELS, MAX_RENDER_SIDE

EDITABLE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

# 缩放/裁剪结果的像素上限：与预览渲染边长一致，防止异常参数生成巨图
_MAX_SIDE = MAX_RENDER_SIDE


class ImageEditError(ValueError):
    """参数或格式不支持（路由层转 400/415）。"""


def _require_editable(abs_path: Path) -> str:
    ext = abs_path.suffix.lower()
    if ext not in EDITABLE_IMAGE_EXTS:
        raise ImageEditError(f"该格式不支持应用内编辑: {ext or '未知'}（可下载后用本地应用处理）")
    return ext


def _int_param(params: Dict[str, Any], name: str, *, minimum: int = 0) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ImageEditError(f"参数 {name} 必须为数字")
    result = int(round(value))
    if result < minimum:
        raise ImageEditError(f"参数 {name} 不能小于 {minimum}")
    return result


def transform_image(abs_path: Path, op: str, params: Dict[str, Any]) -> bytes:
    """对图片执行单个变换，返回按原格式编码的字节流。"""
    ext = _require_editable(abs_path)
    try:
        with Image.open(abs_path) as im:
            im.seek(0)
            if (im.width or 0) * (im.height or 0) > MAX_IMAGE_PIXELS:
                raise ImageEditError("图片像素过大，请用本地应用处理")
            frame = im.copy()
    except ImageEditError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 坏文件/缺解码器统一转 400
        raise ImageEditError(f"图片解码失败: {exc}") from exc

    try:
        if op == "rotate":
            angle = _int_param(params, "angle") % 360
            if angle not in (0, 90, 180, 270):
                raise ImageEditError("angle 仅支持 90 的倍数（顺时针）")
            # 用户语义的顺时针角度 → Pillow 逆时针 transpose
            mapping = {
                90: Image.Transpose.ROTATE_270,
                180: Image.Transpose.ROTATE_180,
                270: Image.Transpose.ROTATE_90,
            }
            if angle:
                frame = frame.transpose(mapping[angle])
        elif op == "flip":
            direction = params.get("direction")
            if direction == "horizontal":
                frame = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            elif direction == "vertical":
                frame = frame.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            else:
                raise ImageEditError("direction 仅支持 horizontal/vertical")
        elif op == "crop":
            x = _int_param(params, "x")
            y = _int_param(params, "y")
            width = _int_param(params, "width", minimum=1)
            height = _int_param(params, "height", minimum=1)
            if x + width > frame.width or y + height > frame.height:
                raise ImageEditError(
                    f"裁剪区域越界：原图 {frame.width}×{frame.height}，"
                    f"请求 ({x},{y}) {width}×{height}"
                )
            frame = frame.crop((x, y, x + width, y + height))
        elif op == "resize":
            width = params.get("width")
            height = params.get("height")
            if width is None and height is None:
                raise ImageEditError("width/height 至少提供一个")
            if width is None:
                h = _int_param(params, "height", minimum=1)
                w = max(1, round(frame.width * h / frame.height))
            elif height is None:
                w = _int_param(params, "width", minimum=1)
                h = max(1, round(frame.height * w / frame.width))
            else:
                w = _int_param(params, "width", minimum=1)
                h = _int_param(params, "height", minimum=1)
            if w > _MAX_SIDE or h > _MAX_SIDE:
                raise ImageEditError(f"缩放后边长不能超过 {_MAX_SIDE}px")
            frame = frame.resize((w, h), Image.Resampling.LANCZOS)
        else:
            raise ImageEditError(f"不支持的操作: {op}（可选 rotate/flip/crop/resize）")
    except ImageEditError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ImageEditError(f"图片变换失败: {exc}") from exc

    buf = io.BytesIO()
    try:
        if ext in (".jpg", ".jpeg"):
            frame.convert("RGB").save(buf, format="JPEG", quality=90, optimize=True)
        elif ext == ".webp":
            frame.save(buf, format="WEBP", quality=90)
        elif ext in (".tif", ".tiff"):
            frame.save(buf, format="TIFF")
        elif ext == ".bmp":
            frame.convert("RGB").save(buf, format="BMP")
        else:
            frame.save(buf, format="PNG", optimize=True)
    except Exception as exc:  # noqa: BLE001
        raise ImageEditError(f"图片编码失败: {exc}") from exc
    return buf.getvalue()