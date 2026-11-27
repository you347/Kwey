"""MCP Streamable HTTP 传输验收（POST /api/agent/mcp）。

覆盖：鉴权（401/403）、协议方法（initialize/tools/list/tools/call/ping）、
JSON-RPC 错误（未知 method / 畸形 JSON）、工具可达性、stdio 结果一致性、
以及 actor 归因（token 名字进入 kwey.audit）。

注：任务书写作「28 个工具」，当前 registry 契约实为 29 个；按硬约束不增删工具，
测试以 registry.contract() 为唯一真源，避免把数量写死造成漂移。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from app.agent import registry
from app.agent.auth import TokenStore
from app.agent.mcp_server import KweyMCPServer

MCP = "/api/agent/mcp"


# ---------------------------------------------------------------- helpers
def _rpc(method: str, params: Optional[Dict[str, Any]] = None, rid: Any = 1) -> Dict[str, Any]:
    msg: Dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def _post(client, body, token: Optional[str] = None, raw: Optional[bytes] = None):
    headers: Dict[str, str] = {}
    if token:
        headers["X-Kwey-Token"] = token
    if raw is not None:
        headers["Content-Type"] = "application/json"
        return client.post(MCP, content=raw, headers=headers)
    return client.post(MCP, json=body, headers=headers)


def _payload(resp) -> Dict[str, Any]:
    """从 tools/call 的 CallToolResult 中解析项目统一内部响应。"""
    result = resp.json()["result"]
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def read_token(vault_dir: Path) -> str:
    return TokenStore(vault_dir).issue("read", "http-read")["token"]


@pytest.fixture
def write_token(vault_dir: Path) -> str:
    return TokenStore(vault_dir).issue("write", "http-bot")["token"]


@pytest.fixture
def admin_token(vault_dir: Path) -> str:
    return TokenStore(vault_dir).issue("admin", "http-admin")["token"]


# ---------------------------------------------------------------- 鉴权
def test_requires_token(client):
    """无 token ⇒ 401 + 标准信封，且不返回任何 JSON-RPC 数据。"""
    r = client.post(MCP, json=_rpc("initialize"))
    assert r.status_code == 401
    body = r.json()
    assert body["code"] == 401
    assert body["data"] is None


def test_invalid_token_401(client):
    r = _post(client, _rpc("initialize"), token="not-a-real-token")
    assert r.status_code == 401
    assert r.json()["code"] == 401


# ---------------------------------------------------------------- 协议方法
def test_initialize(client, read_token):
    r = _post(client, _rpc("initialize", {}), read_token)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["protocolVersion"] == KweyMCPServer.PROTOCOL_VERSION
    assert result["serverInfo"]["name"] == "kwey"


def test_ping(client, read_token):
    r = _post(client, _rpc("ping", {}), read_token)
    assert r.status_code == 200
    assert r.json()["result"] == {}


def test_tools_list_returns_full_registry(client, read_token):
    """tools/list 与 registry 契约逐项一致（当前 29 个，不增不减）。"""
    expected = registry.contract()["tools"]
    r = _post(client, _rpc("tools/list", {}), read_token)
    assert r.status_code == 200
    tools = r.json()["result"]["tools"]
    assert len(tools) == len(expected)
    assert {t["name"] for t in tools} == {t["name"] for t in expected}
    for t in tools:
        assert t["inputSchema"]["type"] == "object"


# ---------------------------------------------------------------- 工具执行 / 权限
def test_read_tool_allowed_with_read_token(client, read_token):
    r = _post(client, _rpc("tools/call", {"name": "kwey.tree", "arguments": {}}), read_token)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["isError"] is False
    assert _payload(r)["code"] == 0


def test_search_works_over_http(client, read_token):
    r = _post(
        client,
        _rpc("tools/call", {"name": "kwey.search", "arguments": {"query": "2026", "limit": 5}}),
        read_token,
    )
    assert r.status_code == 200
    payload = _payload(r)
    assert payload["code"] == 0
    assert "hits" in payload["data"]


def test_write_tool_forbidden_with_read_token(client, read_token):
    """read token 调写工具 ⇒ 403 标准信封。"""
    r = _post(
        client,
        _rpc("tools/call", {
            "name": "kwey.create",
            "arguments": {"path": "http/禁止.md", "content": "x"},
        }),
        read_token,
    )
    assert r.status_code == 403
    body = r.json()
    assert body["code"] == 403
    assert body["data"] is None


def test_admin_tool_forbidden_with_write_token(client, write_token):
    r = _post(
        client,
        _rpc("tools/call", {
            "name": "kwey.trash.purge",
            "arguments": {"trash_path": "x", "confirm": True},
        }),
        write_token,
    )
    assert r.status_code == 403
    assert r.json()["code"] == 403


def test_write_token_can_call_write_tool(client, write_token):
    r = _post(
        client,
        _rpc("tools/call", {
            "name": "kwey.create",
            "arguments": {"path": "http/允许.md", "content": "写入成功"},
        }),
        write_token,
    )
    assert r.status_code == 200
    payload = _payload(r)
    assert payload["code"] == 0
    assert payload["data"]["path"] == "http/允许.md"


def test_every_registry_tool_reachable(client, admin_token):
    """admin token 下逐个调用（空参数）：全部返回合法 JSON-RPC 响应，无 404/500。"""
    for tool in registry.contract()["tools"]:
        r = _post(
            client,
            _rpc("tools/call", {"name": tool["name"], "arguments": {}}),
            admin_token,
        )
        assert r.status_code == 200, f"{tool['name']} -> {r.status_code}"
        body = r.json()
        assert body.get("jsonrpc") == "2.0"
        assert "result" in body or "error" in body


# ---------------------------------------------------------------- 错误路径
def test_unknown_method_32601(client, read_token):
    r = _post(client, _rpc("does/not/exist", {}, rid=7), read_token)
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == 7
    assert body["error"]["code"] == -32601
    assert "does/not/exist" in body["error"]["message"]


def test_malformed_json_32700(client, read_token):
    r = _post(client, None, read_token, raw=b'{"jsonrpc": "2.0", "method": ')
    assert r.status_code == 200
    body = r.json()
    assert body["id"] is None
    assert body["error"]["code"] == -32700


def test_unknown_tool_is_tool_error(client, read_token):
    """未知工具沿用 stdio 语义：isError=true（不是 JSON-RPC -32601 / HTTP 403）。"""
    r = _post(client, _rpc("tools/call", {"name": "kwey.nope", "arguments": {}}), read_token)
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["isError"] is True
    assert "未知工具" in _payload(r)["message"]


# ---------------------------------------------------------------- 与 stdio 一致性
def test_stdio_parity_for_read_tool(client, vault, read_token):
    """同一工具在 stdio（handle）与 HTTP 上的结果文本完全一致。"""
    msg = _rpc("tools/call", {"name": "kwey.tree", "arguments": {}})
    stdio_result = KweyMCPServer(vault).handle(msg)["result"]
    http_result = _post(client, msg, read_token).json()["result"]
    assert http_result == stdio_result


# ---------------------------------------------------------------- 归因
def test_actor_attribution_from_token(client, write_token, read_token):
    """写工具经 HTTP 执行后，kwey.audit 记录的是 token 名字而非 mcp-stdio。"""
    created = _post(
        client,
        _rpc("tools/call", {
            "name": "kwey.create",
            "arguments": {"path": "http/归因.md", "content": "audit 归因"},
        }),
        write_token,
    )
    assert created.status_code == 200
    assert _payload(created)["code"] == 0

    audit = _post(
        client,
        _rpc("tools/call", {
            "name": "kwey.audit",
            "arguments": {"path": "http/归因.md", "limit": 10},
        }),
        read_token,
    )
    entries = _payload(audit)["data"]["entries"]
    assert entries, "journal 应记录本次写入"
    assert entries[0]["name"] == "http-bot"
    assert entries[0]["role"] == "write"
