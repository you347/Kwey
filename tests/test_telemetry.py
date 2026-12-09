"""Phase 2-C：结构化日志与前端错误上报的回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.telemetry import log_event, telemetry_file, timed


@pytest.fixture(autouse=True)
def telemetry_dir(monkeypatch, tmp_path):
    """把日志重定向到临时目录，避免测试污染用户 %LOCALAPPDATA%。"""
    target = tmp_path / "telemetry"
    monkeypatch.setenv("KWEY_TELEMETRY_DIR", str(target))
    return target


def events() -> list[dict]:
    path: Path = telemetry_file()
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_log_event_writes_jsonl():
    record = log_event("test", "ping", answer=42, note="中文")
    assert record["module"] == "test" and record["event"] == "ping"
    assert record["answer"] == 42 and record["note"] == "中文"
    assert record["ts"]
    assert events()[-1] == record


def test_timed_records_success_and_failure():
    with timed("test", "work", tag="ok"):
        pass
    with pytest.raises(ValueError):
        with timed("test", "work", tag="bad"):
            raise ValueError("boom")

    ok, bad = events()[-2], events()[-1]
    assert ok["ok"] is True and ok["tag"] == "ok" and ok["duration_ms"] >= 0
    assert bad["ok"] is False and bad["error"] == "ValueError" and bad["error_msg"] == "boom"


def test_http_request_is_logged(client, tmp_path):
    before = len(events())
    res = client.get("/api/settings")
    assert res.status_code == 200
    req = [e for e in events()[before:] if e.get("event") == "request" and e.get("module") == "http"]
    assert req, "中间件应记录 /api/* 请求"
    last = req[-1]
    assert last["path"] == "/api/settings"
    assert last["status"] == 200 and last["ok"] is True
    assert last["duration_ms"] >= 0


def test_client_error_endpoint(client):
    boot = client.post("/api/agent/bootstrap")
    assert boot.status_code == 200, boot.text
    token = boot.json()["data"]["token"]
    before = len(events())
    res = client.post(
        "/api/telemetry/client-error",
        json={"kind": "error", "message": "测试异常", "source": "app.js", "lineno": 7},
        headers={"X-Kwey-Token": token},
    )
    assert res.status_code == 200 and res.json()["code"] == 0
    found = [e for e in events()[before:] if e.get("module") == "client" and e.get("event") == "error"]
    assert found and found[-1]["message"] == "测试异常" and found[-1]["line"] == 7


def test_db_connect_records_busy_timeout(tmp_path):
    from app.index.database import IndexDatabase

    before = len(events())
    db = IndexDatabase(tmp_path / "vault")
    try:
        found = [e for e in events()[before:] if e.get("event") == "connect" and e.get("module") == "db"]
        assert found and found[-1]["busy_timeout_ms"] == 5000 and found[-1]["ok"] is True
    finally:
        db.close()
