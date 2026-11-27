"""Agent 写入日志：.kwey/agent-journal.jsonl。
脉冲首页与未来「评审台」的数据源；写失败只 log，绝不阻断 Agent 写路径。

并发边界：桌面 UI 与 MCP stdio 是两个进程，共享同一个 journal。写入改为
「跨进程锁内原子追加」（``open("a")`` + fsync），不再整文件重写；只有超过
``MAX_ENTRIES`` 时才在锁内重写一次做裁剪。读者容忍残留的半行。"""
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

from app.vault.filelock import LockTimeout, vault_lock

logger = logging.getLogger(__name__)

MAX_ENTRIES = 500
FILENAME = "agent-journal.jsonl"

#: 等锁上限（秒）；拿不到锁时降级为无锁追加，保证写路径不被阻断。
LOCK_TIMEOUT = 5.0

#: 保守的最小单条记录字节数：文件小于 ``MAX_ENTRIES * 16`` 时不可能超上限，
#: 用一个 stat 跳过每写一次都全量读取的开销。
_MIN_ENTRY_BYTES = 16


def _path(vault_root: Path) -> Path:
    return vault_root / ".kwey" / FILENAME


def _append_line(path: Path, line: str) -> None:
    """在已持有锁的前提下原子追加一行。"""
    with open(path, "a+b") as fh:
        # 上次崩溃可能留下没有换行的残行：先补换行把它隔离，读者会跳过。
        fh.seek(0, os.SEEK_END)
        if fh.tell() > 0:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
        fh.write((line + "\n").encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())


def _trim_if_needed(path: Path) -> None:
    """超过 MAX_ENTRIES 时在锁内重写一次，只保留最后 N 条合法记录。"""
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size < MAX_ENTRIES * _MIN_ENTRY_BYTES:
        return
    try:
        raw = path.read_bytes()
    except OSError:
        return
    if raw.count(b"\n") <= MAX_ENTRIES:
        return
    kept: List[bytes] = []
    for chunk in raw.splitlines():
        if not chunk.strip():
            continue
        try:
            json.loads(chunk.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue  # 残行 / 坏行不进入裁剪结果
        kept.append(chunk)
    body = b"\n".join(kept[-MAX_ENTRIES:]) + b"\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".agent-journal-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _write(path: Path, line: str) -> None:
    _append_line(path, line)
    try:
        _trim_if_needed(path)
    except Exception:
        # 裁剪失败不影响已经落盘的新记录。
        logger.warning("agent journal 裁剪失败", exc_info=True)


def _read_text(path: Path) -> str:
    """读取时容忍崩溃留下的半行（含半个多字节字符）。"""
    return path.read_bytes().decode("utf-8", errors="replace")


def append(vault_root: Path, record: Dict[str, Any]) -> None:
    entry = {"ts": time.time(), **record}
    line = json.dumps(entry, ensure_ascii=False)
    try:
        p = _path(vault_root)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            with vault_lock(p, timeout=LOCK_TIMEOUT):
                _write(p, line)
        except LockTimeout:
            # 跨进程锁超时：记日志后无锁追加，宁可冒极小的交错风险也不丢写入。
            logger.warning("agent journal 等锁超时，降级为无锁追加", exc_info=True)
            _write(p, line)
    except Exception:
        logger.warning("agent journal 写入失败", exc_info=True)


def recent(vault_root: Path, limit: int = 5) -> List[Dict[str, Any]]:
    try:
        p = _path(vault_root)
        if not p.exists():
            return []
        lines = _read_text(p).splitlines()[-limit:]
        out = []
        for line in reversed(lines):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
    except Exception:
        logger.warning("agent journal 读取失败", exc_info=True)
        return []


def query(
    vault_root: Path,
    limit: int = 50,
    actor: str = "",
    role: str = "",
    action: str = "",
    path: str = "",
    since: float = 0.0,
) -> List[Dict[str, Any]]:
    """按 actor(名字)/role/action/path(子串)/since(时间戳) 过滤，倒序返回。

    外部 agent 的归因查询入口：token 的 name 在写入时已落到 name 字段，
    ``actor="verbot"`` 即可拿到它改过的全部条目。文件上限 MAX_ENTRIES 行，
    全量读入内存过滤即可，不需要额外索引。
    """
    try:
        p = _path(vault_root)
        if not p.exists():
            return []
        raw = _read_text(p).splitlines()
    except Exception:
        logger.warning("agent journal 读取失败", exc_info=True)
        return []

    out: List[Dict[str, Any]] = []
    for line in reversed(raw):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if actor and item.get("name") != actor:
            continue
        if role and item.get("role") != role:
            continue
        if action and item.get("action") != action:
            continue
        if path and path not in str(item.get("path") or ""):
            continue
        if since:
            try:
                if float(item.get("ts") or 0) < since:
                    continue
            except (TypeError, ValueError):
                continue
        out.append(item)
        if len(out) >= limit:
            break
    return out