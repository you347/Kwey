"""跨源写入防护（Origin/Referer/Host）验收。

服务只监听回环，UI 写接口本身不鉴权；恶意页面借用用户浏览器发起跨源写入是
真实威胁。中间件规则（仅 POST/PUT/PATCH/DELETE，且路径以 /api/ 开头）：

| 条件 | 结果 |
|---|---|
| Host 非回环 / 非实际绑定主机 | 403 |
| 有 Origin 且 host 不可信 | 403 |
| 无 Origin 有 Referer 且 host 不可信 | 403 |
| 无 Origin 且无 Referer | 放行（curl / CLI / MCP / 测试） |
| GET/HEAD/OPTIONS | 不检查 |
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from app.agent.auth import TokenStore

NOTE = "/api/note"  # 实际路由为 POST /api/note（任务书写作 /api/notes/note，仓库无此路径）


def _assert_forbidden(resp) -> Dict[str, Any]:
    assert resp.status_code == 403, resp.text
    body = resp.json()
    assert body["code"] == 403
    assert body["data"] is None
    assert body["message"]
    return body


def test_cross_origin_post_403(client):
    _assert_forbidden(client.post(
        NOTE,
        json={"path": "cross/evil.md", "content": "x"},
        headers={"Origin": "https://evil.example"},
    ))


def test_same_origin_post_passes(client):
    r = client.post(
        NOTE,
        json={"path": "cross/same.md", "content": "ok"},
        headers={"Origin": "http://testserver"},
    )
    assert r.status_code == 200
    assert r.json()["code"] == 0


def test_no_origin_post_passes(client):
    """curl / CLI / MCP 无 Origin ⇒ 视为非浏览器客户端，放行。"""
    r = client.post(NOTE, json={"path": "cross/curl.md", "content": "ok"})
    assert r.status_code == 200
    assert r.json()["code"] == 0


def test_cross_origin_referer_403(client):
    _assert_forbidden(client.post(
        NOTE,
        json={"path": "cross/ref.md", "content": "x"},
        headers={"Referer": "https://evil.example/page"},
    ))


def test_same_origin_referer_passes(client):
    r = client.post(
        NOTE,
        json={"path": "cross/ref-ok.md", "content": "ok"},
        headers={"Referer": "http://testserver/index.html"},
    )
    assert r.status_code == 200


def test_forged_host_403(client):
    _assert_forbidden(client.post(
        NOTE,
        json={"path": "cross/host.md", "content": "x"},
        headers={"Host": "evil.example"},
    ))


def test_get_with_bad_origin_still_200(client):
    """只读方法不参与跨源写入拦截。"""
    r = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert r.status_code == 200
    assert r.json()["code"] == 0


@pytest.mark.parametrize("method,path", [
    ("put", NOTE),
    ("delete", NOTE + "?path=cross/none.md"),
])
def test_other_mutating_methods_checked(client, method: str, path: str):
    kwargs = {"headers": {"Origin": "https://evil.example"}}
    if method == "put":
        kwargs["json"] = {"path": "cross/put.md", "content": "x"}
    resp = getattr(client, method)(path, **kwargs)
    _assert_forbidden(resp)


def test_mcp_endpoint_also_protected(client, vault_dir):
    """JSON-RPC 入口同样是写面（例如 kwey.create），跨源必须被中间件拦下。"""
    token = TokenStore(vault_dir).issue("write", "origin-check")["token"]
    r = client.post(
        "/api/agent/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "kwey.create", "arguments": {"path": "cross/mcp.md", "content": "x"}},
        },
        headers={"X-Kwey-Token": token, "Origin": "https://evil.example"},
    )
    _assert_forbidden(r)
