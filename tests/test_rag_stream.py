"""RAG 流式问答（SSE）：meta → delta* → done，终态载荷与同步 /ask 完全一致。"""

from __future__ import annotations

import json

import pytest

from app.agent.auth import TokenStore
from app.agent.provider import ProviderError
from app.api import routes_rag
from app.server import create_app


@pytest.fixture
def client(services, vault_dir):
    from fastapi.testclient import TestClient

    token = TokenStore(vault_dir).issue("admin", "test")["token"]
    with TestClient(create_app(), headers={"X-Kwey-Token": token}) as c:
        yield c


def _events(resp):
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    out = []
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[len("data: "):]))
    return out


@pytest.fixture
def ctx():
    return {
        "text": "【参考资料】欢迎笔记讲双链",
        "sources": [{"path": "欢迎.md", "score": 1.0, "reason": "fts"}],
        "freshness": {},
    }


def test_stream_event_sequence_and_terminal_shape(client, monkeypatch, ctx):
    monkeypatch.setattr(routes_rag, "build_context", lambda *a, **k: ctx)

    def fake_stream(question, ctx_text, vault):
        yield {"type": "delta", "content": "答案 [[欢迎.md]]"}
        yield {"type": "delta", "content": "，补充一句。"}
        yield {"type": "final", "message": {"content": "答案 [[欢迎.md]]，补充一句。", "tool_calls": []}}

    monkeypatch.setattr(routes_rag, "_provider_answer_stream", fake_stream)
    events = _events(client.post("/api/rag/ask", json={"question": "双链", "stream": True}))

    assert [e["type"] for e in events] == ["meta", "delta", "delta", "done"]
    assert events[0]["sources"][0]["path"] == "欢迎.md"
    assert "".join(e["content"] for e in events if e["type"] == "delta") == "答案 [[欢迎.md]]，补充一句。"
    data = events[-1]["data"]
    assert set(data) >= {
        "answer", "sources", "used_provider", "hallucinated", "question", "freshness"
    }
    assert data["answer"] == "答案 [[欢迎.md]]，补充一句。"
    assert data["used_provider"] is True
    assert data["question"] == "双链"


def test_stream_strips_hallucinated_citations_in_done(client, monkeypatch, ctx):
    monkeypatch.setattr(routes_rag, "build_context", lambda *a, **k: ctx)

    def fake_stream(question, ctx_text, vault):
        yield {"type": "delta", "content": "正确 [[欢迎.md]] 错误 [[不存在.md]]"}
        yield {"type": "final", "message": {"content": "正确 [[欢迎.md]] 错误 [[不存在.md]]", "tool_calls": []}}

    monkeypatch.setattr(routes_rag, "_provider_answer_stream", fake_stream)
    data = _events(client.post("/api/rag/ask", json={"question": "x", "stream": True}))[-1]["data"]

    assert "[[欢迎.md]]" in data["answer"]
    assert "不存在.md" not in data["answer"]
    assert "不存在.md" in data["hallucinated"]


def test_stream_provider_error_falls_back_to_excerpt(client, monkeypatch, ctx):
    """Provider 启动即失败：不向用户报错，done 里是摘录答案。"""
    monkeypatch.setattr(routes_rag, "build_context", lambda *a, **k: ctx)

    def fake_stream(question, ctx_text, vault):
        raise ProviderError("未配置")
        yield  # pragma: no cover —— 让函数保持生成器

    monkeypatch.setattr(routes_rag, "_provider_answer_stream", fake_stream)
    events = _events(client.post("/api/rag/ask", json={"question": "双链", "stream": True}))

    assert [e["type"] for e in events] == ["meta", "done"]  # 没有 error 事件
    data = events[-1]["data"]
    assert data["used_provider"] is False
    assert "检索摘录" in data["answer"]


def test_stream_empty_context_says_not_found(client, monkeypatch):
    monkeypatch.setattr(
        routes_rag, "build_context", lambda *a, **k: {"text": "", "sources": []}
    )
    events = _events(client.post("/api/rag/ask", json={"question": "不存在", "stream": True}))
    assert [e["type"] for e in events] == ["meta", "done"]
    assert "没有找到" in events[-1]["data"]["answer"]
    assert events[-1]["data"]["sources"] == []


def test_stream_final_only_content_is_emitted_as_delta(client, monkeypatch, ctx):
    """网关只给终态正文（无 delta）时补发一次，前端仍能渐进显示。"""
    monkeypatch.setattr(routes_rag, "build_context", lambda *a, **k: ctx)

    def fake_stream(question, ctx_text, vault):
        yield {"type": "final", "message": {"content": "只有终态", "tool_calls": []}}

    monkeypatch.setattr(routes_rag, "_provider_answer_stream", fake_stream)
    events = _events(client.post("/api/rag/ask", json={"question": "x", "stream": True}))
    assert [e["type"] for e in events] == ["meta", "delta", "done"]
    assert events[-1]["data"]["answer"] == "只有终态"


def test_non_stream_contract_untouched(client, monkeypatch, ctx):
    """默认（stream 缺省 false）仍是旧 JSON 信封。"""
    monkeypatch.setattr(routes_rag, "build_context", lambda *a, **k: ctx)
    monkeypatch.setattr(routes_rag, "_provider_answer", lambda q, c, v: "旧路径答案 [[欢迎.md]]")
    body = client.post("/api/rag/ask", json={"question": "双链"}).json()
    assert body["code"] == 0
    assert body["data"]["answer"] == "旧路径答案 [[欢迎.md]]"
    assert "stream" not in body["data"]
