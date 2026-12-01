"""图片本地离线 OCR（RapidOCR + ONNX Runtime，模型随包、无需联网）。

- 引擎进程级单例懒加载（模型加载约秒级，避免每次识别重复初始化）；
- 结果按「路径 + mtime + size + 版本」缓存到 .kwey/ocr/，源图变更自动失效；
- 路由层用同步 def 挂接，FastAPI 自动放线程池，不阻塞事件循环。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PIL import Image

from app.viewers.images import MAX_IMAGE_PIXELS

logger = logging.getLogger("kwey.ocr")

OCR_CACHE_VERSION = 1
# 识别前最长边压到该值以内：兼顾速度与精度，避免超大图长时间占用 CPU
_MAX_OCR_SIDE = 4000

_engine = None
_engine_lock = threading.Lock()
_engine_error: Optional[str] = None


class OcrError(RuntimeError):
    """OCR 不可用或识别失败（路由层转 4xx/5xx）。"""


def _get_engine():
    """懒加载 RapidOCR 单例；初始化失败记住原因，后续请求直接报可用性错误。"""
    global _engine, _engine_error
    with _engine_lock:
        if _engine is not None:
            return _engine
        if _engine_error is not None:
            raise OcrError(f"OCR 引擎不可用: {_engine_error}")
        try:
            from rapidocr_onnxruntime import RapidOCR

            _engine = RapidOCR()
            return _engine
        except Exception as exc:  # noqa: BLE001 —— 缺依赖/模型损坏统一降级
            _engine_error = str(exc)
            logger.warning("RapidOCR 初始化失败", exc_info=True)
            raise OcrError(f"OCR 引擎不可用: {exc}") from exc


def reset_engine_for_tests() -> None:
    """测试专用：清空引擎单例与错误状态。"""
    global _engine, _engine_error
    with _engine_lock:
        _engine = None
        _engine_error = None


def _cache_key(abs_path: Path) -> str:
    stat = abs_path.stat()
    raw = f"{abs_path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{OCR_CACHE_VERSION}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _read_cache(cache_file: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_cache(cache_file: Path, payload: Dict[str, Any]) -> None:
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_file.with_name(cache_file.name + ".tmp")
        tmp.write_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        os.replace(tmp, cache_file)
    except OSError:
        pass  # 缓存失败不影响识别结果


def ocr_image(abs_path: Path, cache_dir: Path, *, refresh: bool = False) -> Dict[str, Any]:
    """识别图片文字，返回 {text, line_count, elapsed_ms, cached}。"""
    if not abs_path.is_file():
        raise OcrError(f"文件不存在: {abs_path.name}")
    cache_file = Path(cache_dir) / f"{_cache_key(abs_path)}.json"
    if not refresh:
        cached = _read_cache(cache_file)
        if cached is not None:
            return {**cached, "cached": True}

    engine = _get_engine()
    started = time.monotonic()
    try:
        with Image.open(abs_path) as im:
            im.seek(0)
            if im.width * im.height > MAX_IMAGE_PIXELS:
                raise OcrError("图片像素过大，请先缩小后再识别")
            frame = im.convert("RGB")
            if max(frame.size) > _MAX_OCR_SIDE:
                frame.thumbnail((_MAX_OCR_SIDE, _MAX_OCR_SIDE))
            import numpy as np

            pixels = np.asarray(frame)
    except OcrError:
        raise
    except Exception as exc:  # noqa: BLE001 —— svg/坏文件等解码失败
        raise OcrError(f"图片解码失败: {exc}") from exc

    try:
        result, _elapse = engine(pixels)
    except Exception as exc:  # noqa: BLE001
        logger.warning("OCR 识别失败: %s", abs_path, exc_info=True)
        raise OcrError(f"OCR 识别失败: {exc}") from exc

    lines = []
    for item in result or []:
        try:
            lines.append({"text": str(item[1]), "score": round(float(item[2]), 4)})
        except (IndexError, TypeError, ValueError):
            continue
    payload = {
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
        "line_count": len(lines),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }
    _write_cache(cache_file, payload)
    return {**payload, "cached": False}