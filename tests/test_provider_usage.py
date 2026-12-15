"""Provider 用量捕获与单价配置：值班金额预算的数据来源。"""

from __future__ import annotations

import json

from app.agent.provider import AgentProvider


def _provider(tmp_path, monkeypatch, payload):
    provider = AgentProvider(tmp_path)
    provider.config.update(
        endpoint="http://stub.local/v1", api_key="k", model="m", protocol="openai"
    )
    raw = json.dumps(payload, ensure_ascii=False)
    monkeypatch.setattr(provider, "_post", lambda *a, **k: raw)
    return provider


def test_chat_captures_usage_and_resets_without_it(tmp_path, monkeypatch):
    provider = _provider(
        tmp_path,
        monkeypatch,
        {
            "choices": [{"message": {"content": "你好"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        },
    )
    result = provider.chat([{"role": "user", "content": "x"}])
    assert result["content"] == "你好"
    assert provider.last_usage == {
        "prompt_tokens": 12,
        "completion_tokens": 5,
        "total_tokens": 17,
    }

    # 下一次响应没有 usage：不能沿用上一次的用量
    monkeypatch.setattr(
        provider, "_post",
        lambda *a, **k: json.dumps({"choices": [{"message": {"content": "再答"}}]}),
    )
    provider.chat([{"role": "user", "content": "x"}])
    assert provider.last_usage is None


def test_usage_ignores_malformed_values(tmp_path, monkeypatch):
    provider = _provider(
        tmp_path,
        monkeypatch,
        {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": "x"}},
    )
    provider.chat([{"role": "user", "content": "x"}])
    assert provider.last_usage is None


def test_price_config_defaults_and_validation(tmp_path):
    provider = AgentProvider(tmp_path)
    assert provider.config["price_input_per_million"] == 0.0
    assert provider.config["price_output_per_million"] == 0.0
    (tmp_path / ".kwey").mkdir()
    (tmp_path / ".kwey" / "provider.json").write_text(
        json.dumps({"price_input_per_million": 2.5, "price_output_per_million": -1}),
        encoding="utf-8",
    )
    loaded = AgentProvider(tmp_path)
    assert loaded.config["price_input_per_million"] == 2.5
    assert loaded.config["price_output_per_million"] == 0.0
