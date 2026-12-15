"""Phase 4：核心/扩展边界注册表与 API 的回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

from app.extensions import CATALOG, PRESET_ENABLED, PRESET_META, ExtensionStore, preset_state
from app.api import deps


def _token(client) -> str:
    res = client.post("/api/agent/bootstrap")
    assert res.status_code == 200, res.text
    return res.json()["data"]["token"]


def test_catalog_is_single_source_and_has_two_tiers(client, vault_dir):
    # 先归一到全部开启（新库默认精简、老库默认全开；本用例只验清单单一真源）
    ExtensionStore(vault_dir).save({"core_only": False, "disabled": []})
    token = _token(client)
    res = client.get("/api/extensions", headers={"X-Kwey-Token": token})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["core_only"] is False and data["disabled"] == []
    assert {c["tier"] for c in data["catalog"]} == {"core", "extension"}
    ids = [c["id"] for c in data["catalog"]]
    assert len(ids) == len(set(ids))
    assert [c["id"] for c in data["catalog"]] == [c["id"] for c in CATALOG]
    assert data["default_preset"] == "focused"
    assert [item["id"] for item in data["presets"]] == [item["id"] for item in PRESET_META]
    assert {item["id"] for item in data["presets"]} == set(PRESET_ENABLED)


def test_extensions_require_token(client):
    assert client.get("/api/extensions").status_code == 401
    assert client.put("/api/extensions", json={"core_only": True}).status_code == 401


def test_toggle_persists_and_filters_unknown_ids(client, vault_dir):
    token = _token(client)
    headers = {"X-Kwey-Token": token}
    res = client.put(
        "/api/extensions",
        json={"core_only": True, "disabled": ["ai", "不存在的扩展"]},
        headers=headers,
    )
    assert res.status_code == 200, res.text
    state = res.json()["data"]
    assert state["core_only"] is True and state["disabled"] == ["ai"]

    path: Path = vault_dir / ".kwey" / "extensions.json"
    assert json.loads(path.read_text(encoding="utf-8")) == state
    again = client.get("/api/extensions", headers=headers).json()["data"]
    assert again["core_only"] is True and again["disabled"] == ["ai"]


def test_store_is_enabled_and_core_is_always_on(vault_dir):
    store = ExtensionStore(vault_dir)
    assert store.is_enabled("core") is True
    assert store.is_enabled("ai") is True
    store.save({"core_only": True})
    assert store.is_enabled("ai") is False
    assert store.is_enabled("core") is True
    store.save({"core_only": False, "disabled": ["ai"]})
    assert store.is_enabled("ai") is False
    assert store.is_enabled("health") is True


def test_command_extension_lookup():
    store = ExtensionStore(Path("."))
    assert store.command_extension("rag.open") == "ai"
    assert store.command_extension("plugin:demo:check") == "plugins"
    assert store.command_extension("theme.generate") == "ai-theme"
    assert store.command_extension("search") is None  # 核心命令不受开关影响


# ------------------------------------------------------------------ 预设 / 新库默认
def _fresh_root(tmp_path, name="新库", kwey=False):
    root = tmp_path / name
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "a.md").write_text("# a\n\n内容\n", encoding="utf-8")
    if kwey:
        (root / ".kwey").mkdir(exist_ok=True)
    return root


def test_new_vault_gets_focused_preset_on_first_open(tmp_path):
    root = _fresh_root(tmp_path)
    deps.reset_services()
    try:
        deps.init_services(root, open_now=True)
        store = ExtensionStore(root)
        state = store.state()
        assert state == preset_state("focused")
        assert "views" not in state["disabled"]
        assert "ai" in state["disabled"] and "duty" in state["disabled"]
        assert store.is_enabled("views") is True and store.is_enabled("ai") is False
        assert (root / ".kwey" / "extensions.json").is_file()
    finally:
        deps.reset_services()


def test_existing_vault_keeps_all_enabled_without_touching_file(tmp_path):
    root = _fresh_root(tmp_path, "老库", kwey=True)
    deps.reset_services()
    try:
        deps.init_services(root, open_now=True)
        store = ExtensionStore(root)
        assert store.state() == {"core_only": False, "disabled": []}
        assert store.is_enabled("ai") is True and store.is_enabled("duty") is True
        assert not (root / ".kwey" / "extensions.json").exists(), "老库不应被自动写入预设文件"
    finally:
        deps.reset_services()


def test_preset_route_applies_each_purpose(client, vault_dir):
    token = _token(client)
    headers = {"X-Kwey-Token": token}
    expected_enabled = {
        "focused": {"views"},
        "writer": {"views", "health"},
        "researcher": {"views", "health", "ai"},
        "agent": {"views", "ai", "duty", "autopush", "plugins", "ai-theme"},
        "full": {c["id"] for c in CATALOG if c["tier"] == "extension"},
    }
    for preset, enabled in expected_enabled.items():
        res = client.post("/api/extensions/preset", json={"preset": preset}, headers=headers)
        assert res.status_code == 200, (preset, res.text)
        state = res.json()["data"]
        assert state["core_only"] is False
        ext_ids = {c["id"] for c in CATALOG if c["tier"] == "extension"}
        assert set(state["disabled"]) == ext_ids - enabled, preset
        got = client.get("/api/extensions", headers=headers).json()["data"]
        assert got["disabled"] == state["disabled"] and got["core_only"] is False

    bad = client.post("/api/extensions/preset", json={"preset": "不存在"}, headers=headers)
    assert bad.status_code == 400
    read_token = _token(client)  # 同一 admin 令牌也覆盖写；另签一个只读角色验证 403
    from app.agent.auth import TokenStore
    ro = TokenStore(vault_dir).issue("read", "pytest-ext-read")["token"]
    forbidden = client.post("/api/extensions/preset", json={"preset": "full"},
                            headers={"X-Kwey-Token": ro})
    assert forbidden.status_code == 403
    assert client.post("/api/extensions/preset", json={"preset": "full"}).status_code == 401
    assert read_token


def test_put_extensions_accepts_preset_field(client, vault_dir):
    token = _token(client)
    headers = {"X-Kwey-Token": token}
    res = client.put("/api/extensions", json={"preset": "agent"}, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["data"] == preset_state("agent")
    bad = client.put("/api/extensions", json={"preset": "nope"}, headers=headers)
    assert bad.status_code == 400
