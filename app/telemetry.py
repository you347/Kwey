"""结构化可观测性：JSON Lines 事件日志（零第三方依赖）。

目标不是再造一套监控，而是把「卡顿时到底慢在哪」变成可查的事实：
- 每个 ``/api/*`` 请求按模块记录耗时、状态、成功与否（server.py 中间件）；
- Provider（LLM）调用记录耗时 / 超时 / 失败类型；
- SQLite 连接与锁等待留痕；
- 前端全局错误（window.onerror / unhandledrejection）上报后落同一份日志。

落盘位置默认 ``%LOCALAPPDATA%\\Kwey\\logs\\telemetry.jsonl``，与 kwey.log 同目录；
测试可用 ``KWEY_TELEMETRY_DIR`` 覆盖。日志写入失败一律静默——观测性绝不能
反过来影响主流程。每行一个 JSON 对象，字段固定 ts / module / event + 事件字段。
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator

from app.runtime import log_dir

_ENV_DIR = "KWEY_TELEMETRY_DIR"
_LOCK = threading.Lock()
_MAX_TEXT = 500


def telemetry_dir() -> Path:
    override = os.environ.get(_ENV_DIR)
    return Path(override) if override else log_dir()


def telemetry_file() -> Path:
    return telemetry_dir() / "telemetry.jsonl"


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        return value[:_MAX_TEXT] + "…"
    if isinstance(value, (dict, list, tuple)):
        return str(value)[:_MAX_TEXT]
    return value


def log_event(module: str, event: str, **fields: Any) -> Dict[str, Any]:
    """追加一条结构化事件；返回该记录（便于测试直接断言）。"""
    record: Dict[str, Any] = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "module": str(module),
        "event": str(event),
    }
    record.update({key: _clip(value) for key, value in fields.items()})
    line = json.dumps(record, ensure_ascii=False, default=str)
    try:
        with _LOCK:
            path = telemetry_file()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass
    return record


@contextmanager
def timed(module: str, event: str, **fields: Any) -> Iterator[None]:
    """包住一段调用，自动记录 duration_ms 与 ok/error；异常原样抛出。"""
    started = time.perf_counter()
    try:
        yield
    except Exception as exc:
        extra = dict(fields)
        extra.update({
            "ok": False,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "error": type(exc).__name__,
            "error_msg": str(exc),
        })
        log_event(module, event, **extra)
        raise
    else:
        extra = dict(fields)
        extra.update({"ok": True, "duration_ms": round((time.perf_counter() - started) * 1000, 2)})
        log_event(module, event, **extra)


def record_lock_wait(module: str, waited_ms: float, ok: bool, detail: str = "") -> None:
    """SQLite 锁等待留痕（由 index/database.py 的连接/重试路径调用）。"""
    log_event("db", "lock_wait", caller=module, waited_ms=round(waited_ms, 2),
              ok=bool(ok), detail=detail)
