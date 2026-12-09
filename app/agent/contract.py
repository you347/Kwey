"""Agent 能力契约框架：错误模型 + schema 校验辅助（Phase 3 拆分）。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

CONTRACT_VERSION = 1

class ContractError(Exception):
    """契约层错误：code 取 HTTP 语义（400 校验 / 404 未知工具），传输层负责映射。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- 参数校验（schema 边界）
_TYPE_CHECKS: Dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _validate(schema: Dict[str, Any], args: Dict[str, Any]) -> None:
    """required presence + 类型 / enum / 数值范围 / 数组元素类型。

    可选参数传 None 视同缺省（沿用 MCP 旧行为）；未知键放行（JSON Schema
    additionalProperties 默认 true）。非空字符串等业务约束留在 handler 内。
    """
    for key in schema.get("required", []):
        if key not in args or args[key] is None:
            raise ContractError(400, f"缺少必填参数 {key}")
    props = schema.get("properties", {})
    for key, value in args.items():
        spec = props.get(key)
        if spec is None or value is None:
            continue
        types = spec.get("type")
        type_list = types if isinstance(types, list) else [types]
        if not any(_TYPE_CHECKS[t](value) for t in type_list if t in _TYPE_CHECKS):
            raise ContractError(400, f"{key} 类型不合法（期望 {'/'.join(type_list)}）")
        if isinstance(value, list):
            items = spec.get("items") or {}
            item_type = items.get("type")
            if item_type in _TYPE_CHECKS and not all(_TYPE_CHECKS[item_type](v) for v in value):
                raise ContractError(400, f"{key} 的元素必须是 {item_type}")
        if "enum" in spec and value not in spec["enum"]:
            allowed = "/".join(str(v) for v in spec["enum"])
            raise ContractError(400, f"{key} 必须是 {allowed} 之一")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                raise ContractError(400, f"{key} 不能小于 {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ContractError(400, f"{key} 不能大于 {spec['maximum']}")


def _req_str(a: Dict[str, Any], key: str) -> str:
    value = a.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ContractError(400, f"{key} 必须是非空字符串")
    return value


def _opt_int(a: Dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    """可选整数参数：拒绝 bool 与字符串，越界报 400（schema 之外再兜一层）。"""
    value = a.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(400, f"{key} 必须是整数")
    if value < lo or value > hi:
        raise ContractError(400, f"{key} 超出范围 {lo}-{hi}")
    return value


def _as_dict(value: Any, key: str) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ContractError(400, f"{key} 必须是对象")
    return value


def _as_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value]
    raise ContractError(400, "add/remove 必须是字符串数组")


# ---------------------------------------------------------------- 工具实现（9 个，canonical 语义）
