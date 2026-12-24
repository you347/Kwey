"""Provider 流式输出（SSE）：帧解析 / 自动降级 / 与非流式字节一致。

全部用本地 stub SSE 服务（127.0.0.1 随机端口），不访问任何付费模型。
"""

from __future__ import annotations

import io
import json
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.agent.provider import AgentProvider, ProviderError, _iter_sse_data

_COMPLETION = {
    "choices": [
        {"message": {"role": "assistant", "content": "整段答案"}}
    ]
}


def _sse(obj) -> bytes:
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def _delta(text: str) -> bytes:
    return _sse({"choices": [{"delta": {"content": text}}]})


def _make_provider(root: Path, endpoint: str, protocol: str = "openai") -> AgentProvider:
    cfg_dir = root / ".kwey"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "provider.json").write_text(
        json.dumps(
            {
                "endpoint": endpoint,
                "api_key": "SECRET-KEY",
                "model": "test-model",
                "protocol": protocol,
                "timeout": 10,
            }
        ),
        encoding="utf-8",
    )
    return AgentProvider(root)


@contextmanager
def _stub(mode: str = "stream", frames=None, reject_status: int = 400):
    """本地 SSE / JSON stub。

    mode:
      stream        —— 逐帧输出 SSE（默认帧：你好，世界 + [DONE]）
      reject_stream —— 请求带 stream=true 时回 reject_status（默认 400）；否则回普通 JSON 补全
      json          —— 无视 stream，回普通 JSON 补全
    """
    state = {"mode": mode, "bodies": [], "reject_status": reject_status}
    if frames is None:
        frames = [_delta("你"), _delta("好"), _delta("，"), _delta("世界"), b"data: [DONE]\n\n"]
    state["frames"] = list(frames)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # noqa: A003 —— 静音测试日志
            pass

        def _json(self, obj, status=200):
            payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            self.close_connection = True

        def do_POST(self):  # noqa: N802 —— BaseHTTPRequestHandler 约定
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw or b"{}")
            state["bodies"].append(body)

            if state["mode"] == "reject_stream" and body.get("stream"):
                self._json(
                    {"error": {"message": "stream not supported"}},
                    status=state["reject_status"],
                )
                return
            if state["mode"] in ("json", "reject_stream"):
                self._json(_COMPLETION)
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for frame in state["frames"]:
                self.wfile.write(frame)
                self.wfile.flush()
                time.sleep(0.01)
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state, f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---------------------------------------------------------------- SSE 帧解析
def test_iter_sse_data_joins_multiline_and_ignores_other_fields():
    raw = (
        b'event: message\n'
        b'id: 1\n'
        b'data: {"choices":\n'
        b'data: [{"delta":{"content":"\xe7\x94\xb2"}}]}\n'
        b'\n'
        b': keep-alive\n'
        b'data: [DONE]\n\n'
    )
    assert list(_iter_sse_data(io.BytesIO(raw))) == [
        '{"choices":\n[{"delta":{"content":"甲"}}]}',
        "[DONE]",
    ]


def test_iter_sse_data_flushes_last_frame_without_trailing_blank_line():
    raw = b'data: {"choices":[]}'
    assert list(_iter_sse_data(io.BytesIO(raw))) == ['{"choices":[]}']


# ---------------------------------------------------------------- 本地 stub SSE
def test_stream_chat_yields_deltas_then_final(tmp_path):
    with _stub() as (state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "hi"}]))

    deltas = [e["content"] for e in events if e["type"] == "delta"]
    assert deltas == ["你", "好", "，", "世界"]
    assert events[-1]["type"] == "final"
    assert events[-1]["message"] == {"content": "你好，世界", "tool_calls": []}
    assert state["bodies"][0]["stream"] is True  # 请求确实启用了流式


def test_stream_chat_handles_multiline_data_frame(tmp_path):
    frames = [
        b'data: {"choices":\ndata: [{"delta":{"content":"\xe7\x94\xb2"}}]}\n\n',
        b"data: [DONE]\n\n",
    ]
    with _stub(frames=frames) as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "x"}]))
    assert [e["content"] for e in events if e["type"] == "delta"] == ["甲"]


def test_stream_chat_skips_malformed_frame(tmp_path):
    frames = [
        b"data: {broken-json\n\n",
        _delta("好"),
        b"data: [DONE]\n\n",
    ]
    with _stub(frames=frames) as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "x"}]))
    assert [e["content"] for e in events if e["type"] == "delta"] == ["好"]
    assert events[-1]["message"]["content"] == "好"


def test_stream_chat_stops_at_done(tmp_path):
    frames = [_delta("甲"), b"data: [DONE]\n\n", _delta("不应出现")]
    with _stub(frames=frames) as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "x"}]))
    assert [e["content"] for e in events if e["type"] == "delta"] == ["甲"]
    assert events[-1]["message"]["content"] == "甲"


def test_stream_chat_assembles_tool_call_fragments(tmp_path):
    frames = [
        _sse({"choices": [{"delta": {"tool_calls": [{
            "index": 0, "id": "c1",
            "function": {"name": "kwey_search", "arguments": '{"q":'},
        }]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [{
            "index": 0, "function": {"arguments": '"x"}'},
        }]}}]}),
        b"data: [DONE]\n\n",
    ]
    with _stub(frames=frames) as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "x"}]))
    final = events[-1]["message"]
    assert final["content"] is None
    assert final["tool_calls"] == [
        {"id": "c1", "name": "kwey_search", "arguments": {"q": "x"}}
    ]


def test_stream_chat_tool_call_without_index_merges_fragments(tmp_path):
    """个别兼容网关流式 tool_calls 不带 index：参数分片应续写同一调用，而不是拆成残废调用。"""
    frames = [
        _sse({"choices": [{"delta": {"tool_calls": [{
            "id": "c9",
            "function": {"name": "kwey_read", "arguments": '{"path":'},
        }]}}]}),
        _sse({"choices": [{"delta": {"tool_calls": [{
            "function": {"arguments": '"欢迎.md"}'},
        }]}}]}),
        b"data: [DONE]\n\n",
    ]
    with _stub(frames=frames) as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "x"}]))
    final = events[-1]["message"]
    assert final["tool_calls"] == [
        {"id": "c9", "name": "kwey_read", "arguments": {"path": "欢迎.md"}}
    ]


# ---------------------------------------------------------------- 自动降级
def test_stream_rejected_400_falls_back_silently(tmp_path):
    with _stub(mode="reject_stream") as (state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "hi"}]))

    assert not [e for e in events if e["type"] == "error"]
    assert [e["content"] for e in events if e["type"] == "delta"] == ["整段答案"]
    assert events[-1]["message"] == {"content": "整段答案", "tool_calls": []}
    # 第一次带 stream，第二次（重试）不带；返回内容与今天完全一致
    assert len(state["bodies"]) == 2
    assert state["bodies"][0].get("stream") is True
    assert "stream" not in state["bodies"][1]


def test_stream_rejected_422_falls_back(tmp_path):
    with _stub(mode="reject_stream", reject_status=422) as (state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "hi"}]))
    assert events[-1]["message"]["content"] == "整段答案"
    assert len(state["bodies"]) == 2


def test_gateway_ignores_stream_and_returns_json(tmp_path):
    with _stub(mode="json") as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        events = list(provider.stream_chat([{"role": "user", "content": "hi"}]))
    assert [e["type"] for e in events] == ["final"]
    assert events[0]["message"]["content"] == "整段答案"


# ---------------------------------------------------------------- 非流式不变
def test_non_streaming_chat_is_unchanged(tmp_path):
    with _stub(mode="json") as (state, endpoint):
        provider = _make_provider(tmp_path, endpoint)
        result = provider.chat([{"role": "user", "content": "hi"}])

    assert result == {"content": "整段答案", "tool_calls": []}
    assert "stream" not in state["bodies"][0]
    # 与旧解析路径逐字节一致：同一 raw 交给 _parse_chat 得到同一结果
    raw = json.dumps(_COMPLETION, ensure_ascii=False)
    assert result == AgentProvider._parse_chat(raw)


# ---------------------------------------------------------------- http 协议保持阻塞
def test_http_protocol_has_no_streaming(tmp_path):
    with _stub() as (_state, endpoint):
        provider = _make_provider(tmp_path, endpoint, protocol="http")
        with pytest.raises(ProviderError) as ei:
            list(provider.stream_chat([{"role": "user", "content": "x"}]))
    assert "openai" in str(ei.value)
