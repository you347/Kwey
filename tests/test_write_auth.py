"""写接口统一令牌校验：全部 /api/* 写路由的令牌契约。

用**未安装 dependency_overrides** 的 app 验证真实链路（其余测试通过 conftest 的
覆盖层跳过鉴权）。应用里的每一条写路由恰好属于下面四组之一：

- ``NEWLY_GUARDED``：由 ``guard.guard_write_routes`` 在应用装配处统一挂上写令牌校验；
- ``SELF_GUARDED``：在函数体内或自身的依赖里校验令牌（早于本轮存在）；
- ``READ_ROUTES_VIA_POST``：用 POST 传参的只读接口，统一挂只读令牌校验；
- ``WRITE_ROUTES_WITHOUT_TOKEN``：保持开放的路由及理由。

后两组定义在 ``app/api/guard.py``。

``test_write_route_inventory_is_complete`` 要求这四组（加上令牌引导）恰好覆盖应用里的
全部写路由：新增写路由必须在这里登记，没有校验的路由会被 ``test_no_token_is_401...``
发现。每条请求只需能通过参数校验、走到鉴权这一步。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient

from app.agent.auth import TokenStore
from app.api import deps
from app.api.guard import READ_ROUTES_VIA_POST, WRITE_METHODS, WRITE_ROUTES_WITHOUT_TOKEN
from app.server import create_app

# (方法, 路径, 传给 TestClient 的关键字参数)
NEWLY_GUARDED = [
    ("post", "/api/canvas/save", {"json": {"path": "auth/probe.canvas"}}),
    ("put", "/api/docx", {"json": {"path": "auth/probe.docx", "html": "<p>x</p>"}}),
    ("post", "/api/graph/linkify", {"json": {"path": "欢迎.md", "mention_path": "欢迎.md"}}),
    ("post", "/api/diagnose/fix", {"json": {"action": "tag", "paths": ["欢迎.md"], "tag": "探针"}}),
    ("post", "/api/history/rollback", {"json": {"hash": "x", "path": "欢迎.md", "confirm": True}}),
    ("post", "/api/image/transform", {"json": {"path": "auth/probe.png", "op": "rotate"}}),
    ("put", "/api/plain-file", {"json": {"path": "auth/probe.txt", "content": "x"}}),
    ("post", "/api/plugins/install", {"json": {"id": "not-exist"}}),
    ("post", "/api/plugins/toggle", {"json": {"id": "not-exist", "enabled": True}}),
    ("post", "/api/plugins/uninstall", {"json": {"id": "not-exist"}}),
    ("post", "/api/provenance/review", {"json": {"path": "欢迎.md", "expected_payload_hash": "x"}}),
    ("post", "/api/review/mark", {"json": {"path": "欢迎.md", "result": "good"}}),
    ("post", "/api/review/schedule", {"json": {"path": "欢迎.md"}}),
    ("delete", "/api/review/schedule", {"params": {"path": "欢迎.md"}}),
    ("post", "/api/search/vector/rebuild", {}),
    ("post", "/api/attachments", {"files": {"file": ("probe.txt", b"x", "text/plain")}}),
    ("put", "/api/settings", {"json": {"theme": "dark"}}),
    ("post", "/api/system/open-external", {"json": {"path": "auth/不存在的文件.md"}}),
    ("post", "/api/templates/apply", {"json": {"template_path": "templates/不存在.md"}}),
    ("delete", "/api/trash", {"params": {"confirm": 1}}),
    ("post", "/api/trash/restore", {"json": {"trash_path": ".trash/不存在.md"}}),
    ("post", "/api/vector/model/download", {}),
    ("post", "/api/vector/reindex", {"json": {}}),
    ("post", "/api/views", {"json": {"definition": {"name": "探针"}}}),
    ("post", "/api/views/ai", {"json": {"prompt": "探针"}}),
    ("put", "/api/views/cell", {"json": {"path": "欢迎.md", "key": "探针", "value": "x"}}),
    ("delete", "/api/views/{slug}", {}),
    ("put", "/api/views/{slug}", {"json": {"definition": {"name": "探针"}}}),
    # 整库备份 / 恢复（R1）
    ("post", "/api/backup", {}),
    ("post", "/api/backup/restore", {"json": {"name": "not-exist.zip", "confirm": True}}),
    ("post", "/api/backup/restore-upload", {
        "files": {"file": ("probe.zip", b"not a zip", "application/zip")},
        "data": {"confirm": "true"},
    }),
    # 扩展预设（新库默认 / 首启向导 / 设置页一键预设）
    ("post", "/api/extensions/preset", {"json": {"preset": "full"}}),
    # 本地使用指标事件（默认不上传；只写 .kwey/usage-events.jsonl）
    ("post", "/api/usage/event", {"json": {"name": "app_open"}}),
]

SELF_GUARDED = [
    ("post", "/api/agent/chat", {"json": {"resume": {}, "context": {}}}),
    ("post", "/api/agent/feedback", {"json": {"id": "x", "rating": "x"}}),
    ("post", "/api/agent/link", {"json": {"from_": "x", "to": "x"}}),
    ("post", "/api/agent/mcp", {}),
    ("delete", "/api/agent/note", {"params": {"path": "x"}}),
    ("post", "/api/agent/note", {"json": {"path": "x", "frontmatter": {}}}),
    ("put", "/api/agent/note", {"json": {"path": "x", "frontmatter": {}, "base_mtime": 1.0}}),
    ("post", "/api/agent/organize/apply", {"json": {"ops": []}}),
    ("post", "/api/agent/organize/preview", {"json": {"instruction": "x", "paths": [], "ops": []}}),
    ("put", "/api/agent/provider-config", {"json": {"endpoint": "x"}}),
    ("post", "/api/agent/render", {"json": {"content": "x"}}),
    ("post", "/api/agent/tags", {"json": {"path": "x", "add": [], "remove": []}}),
    ("post", "/api/agent/tokens", {"json": {"action": "x", "role": "x", "name": "x", "token": "x"}}),
    ("post", "/api/agent/tool", {"json": {"name": "x"}}),
    ("post", "/api/autopush/bind", {"json": {"url": "x"}}),
    ("put", "/api/autopush/config", {"json": {"enabled": True}}),
    ("post", "/api/autopush/run", {}),
    ("post", "/api/capture", {"json": {"text": "x", "title": "x"}}),
    ("post", "/api/clip/preview", {"json": {"url": "x", "path": "x", "tags": []}}),
    ("post", "/api/clip/url", {"json": {"url": "x", "path": "x", "tags": []}}),
    ("post", "/api/compile/apply", {"json": {"ops": []}}),
    ("post", "/api/compile/preview", {"json": {"instruction": "x", "raw_dir": "x", "wiki_dir": "x", "paths": []}}),
    ("post", "/api/duty/pause", {"json": {"duty_id": "x"}}),
    ("post", "/api/duty/proposals/{proposal_id}/decision", {"json": {"version": 1, "decision": "x", "approval_grant": "x"}}),
    ("put", "/api/duty/{duty_id}", {"json": {"enabled": True, "scope": [], "schedule": {}, "limits": {}, "config_version": 1}}),
    ("post", "/api/duty/{duty_id}/run", {"json": {"config_version": 1}}),
    ("put", "/api/extensions", {"json": {"core_only": True, "disabled": []}}),
    ("post", "/api/files/create-dir", {"json": {"name": "x"}}),
    ("post", "/api/files/create-note", {"json": {"name": "x"}}),
    ("delete", "/api/files/dir", {"params": {"path": "x"}}),
    ("post", "/api/files/move", {"json": {"path": "x"}}),
    ("post", "/api/files/rename", {"json": {"path": "x", "new_name": "x"}}),
    ("post", "/api/import/apply", {"json": {"source": "x"}}),
    ("post", "/api/import/scan", {"json": {"source": "x"}}),
    ("post", "/api/inbox/apply", {"json": {"items": []}}),
    ("post", "/api/inbox/suggest", {"json": {"paths": []}}),
    ("post", "/api/memory/inject", {"json": {}}),
    ("post", "/api/memory/update", {"json": {"diff_result": {}}}),
    ("put", "/api/memory/{section}", {"json": {}}),
    ("delete", "/api/note", {"params": {"path": "x"}}),
    ("post", "/api/note", {"json": {"path": "x", "frontmatter": {}}}),
    ("put", "/api/note", {"json": {"path": "x", "frontmatter": {}, "base_mtime": 1.0}}),
    ("post", "/api/note/render", {"json": {"path": "x", "content": "x"}}),
    ("post", "/api/rag/ask", {"json": {"question": "x", "max_chars": 1, "as_of": "x"}}),
    ("post", "/api/session/drafts", {"json": {"payload": {}}}),
    ("post", "/api/session/drafts/preview", {"json": {"payload": {}}}),
    ("post", "/api/session/drafts/{draft_id}/decision", {"json": {"decision": "x", "version": 1, "approval_grant": "x"}}),
    ("post", "/api/telemetry/client-error", {"json": {}}),
    ("delete", "/api/theme/custom", {}),
    ("put", "/api/theme/custom", {"json": {}}),
    ("post", "/api/theme/generate", {"json": {"request": "x"}}),
]

# 令牌引导有自己的签发逻辑，不属于「需要令牌」的写接口。
BOOTSTRAP = ("post", "/api/agent/bootstrap", {})

# 带有效写令牌执行时会产生真实副作用的请求，不放进「写令牌可通过」的用例。
SKIP_WITH_WRITE_TOKEN = {
    "/api/vector/model/download": "会真的从网络下载向量模型",
}


def _open_requests(vault_dir) -> List[Tuple[str, str, Dict[str, Any]]]:
    """保持开放的路由：用真实知识库路径，证明不带令牌也能走完处理逻辑。"""
    root = str(vault_dir)
    return [
        ("post", "/api/vault/inspect", {"json": {"path": root}}),
        ("post", "/api/vault/open", {"json": {"path": root}}),
        ("post", "/api/vaults/forget", {"json": {"path": root}}),
    ]


# 用 POST 传参的只读接口：没有令牌同样 401，只读令牌即可放行。
READ_ONLY_POST = [
    ("post", "/api/views/query", {"json": {"definition": {"name": "探针"}}}),
    ("post", "/api/image/ocr", {"json": {"path": "auth/不存在的图片.png"}}),
]


# 路径参数的取值：清单里登记的是路由模板（``/api/views/{slug}``），发请求时再代入。
PATH_VALUES = {"proposal_id": "x", "duty_id": "x", "section": "x", "draft_id": "x", "slug": "not-exist"}


def _call(client: TestClient, method: str, url: str, kwargs: Dict[str, Any], token: str = None):
    headers = {"X-Kwey-Token": token} if token else {}
    return getattr(client, method)(url.format(**PATH_VALUES), headers=headers, **kwargs)


def _api_write_routes(app) -> set:
    """应用里全部 /api/* 写路由，记作 ``"方法 路径"``。"""
    found = set()
    stack = list(app.routes)
    while stack:
        route = stack.pop()
        # 新版 FastAPI 把 include_router 的路由收在惰性的路由组里，展开后再看
        nested = getattr(route, "effective_candidates", None)
        if nested is not None:
            stack.extend(nested())
            continue
        path = getattr(route, "path", None) or ""
        methods = getattr(route, "methods", None) or set()
        for method in methods & WRITE_METHODS:
            if path.startswith("/api/"):
                found.add(f"{method.lower()} {path}")
    return found


@pytest.fixture
def strict_client(services):
    """不带鉴权覆盖层的客户端。"""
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
    return TokenStore(vault_dir).issue(role, f"pytest-{role}")["token"]


# ------------------------------------------------------------------ 没有令牌
def test_no_token_is_401_for_every_write_route(strict_client, vault_dir):
    """全部写路由：没有令牌一律 401；保持开放的路由与令牌引导除外。"""
    open_urls = {url for _m, url, _kw in _open_requests(vault_dir)}
    problems = []
    checked = 0
    rows = NEWLY_GUARDED + SELF_GUARDED + READ_ONLY_POST + [BOOTSTRAP] + _open_requests(vault_dir)
    for method, url, kwargs in rows:
        resp = _call(strict_client, method, url, kwargs)
        if url == BOOTSTRAP[1]:
            ok = resp.status_code == 200 and resp.json()["data"]["token"]
        elif url in open_urls:
            # 保持开放：请求应走到处理逻辑，而不是停在鉴权（401）或权限闸门（403）
            ok = resp.status_code not in (401, 403)
        else:
            ok = resp.status_code == 401 and resp.json()["code"] == 401
            checked += 1
        if not ok:
            problems.append(f"{method.upper()} {url} -> {resp.status_code} {resp.text[:120]}")
    assert checked == len(NEWLY_GUARDED) + len(SELF_GUARDED) + len(READ_ONLY_POST)
    assert problems == []


def test_open_write_routes_work_before_any_vault_is_opened(strict_client_without_vault):
    """打开知识库之前的引导链路不能依赖令牌：令牌库在知识库里，此时还没有令牌。"""
    client = strict_client_without_vault
    assert client.get("/api/health").status_code == 200
    # 令牌引导在未打开知识库时无从签发，但不因缺少令牌而被拒
    bootstrap = client.post("/api/agent/bootstrap", json={})
    assert bootstrap.status_code == 400  # vault 未打开（前置条件），不是 401

    missing = client.post("/api/vault/inspect", json={"path": "Z:/不存在的目录"})
    assert missing.status_code == 404
    assert client.post("/api/vaults/forget", json={"path": "Z:/不存在的目录"}).json()["data"] == {
        "removed": False
    }


def test_open_write_routes_work_without_token(strict_client, vault_dir):
    client = strict_client
    for method, url, kwargs in _open_requests(vault_dir):
        resp = _call(client, method, url, kwargs)
        # 图片 OCR 传入的是不存在的文件：404 说明请求已走到处理逻辑
        assert resp.status_code not in (401, 403), (url, resp.status_code, resp.text)
    for method, url, kwargs in _open_requests(vault_dir)[:3]:
        assert _call(client, method, url, kwargs).status_code == 200, url
    assert client.get("/api/health").status_code == 200
    boot = client.post("/api/agent/bootstrap", json={})
    assert boot.status_code == 200 and boot.json()["data"]["token"]


def test_read_only_post_routes_need_only_a_read_token(strict_client, vault_dir):
    """用 POST 传参的只读接口：没有令牌 401，只读令牌即可（请求走到处理逻辑，不停在鉴权）。"""
    client = strict_client
    for method, url, kwargs in READ_ONLY_POST:
        assert _call(client, method, url, kwargs).status_code == 401, url
        resp = _call(client, method, url, kwargs, _token(vault_dir, "read"))
        # 图片 OCR 传入的是不存在的文件：404 同样说明请求已走到处理逻辑
        assert resp.status_code not in (401, 403), (url, resp.status_code, resp.text)
        resp = _call(client, method, url, kwargs, _token(vault_dir, "write"))
        assert resp.status_code not in (401, 403), (url, resp.status_code, resp.text)
    assert {url for _m, url, _kw in READ_ONLY_POST} == set(READ_ROUTES_VIA_POST)


# ------------------------------------------------------------------ 令牌级别
def test_read_token_cannot_run_newly_guarded_writes(strict_client, vault_dir):
    """只读令牌不能执行写操作：403，且不产生任何副作用。"""
    token = _token(vault_dir, "read")
    problems = []
    for method, url, kwargs in NEWLY_GUARDED:
        resp = _call(strict_client, method, url, kwargs, token)
        if resp.status_code != 403 or resp.json()["code"] != 403:
            problems.append(f"{method.upper()} {url} -> {resp.status_code} {resp.text[:120]}")
    assert problems == []


def test_read_token_rejected_before_side_effects(strict_client, vault_dir):
    """被拒的写请求不能先改了数据再报 403。"""
    token = _token(vault_dir, "read")
    client = strict_client
    vault = deps.require_vault()
    vault.create_note("待清空.md", content="# 待清空")
    trash_path = vault.delete_note("待清空.md")
    # 读接口收紧后，读回状态也要带只读令牌（403 的写请求本身不带作用）
    read_headers = {"X-Kwey-Token": token}
    before = client.get("/api/settings", headers=read_headers).json()["data"]["theme"]

    resp = _call(client, "delete", "/api/trash", {"params": {"path": trash_path}}, token)
    assert resp.status_code == 403
    assert any(item["trash_path"] == trash_path for item in client.get("/api/trash", headers=read_headers).json()["data"]["items"])
    resp = _call(client, "put", "/api/settings", {"json": {"theme": "light" if before != "light" else "dark"}}, token)
    assert resp.status_code == 403
    assert client.get("/api/settings", headers=read_headers).json()["data"]["theme"] == before


# ------------------------------------------------------------------ 写令牌
def test_write_token_passes_newly_guarded_writes(strict_client, vault_dir):
    """写令牌满足全部新增校验（请求随后由处理逻辑决定结果，不再停在鉴权）。"""
    token = _token(vault_dir, "write")
    problems = []
    checked = 0
    for method, url, kwargs in NEWLY_GUARDED:
        if url in SKIP_WITH_WRITE_TOKEN:
            continue
        resp = _call(strict_client, method, url, kwargs, token)
        checked += 1
        if resp.status_code in (401, 403):
            problems.append(f"{method.upper()} {url} -> {resp.status_code} {resp.text[:120]}")
    assert checked == len(NEWLY_GUARDED) - len(SKIP_WITH_WRITE_TOKEN)
    assert problems == []


def test_write_token_can_really_write(strict_client, vault_dir):
    """写令牌下新增校验的接口确实能把事办成，而不是只放行到报错。"""
    token = _token(vault_dir, "write")
    client = strict_client
    vault = deps.require_vault()

    resp = _call(client, "put", "/api/settings", {"json": {"theme": "light"}}, token)
    assert resp.status_code == 200 and resp.json()["data"]["theme"] == "light"

    resp = _call(client, "put", "/api/views/cell", {"json": {"path": "欢迎.md", "key": "评级", "value": "甲"}}, token)
    assert resp.status_code == 200, resp.text
    note = _call(client, "get", "/api/note", {"params": {"path": "欢迎.md"}}, token)
    assert note.json()["data"]["frontmatter"]["评级"] == "甲"

    vault.create_note("待恢复.md", content="# 待恢复")
    trash_path = vault.delete_note("待恢复.md")
    resp = _call(client, "post", "/api/trash/restore", {"json": {"trash_path": trash_path}}, token)
    assert resp.status_code == 200, resp.text
    assert (vault.paths.root / "待恢复.md").is_file()


# ------------------------------------------------------------------ MCP 权限闸门
def _mcp_purge(client, token):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "kwey.trash.purge", "arguments": {"trash_path": ".trash/不存在.md", "confirm": True}},
    }
    headers = {"X-Kwey-Token": token} if token else {}
    return client.post("/api/agent/mcp", json=body, headers=headers)


def test_mcp_trash_purge_needs_admin_token(strict_client, vault_dir):
    """MCP 一侧：清空回收站是 admin 工具，read / write 令牌都是 403，admin 才放行。"""
    assert _mcp_purge(strict_client, None).status_code == 401
    assert _mcp_purge(strict_client, _token(vault_dir, "read")).status_code == 403
    assert _mcp_purge(strict_client, _token(vault_dir, "write")).status_code == 403
    allowed = _mcp_purge(strict_client, _token(vault_dir, "admin"))
    assert allowed.status_code == 200
    assert "result" in allowed.json() and "error" not in allowed.json()


# ------------------------------------------------------------------ 清单完整性
def test_write_route_inventory_is_complete():
    """登记的写路由与应用里的实际写路由一一对应：新增写路由必须在这里归类。"""
    app = create_app()
    actual = _api_write_routes(app)
    listed = {f"{m} {url}" for m, url, _kw in NEWLY_GUARDED + SELF_GUARDED + [BOOTSTRAP]}
    listed |= {f"post {path}" for path in WRITE_ROUTES_WITHOUT_TOKEN}
    listed |= {f"post {path}" for path in READ_ROUTES_VIA_POST}
    assert set(WRITE_ROUTES_WITHOUT_TOKEN) == {
        "/api/vault/open", "/api/vault/inspect", "/api/vaults/forget",
    }, "保持开放的路由有增减：请同步更新本清单与说明文档"
    assert listed == actual, {
        "未登记": sorted(actual - listed),
        "已不存在": sorted(listed - actual),
    }
    assert not {url for _m, url, _kw in NEWLY_GUARDED} & set(WRITE_ROUTES_WITHOUT_TOKEN)
    assert not set(WRITE_ROUTES_WITHOUT_TOKEN) & set(READ_ROUTES_VIA_POST)
