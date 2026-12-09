"""VaultService 拆分后的共享常量与纯函数（Phase 3）。

放在独立模块避免 mixin ↔ service 的循环导入；service.py 仍再导出这些名字，
外部 ``from app.vault.service import detect_text_storage`` 保持可用。
"""

from __future__ import annotations

import logging
from typing import Tuple

from fastapi import HTTPException

from app.paths import PathError, validate_relative

logger = logging.getLogger("kwey.vault")

MARKDOWN_EXTS = {".md", ".markdown"}
# 允许纯文本编辑（不注入 frontmatter、按原编码/换行写回）的格式
PLAIN_TEXT_EXTS = {".txt", ".text", ".log", ".csv", ".tsv"}
TRASH_ROOT = ".trash"  # 回收站根目录（vault 相对，IGNORED_DIRS 内）

logger = logging.getLogger("kwey.vault")


def detect_text_storage(data: bytes) -> Tuple[str, bool, str]:
    """探测纯文本存储：返回 (编码, 是否带 BOM, 换行符)。"""
    has_bom = data.startswith(b"\xef\xbb\xbf")
    try:
        data.decode("utf-8-sig") if has_bom else data.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            data.decode("gb18030")
            encoding = "gb18030"
        except UnicodeDecodeError:
            encoding = "utf-8"

    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    cr = data.count(b"\r") - crlf
    if crlf and crlf >= lf and crlf >= cr:
        newline = "\r\n"
    elif cr and cr > lf:
        newline = "\r"
    else:
        newline = "\n"
    return encoding, has_bom, newline


def encode_text_storage(content: str, encoding: str, has_bom: bool, newline: str) -> bytes:
    """按原文件的编码/BOM/换行写回，避免无谓的整文件 diff。"""
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    if newline != "\n":
        text = text.replace("\n", newline)
    data = text.encode(encoding)
    return b"\xef\xbb\xbf" + data if has_bom else data


def _validate(rel: str) -> str:
    """路径校验：PathError 统一转 400 HTTPException。"""
    try:
        return validate_relative(rel)
    except PathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def detect_text_storage(data: bytes) -> Tuple[str, bool, str]:
    """探测纯文本存储：返回 (编码, 是否带 BOM, 换行符)。"""
    has_bom = data.startswith(b"\xef\xbb\xbf")
    try:
        data.decode("utf-8-sig") if has_bom else data.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            data.decode("gb18030")
            encoding = "gb18030"
        except UnicodeDecodeError:
            encoding = "utf-8"

    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    cr = data.count(b"\r") - crlf
    if crlf and crlf >= lf and crlf >= cr:
        newline = "\r\n"
    elif cr and cr > lf:
        newline = "\r"
    else:
        newline = "\n"
    return encoding, has_bom, newline


def encode_text_storage(content: str, encoding: str, has_bom: bool, newline: str) -> bytes:
    """按原文件的编码/BOM/换行写回，避免无谓的整文件 diff。"""
    text = content.replace("\r\n", "\n").replace("\r", "\n")
    if newline != "\n":
        text = text.replace("\n", newline)
    data = text.encode(encoding)
    return b"\xef\xbb\xbf" + data if has_bom else data


def _validate(rel: str) -> str:
    """路径校验：PathError 统一转 400 HTTPException。"""
    try:
        return validate_relative(rel)
    except PathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


