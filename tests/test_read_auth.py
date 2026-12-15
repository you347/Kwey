"""读接口统一令牌校验：全部 /api/* GET 的令牌契约。

与 ``test_write_auth.py`` 同一思路，用**未安装 dependency_overrides** 的 app 验证真实链路：

- 每条 ``/api/*`` GET 路由要么挂了 ``require_read_token`` / ``require_write_token`` 依赖，
  要么在 ``guard.READ_ROUTES_WITHOUT_TOKEN`` 白名单里（打开知识库前必须可用的引导链路）；
- 没有令牌访问受保护读接口一律 401；只读令牌即可读取；写/管理令牌同样可读；
- 白名单接口不带令牌仍可用（health、最近知识库列表）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.agent.auth import TokenStore
from app.api import deps
from app.api.guard import (
    READ_METHODS,
    READ_ROUTES_WITHOUT_TOKEN,
    require_read_token,
    require_write_token,
)
from app.server import create_app


def _api_get_routes(app) -> set:
    """应用里全部 /api/* GET 路由（``METHOD path``）。"""
    found = set()
    stack = list(app.routes)
    while stack:
        route = stack.pop()
        nested = getattr(route, "effective_candidates", None)
        if nested is not None:
            stack.extend(nested())
            continue
        path = getattr(route, "path", None) or ""
        methods = getattr(route, "methods", None) or set()
        if path.startswith("/api/") and (methods & READ_METHODS):
            found.add(path)
    return found


def _route_dependencies(app, path: str):
    stack = list(app.routes)
    while stack:
        route = stack.pop()
        nested = getattr(route, "effective_candidates", None)
        if nested is not None:
            stack.extend(nested())
            continue
        if (getattr(route, "path", None) or "") == path and (
            (getattr(route, "methods", None) or set()) & READ_METHODS
        ):
            return route.dependencies
    return []


@pytest.fixture
def strict_client(services):
    """不带鉴权覆盖层的客户端（vault 已打开，令牌库为空）。"""
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def strict_client_without_vault():
    """未打开任何知识库：此时签不出令牌。"""
    deps.reset_services()
    with TestClient(create_app()) as c:
        yield c
    deps.reset_services()


def _token(vault_dir, role: str) -> str:
    return TokenStore(vault_dir).issue(role, f"pytest-read-{role}")["token"]


def test_every_api_get_route_is_guarded_or_whitelisted():
    """新增读路由必须被 guard_read_routes 覆盖，或登记到 READ_ROUTES_WITHOUT_TOKEN。"""
    app = create_app()
    routes = _api_get_routes(app)
    assert routes, "没有发现任何 /api GET 路由"
    problems = []
    for path in sorted(routes):
        if path in READ_ROUTES_WITHOUT_TOKEN:
            continue
        deps_ = _route_dependencies(app, path)
        guarded = any(
            getattr(dep, "dependency", None) in (require_read_token, require_write_token)
            for dep in deps_
        )
        if not guarded:
            problems.append(path)
    assert problems == [], f"未挂令牌校验的 /api GET 路由: {problems}"


@pytest.mark.parametrize(
    "path",
    [
        "/api/settings",
        "/api/vault/info",
        "/api/tree",
        "/api/search?q=x",
        "/api/pulse",
        "/api/graph/tags",
        "/api/duty",
        "/api/agent/provider-config",
        "/api/preview?path=欢迎.md",
        "/api/preview/thumb?path=欢迎.md",
        "/api/extensions",
        "/api/memory",
        "/api/inbox",
        "/api/backup",
        "/api/usage/summary",
    ],
)
def test_no_token_is_401_for_protected_reads(strict_client, path):
    resp = strict_client.get(path)
    assert resp.status_code == 401, (path, resp.status_code, resp.text[:120])
    assert resp.json()["code"] == 401


def test_whitelisted_reads_work_without_token(strict_client):
    """打开知识库前必须可用的读接口保持开放。"""
    assert strict_client.get("/api/health").status_code == 200
    recent = strict_client.get("/api/vaults/recent")
    assert recent.status_code == 200 and recent.json()["code"] == 0


def test_whitelisted_reads_work_before_any_vault_is_opened(strict_client_without_vault):
    client = strict_client_without_vault
    assert client.get("/api/health").status_code == 200
    # 未打开知识库时最近列表照常返回（来自用户目录的注册表，不接触知识库），不得被 401 拦住
    recent = client.get("/api/vaults/recent")
    body = recent.json()
    assert recent.status_code == 200 and body["code"] == 0 and isinstance(body["data"]["items"], list)


def test_read_token_can_read_protected_endpoints(strict_client, vault_dir):
    token = _token(vault_dir, "read")
    headers = {"X-Kwey-Token": token}
    for path in ("/api/settings", "/api/tree", "/api/vault/info", "/api/search?q=欢迎", "/api/pulse"):
        resp = strict_client.get(path, headers=headers)
        assert resp.status_code == 200, (path, resp.status_code, resp.text[:160])


def test_write_token_can_also_read(strict_client, vault_dir):
    token = _token(vault_dir, "write")
    resp = strict_client.get("/api/settings", headers={"X-Kwey-Token": token})
    assert resp.status_code == 200
    resp = strict_client.get("/api/settings", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
