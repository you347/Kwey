"""Phase 1 可选补强 / 本轮收口：笔记与文件端点的令牌鉴权。

用**未安装 dependency_overrides** 的 app 验证真实链路，避免测试替身掩盖漏洞。
其余测试仍通过 conftest 的覆盖层跳过这一层鉴权，保证既有 1579 个用例零回归。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agent.auth import TokenStore
from app.server import create_app

READ_ENDPOINTS = [
    ("get", "/api/note", {"path": "欢迎.md"}),
    ("get", "/api/note/resolve", {"target": "欢迎"}),
    ("get", "/api/note/render", {"path": "欢迎.md"}),
    ("post", "/api/note/render", {"path": "欢迎.md", "content": "# 标题"}),
    ("get", "/api/note/embed", {"path": "欢迎.md"}),
    ("get", "/api/note/outline", {"path": "欢迎.md"}),
]

WRITE_ENDPOINTS = [
    ("post", "/api/note", {"path": "auth/x.md", "content": "x"}),
    ("put", "/api/note", {"path": "欢迎.md", "content": "x"}),
    ("delete", "/api/note", {"path": "auth/x.md"}),
    ("post", "/api/files/create-note", {"dir": "", "name": "auth-file"}),
    ("post", "/api/files/create-dir", {"dir": "", "name": "auth-dir"}),
    ("post", "/api/files/rename", {"path": "auth/x.md", "new_name": "y.md"}),
    ("post", "/api/files/move", {"path": "auth/x.md", "new_dir": "auth"}),
    ("delete", "/api/files/dir", {"path": "auth"}),
]


@pytest.fixture
def strict_client(services):
    """不带鉴权覆盖层的客户端。"""
    with TestClient(create_app()) as c:
        yield c


def _call(client, method, url, payload, headers=None):
    kwargs = {"headers": headers or {}}
    if method in {"get", "delete"}:
        kwargs["params"] = payload
    else:
        kwargs["json"] = payload
    return getattr(client, method)(url, **kwargs)


@pytest.mark.parametrize("method,url,payload", READ_ENDPOINTS + WRITE_ENDPOINTS)
def test_no_token_is_401(strict_client, method, url, payload):
    resp = _call(strict_client, method, url, payload)
    assert resp.status_code == 401, (url, resp.text)


@pytest.mark.parametrize("method,url,payload", WRITE_ENDPOINTS)
def test_read_token_cannot_write_403(strict_client, vault_dir, method, url, payload):
    token = TokenStore(vault_dir).issue("read", "只读")["token"]
    resp = _call(strict_client, method, url, payload, {"X-Kwey-Token": token})
    assert resp.status_code == 403, (url, resp.text)


@pytest.mark.parametrize("method,url,payload", READ_ENDPOINTS)
def test_read_token_can_read(strict_client, vault_dir, method, url, payload):
    token = TokenStore(vault_dir).issue("read", "只读")["token"]
    resp = _call(strict_client, method, url, payload, {"X-Kwey-Token": token})
    assert resp.status_code == 200, (url, resp.text)


def test_write_token_can_create_and_read(strict_client, vault_dir):
    token = TokenStore(vault_dir).issue("write", "写入")["token"]
    headers = {"X-Kwey-Token": token}
    created = strict_client.post(
        "/api/files/create-note", json={"dir": "", "name": "auth-ok"}, headers=headers
    )
    assert created.status_code == 200 and created.json()["code"] == 0
    got = strict_client.get("/api/note", params={"path": "auth-ok.md"}, headers=headers)
    assert got.status_code == 200


def test_health_and_bootstrap_are_public(strict_client):
    """打开 vault 前的引导链路仍保持白名单，否则本地 UI 会陷入 401 死锁。"""
    assert strict_client.get("/api/health").status_code == 200
    assert strict_client.post("/api/agent/bootstrap").status_code == 200
