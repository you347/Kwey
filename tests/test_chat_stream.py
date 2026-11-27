"""聊天 SSE 增量输出：delta 先到、message 仍是完整正文（前端去重覆盖）。"""

from __future__ import annotations

import json

from app.agent.auth import TokenStore
from app.agent.kernel import _can_stream
from app.agent.provider import AgentProvider


def _token(vault) -> str:
    return TokenStore(vault.paths.root).issue("admin", "test")["token"]


def _events(resp):
    assert resp.status_code == 200, resp.text
    lines = [ln for ln in resp.text.splitlines() if ln.startswith("data: ")]
    return [json.loads(ln[len("data: "):]) for ln in lines]


def test_chat_route_streams_deltas_then_full_message(client, vault, monkeypatch):
    def fake_stream(self, messages, tools=None, extra_body=None, timeout=None):
        yield {"type": "delta", "content": "你"}
        yield {"type": "delta", "content": "好"}
        yield {"type": "final", "message": {"content": "你好", "tool_calls": []}}

    monkeypatch.setattr(AgentProvider, "stream_chat", fake_stream)
    resp = client.post(
        "/api/agent/chat",
        headers={"X-Kwey-Token": _token(vault)},
        json={"messages": [{"role": "user", "content": "hi"}]},
    )
    events = _events(resp)

    assert [e["type"] for e in events] == ["delta", "delta", "message", "done"]
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "你好"
    # 终态 message 仍是完整正文（契约不变，前端按已收 delta 覆盖而不是追加）
    assert events[2]["content"] == "你好"
    assert events[-1]["messages"][-1]["content"] == "你好"


def test_can_stream_detects_monkeypatched_chat(vault, monkeypatch):
    """脚本化 chat（测试 / 扩展）时内核自动退回阻塞路径，fake 无需实现流式。"""
    provider = AgentProvider(vault.paths.root)
    assert _can_stream(provider) is True

    monkeypatch.setattr(
        AgentProvider, "chat",
        lambda self, messages, tools=None: {"content": "x", "tool_calls": []},
    )
    assert _can_stream(provider) is False
