"""MCP Streamable HTTP 传输（``POST /api/agent/mcp``）。

- 与 stdio（``app/agent/mcp_stdio.py``）共用同一个 ``KweyMCPServer.handle``：
  路由只做「鉴权 → 解析 JSON-RPC → 权限闸门 → framing」，能力语义仍走 registry。
- 所有方法（initialize/tools/list/tools/call/ping）都要求 Kwey token（至少 read）；
  无 token / 无效 token → 401（统一信封由 server.py 异常处理器包装）。
- tools/call 按 registry 的 permission 二次校验：read 工具 read 级即可，写工具需
  write，``kwey.trash.purge`` 需 admin；权限不足 → 403。
- actor 取自 token 记录（``{"role","name","created"}``），使 kwey.audit 归因到真实
  调用方，而不是 stdio 的固定 ``mcp-stdio``。
- HTTP 状态码恒为 200：JSON-RPC 层错误（-32700 / -32601 / -32602 …）放在响应体的
  ``error`` 对象里；只有鉴权失败（401/403）和 vault 未打开（400）走 HTTP 信封。
- 请求体非 UTF-8 / 非 JSON → -32700；方法未知 → 由 handle 返回 -32601。
"""

from __future__ import annotations

import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.agent import registry
from app.agent.auth import ROLE_LEVEL
from app.agent.mcp_server import RPC_PARSE_ERROR, KweyMCPServer
from app.agent.registry import ContractError
from app.api import deps, guard

router = APIRouter(prefix="/api/agent", tags=["agent"])


def _rpc_error(code: int, message: str, msg_id: Any = None) -> JSONResponse:
    """JSON-RPC 错误响应：HTTP 200，错误对象放在 body.error（符合 JSON-RPC 2.0）。"""
    return JSONResponse(
        {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}},
        status_code=200,
    )


def _tool_name(msg: Any) -> str:
    """尽力提取 tools/call 的工具名；结构非法时返回空串交由 handle 报 -32602。"""
    if not isinstance(msg, dict) or msg.get("method") != "tools/call":
        return ""
    params = msg.get("params")
    if not isinstance(params, dict):
        return ""
    name = params.get("name")
    return name if isinstance(name, str) else ""


def _check_tool_permission(name: str, record: Dict[str, Any]) -> None:
    """按工具 permission 做二次鉴权；未知工具不在此拦截（保持 stdio 的 isError 语义）。"""
    try:
        tool = registry.get_tool(name)
    except ContractError:
        return
    need = tool["permission"]
    if ROLE_LEVEL.get(record.get("role", ""), 0) < ROLE_LEVEL.get(need, 0):
        raise HTTPException(
            status_code=403,
            detail=f"工具 {name} 需要 {need} 权限",
        )


@router.post("/mcp")
async def mcp_http(request: Request):
    """JSON-RPC over HTTP：请求体进、JSON-RPC 响应出（HTTP 200）。"""
    # 1) 先鉴权：没有 token 一律 401，不暴露任何协议细节。
    record = guard.require_token(request, "read")
    vault = deps.require_vault()

    # 2) 解析请求体：畸形 JSON / 非 UTF-8 → -32700（仍在 200 内返回协议错误）。
    raw = await request.body()
    try:
        msg = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _rpc_error(RPC_PARSE_ERROR, f"Parse error: {exc}")

    # 3) 写工具 / admin 工具的权限闸门（read 级已由 require_token 保证）。
    name = _tool_name(msg)
    if name:
        _check_tool_permission(name, record)

    # 4) 与 stdio 完全同一条处理链；actor 注入 token 记录以保证归因真实。
    server = KweyMCPServer(vault=vault, actor=record)
    return JSONResponse(server.handle(msg), status_code=200)
