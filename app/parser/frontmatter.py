"""YAML frontmatter 解析/写回。

写回策略：只替换被编辑的字段（dict 合并语义由调用方控制），
YAML 序列化 ``sort_keys=False`` 保持字段顺序，正文原样不动；
未知自定义字段不丢不排序。

读取宽容：frontmatter YAML 非法时降级为无 frontmatter（原文即正文），
由用户在编辑器中自行修复——单篇坏笔记不允许炸掉索引。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional, Tuple

import yaml
from frontmatter import loads as fm_loads

logger = logging.getLogger("kwey.frontmatter")

FM_PATTERN = re.compile(r"\A---\s*\n(.*?)\n?---\s*(?:\n|$)", re.DOTALL)


def parse_frontmatter(raw: str) -> Tuple[Dict[str, Any], str]:
    """解析文本 → (frontmatter dict, 正文)。无 frontmatter 时返回 ({}, 原文)。

    读取容忍 UTF-8 BOM（由文件读取层以 utf-8-sig 保证）。
    YAML 非法（如 unhashable key、缩进错误）时降级返回 ({}, 原文)。
    """
    if not raw:
        return {}, ""
    try:
        post = fm_loads(raw)
    except Exception as exc:  # noqa: BLE001 —— 宽容读取：坏 frontmatter 当正文
        logger.warning("frontmatter 解析失败，按无 frontmatter 处理: %s", exc)
        return {}, raw
    metadata = dict(post.metadata) if post.metadata else {}
    return metadata, post.content


def dump_frontmatter(metadata: Dict[str, Any], body: str) -> str:
    """(frontmatter, 正文) → 完整文件文本。metadata 为空时直接返回正文。"""
    if not metadata:
        return body if body.endswith("\n") or body == "" else body + "\n"
    fm_text = yaml.safe_dump(
        metadata,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=10 ** 6,
    )
    body = body if (body.endswith("\n") or body == "") else body + "\n"
    return f"---\n{fm_text}---\n{body}"


def update_fields(metadata: Dict[str, Any], updates: Dict[str, Any]) -> Dict[str, Any]:
    """合并更新字段（None 值表示删除该字段），返回新 dict 不改原对象。"""
    result = dict(metadata)
    for key, value in updates.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def normalize_frontmatter_for_write(
    metadata: Dict[str, Any],
    is_new: bool,
    *,
    previous: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """写入前规范化：自动补/刷新 created / updated（ISO 8601 本地时间带偏移）。

    更新已有笔记时用 ``previous`` 传入磁盘上的原属性块：新属性块缺少 ``created``
    就沿用原值，调用方只传部分属性时不会丢失创建时间；``updated`` 始终刷新。
    """
    from datetime import datetime

    result = dict(metadata)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    if is_new:
        result.setdefault("created", now)
    elif "created" not in result and previous is not None and "created" in previous:
        result["created"] = previous["created"]
    result["updated"] = now
    return result
