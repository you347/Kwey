"""跨进程写入不丢条目：journal 追加 + provenance 读改写 + 锁超时/残行容错。

这些测试必须真正开两个进程（spawn），单进程的线程锁测不出原来的丢失窗口。
"""

from __future__ import annotations

import json
import multiprocessing
import threading
import time
from pathlib import Path

import pytest

from app.agent import journal
from app.vault.filelock import LockTimeout, vault_lock
from app.vault.provenance import ActorContext, ProvenanceStore

WORKERS = 2
APPENDS_PER_WORKER = 50
UPDATES_PER_WORKER = 30


# ---------------------------------------------------------------- 子进程入口
def _journal_worker(root: str, worker: int, count: int) -> None:
    """子进程：向同一 journal 追加 count 条，路径唯一以便核对归属。"""
    from app.agent import journal as child_journal

    vault = Path(root)
    for i in range(count):
        child_journal.append(
            vault,
            {
                "name": f"w{worker}",
                "role": "write",
                "action": "append",
                "path": f"w{worker}/n{i}.md",
            },
        )


def _provenance_worker(root: str, worker: int, count: int) -> None:
    """子进程：写 count 个互不相同的基线键。"""
    from app.vault.provenance import ActorContext as ChildActor
    from app.vault.provenance import ProvenanceStore as ChildStore

    store = ChildStore(Path(root))
    actor = ChildActor(kind="agent", name=f"w{worker}")
    for i in range(count):
        rel = f"notes/w{worker}-{i}.md"
        store.record_write(rel, f"# {rel}\n\nworker {worker} item {i}\n", actor)


def _hold_lock_worker(target: str, ready, release) -> None:
    """子进程：持锁直到父进程放行，用于验证跨进程超时。"""
    with vault_lock(Path(target), timeout=5.0):
        ready.set()
        release.wait(10)


def _spawn_context():
    """spawn 不可用时跳过（例如受限平台/嵌入解释器）。"""
    try:
        return multiprocessing.get_context("spawn")
    except (ValueError, ImportError):  # pragma: no cover - 平台相关
        pytest.skip("当前平台不支持 multiprocessing spawn")


def _run_pair(ctx, target, root: Path, count: int) -> list:
    procs = [
        ctx.Process(target=target, args=(str(root), w, count))
        for w in range(WORKERS)
    ]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(30)
    alive = [proc for proc in procs if proc.is_alive()]
    for proc in alive:
        proc.terminate()
        proc.join(5)
    assert not alive, "子进程 30s 未结束，疑似锁死"
    assert [proc.exitcode for proc in procs] == [0] * WORKERS
    return procs


# ---------------------------------------------------------------- journal
def test_journal_two_processes_append_100_lines(tmp_path):
    ctx = _spawn_context()
    started = time.monotonic()
    _run_pair(ctx, _journal_worker, tmp_path, APPENDS_PER_WORKER)
    elapsed = time.monotonic() - started

    path = tmp_path / ".kwey" / journal.FILENAME
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == WORKERS * APPENDS_PER_WORKER
    records = [json.loads(line) for line in lines]  # 每行都必须完整合法
    expected = {
        f"w{worker}/n{i}.md"
        for worker in range(WORKERS)
        for i in range(APPENDS_PER_WORKER)
    }
    assert {record["path"] for record in records} == expected
    assert elapsed < 10, f"多进程追加耗时 {elapsed:.1f}s，超出预期"


def test_journal_lock_file_stays_under_kwey(tmp_path):
    journal.append(tmp_path, {"name": "a", "action": "append", "path": "a.md"})
    lock_file = tmp_path / ".kwey" / (journal.FILENAME + ".lock")
    assert lock_file.is_file()
    # 锁文件不是 journal 内容：读取结果里只有一条记录
    assert len(journal.recent(tmp_path, 10)) == 1


def test_journal_trim_keeps_last_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "MAX_ENTRIES", 5)
    for i in range(8):
        journal.append(tmp_path, {"name": "a", "action": "append", "path": f"n{i}.md"})
    path = tmp_path / ".kwey" / journal.FILENAME
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 5
    assert [json.loads(line)["path"] for line in lines] == [
        f"n{i}.md" for i in range(3, 8)
    ]


# ---------------------------------------------------------------- provenance
def test_provenance_two_processes_keep_all_keys(tmp_path):
    ctx = _spawn_context()
    started = time.monotonic()
    _run_pair(ctx, _provenance_worker, tmp_path, UPDATES_PER_WORKER)
    elapsed = time.monotonic() - started

    store = ProvenanceStore(tmp_path)
    missing = [
        f"notes/w{worker}-{i}.md"
        for worker in range(WORKERS)
        for i in range(UPDATES_PER_WORKER)
        if store.get_baseline(f"notes/w{worker}-{i}.md") is None
    ]
    assert missing == [], f"丢失 {len(missing)} 个基线: {missing[:5]}"
    assert store.baseline_count == WORKERS * UPDATES_PER_WORKER

    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert len(data["baselines"]) == WORKERS * UPDATES_PER_WORKER
    assert elapsed < 10, f"多进程写入耗时 {elapsed:.1f}s，超出预期"


# ---------------------------------------------------------------- 锁语义
def test_vault_lock_is_reentrant_in_same_thread(tmp_path):
    target = tmp_path / ".kwey" / "x.json"
    with vault_lock(target, timeout=1.0):
        with vault_lock(target, timeout=1.0):
            assert (tmp_path / ".kwey" / "x.json.lock").is_file()


def test_vault_lock_times_out_while_another_thread_holds_it(tmp_path):
    target = tmp_path / ".kwey" / "x.json"
    errors = []
    started = threading.Event()

    def contender() -> None:
        started.set()
        try:
            with vault_lock(target, timeout=0.2):
                errors.append("不应该拿到锁")
        except LockTimeout as exc:
            errors.append(exc)

    with vault_lock(target, timeout=1.0):
        thread = threading.Thread(target=contender)
        thread.start()
        started.wait(1)
        thread.join(5)

    assert len(errors) == 1
    assert isinstance(errors[0], LockTimeout)
    assert errors[0].timeout == 0.2
    # 超时不会污染锁状态：锁释放后可立即再次获取
    with vault_lock(target, timeout=0.5):
        pass


def test_vault_lock_cross_process_times_out(tmp_path):
    """另一个进程持锁时，本进程超时而非永久阻塞。"""
    ctx = _spawn_context()
    target = tmp_path / ".kwey" / "x.json"
    target.parent.mkdir(parents=True)
    release = ctx.Event()
    ready = ctx.Event()

    proc = ctx.Process(
        target=_hold_lock_worker, args=(str(target), ready, release)
    )
    proc.start()
    try:
        assert ready.wait(10)
        started = time.monotonic()
        with pytest.raises(LockTimeout):
            with vault_lock(target, timeout=0.2):
                pass
        assert time.monotonic() - started >= 0.15
    finally:
        release.set()
        proc.join(10)
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
    assert proc.exitcode == 0


# ---------------------------------------------------------------- 残行容错
def test_journal_readers_skip_truncated_tail(tmp_path):
    for i in range(3):
        journal.append(
            tmp_path,
            {"name": "a", "role": "write", "action": "append", "path": f"n{i}.md"},
        )
    path = tmp_path / ".kwey" / journal.FILENAME
    # 模拟崩溃：半行 JSON + 半个多字节字符，且没有换行结尾
    with open(path, "ab") as fh:
        fh.write(b'{"ts": 1, "name": "\xe4\xb8')

    recent = journal.recent(tmp_path, limit=10)
    assert [item["path"] for item in recent] == ["n2.md", "n1.md", "n0.md"]
    rows = journal.query(tmp_path, limit=10)
    assert [item["path"] for item in rows] == ["n2.md", "n1.md", "n0.md"]


def test_journal_append_isolates_existing_dangling_tail(tmp_path):
    path = tmp_path / ".kwey" / journal.FILENAME
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"ts": 1, "path": "old.md"' + b"\xe4\xb8")  # 无换行残行

    journal.append(tmp_path, {"name": "a", "action": "append", "path": "new.md"})
    rows = journal.query(tmp_path, limit=10)
    # 残行被换行隔离并跳过，新记录仍然完整
    assert [item["path"] for item in rows] == ["new.md"]
