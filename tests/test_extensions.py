"""Phase 4：核心/扩展边界注册表与 API 的回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

from app.extensions import CATALOG, ExtensionStore


def _token(client) -> str:
    res = client.post("/api/agent/bootstrap")
    assert res.status_code == 200, res.text
    return res.json()["data"]["token"]


def test_catalog_is_single_source_and_has_two_tiers(client):
    token = _token(client)
    res = client.get("/api/extensions", headers={"X-Kwey-Token": token})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["core_only"] is False and data["disabled"] == []
    assert {c["tier"] for c in data["catalog"]} == {"core", "extension"}
    ids = [c["id"] for c in data["catalog"]]
    assert len(ids) == len(set(ids))
    assert [c["id"] for c in data["catalog"]] == [c["id"] for c in CATALOG]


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
