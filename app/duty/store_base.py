"""值班控制存储的领域错误与 JSON 序列化小工具（store.py 的公共底层）。

单独成模块供 store.py 与 store_runs / store_proposals mixin 共用，避免循环导入。
"""

from __future__ import annotations

import json
from typing import Any


class DutyStoreError(Exception):
    """控制存储领域错误基类。"""


class DutySchemaVersionError(DutyStoreError):
    """磁盘 schema 版本高于当前代码，拒绝打开（避免写坏控制数据）。"""


class DutyStateError(DutyStoreError):
    """状态机非法迁移。"""


class DutyConflictError(DutyStoreError):
    """唯一键 / 乐观版本冲突。"""


class DutyDecisionError(DutyStoreError):
    """decision 枚举非法。"""


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _json_load(text: Any, default: Any) -> Any:
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default
