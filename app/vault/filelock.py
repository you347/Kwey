"""跨进程文件锁：``.kwey/`` 内共享文件的写-写互斥。

Kwey 的桌面 UI 与 MCP stdio 是独立进程，却共享同一份
``.kwey/provenance.json`` / ``.kwey/agent-journal.jsonl``。此前的
``threading.Lock`` 只能串行化本进程线程，两个进程同时「读 → 改 → 写」时
仍会互相覆盖（最后写入者获胜）。

实现约定：

- 锁对象是目标文件的旁路文件 ``<目标文件>.lock``，与目标文件同目录；
  journal / provenance 的目标都在 ``.kwey/`` 下，因此锁文件天然落在
  ``.kwey/``，而 ``app/paths.py`` 已把整个目录排除在索引与文件树之外，
  不会被当成用户内容。
- Windows 用 ``msvcrt.locking`` 对锁文件第 0 字节加独占区间锁；
  POSIX 用 ``fcntl.flock(LOCK_EX)``。均为非阻塞尝试 + 短睡重试，
  以便支持自定义超时。
- 进程内用「路径 → RLock + 嵌套深度」登记表：同一线程重复进入只增加
  深度，不会二次申请 OS 锁；不同线程仍会被串行化（第二个线程在 RLock
  上等待，拿到后再去抢 OS 锁），因此不会自锁死。
- 超时抛 ``LockTimeout``，由调用方决定降级策略；本模块不吞异常。
"""

from __future__ import annotations

import errno
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, Optional

#: 默认等锁时间（秒）。写路径不应被一次慢锁拖住太久。
DEFAULT_TIMEOUT = 5.0

#: OS 锁重试间隔（秒）。足够小以贴近超时，足够大以不空转。
_RETRY_INTERVAL = 0.01


class LockTimeout(RuntimeError):
    """在给定时间内没拿到跨进程锁。"""

    def __init__(self, path: Path, timeout: Optional[float]) -> None:
        self.path = Path(path)
        self.timeout = timeout
        super().__init__(f"获取文件锁超时: {self.path} (timeout={timeout})")


class _LockState:
    """单个锁文件的进程内状态。"""

    __slots__ = ("rlock", "depth", "fd", "pid")

    def __init__(self) -> None:
        # RLock：同线程可重入；跨线程互斥。
        self.rlock = threading.RLock()
        self.depth = 0
        self.fd: Optional[int] = None
        self.pid = os.getpid()


_REGISTRY: Dict[str, _LockState] = {}
_REGISTRY_GUARD = threading.Lock()


def _reset_after_fork() -> None:
    """fork 后的子进程丢弃从父进程继承的锁状态。

    ``flock`` 锁随打开文件描述（fd）继承；若子进程继续持有继承来的 fd，
    父进程释放后锁仍被子进程占着，会形成跨进程死锁。子进程只关闭 fd，
    不主动解锁（解锁属于父进程的文件描述）。
    """
    global _REGISTRY_GUARD
    for state in list(_REGISTRY.values()):
        if state.fd is not None:
            try:
                os.close(state.fd)
            except OSError:
                pass
    _REGISTRY.clear()
    _REGISTRY_GUARD = threading.Lock()


if hasattr(os, "register_at_fork"):  # pragma: no branch - Windows 也提供该 API
    os.register_at_fork(after_in_child=_reset_after_fork)


def _lock_path(path: Path) -> Path:
    """目标文件 → 旁路锁文件。已经是 ``.lock`` 时原样返回。"""
    target = Path(path)
    if target.name.endswith(".lock"):
        return target
    return target.with_name(target.name + ".lock")


def _state_for(lock_path: Path) -> _LockState:
    """取（或创建）进程内锁状态；fork 后 pid 变化视为新状态。"""
    key = os.path.normcase(os.path.abspath(str(lock_path)))
    with _REGISTRY_GUARD:
        state = _REGISTRY.get(key)
        if state is None or state.pid != os.getpid():
            state = _LockState()
            _REGISTRY[key] = state
        return state


def _remaining(deadline: Optional[float]) -> Optional[float]:
    if deadline is None:
        return None
    return max(0.0, deadline - time.monotonic())


def _open_lock_file(lock_path: Path) -> int:
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    return os.open(str(lock_path), flags, 0o600)


def _acquire_fd(
    lock_path: Path, deadline: Optional[float], timeout: Optional[float]
) -> int:
    """打开锁文件并抢 OS 锁，按 deadline 重试；超时抛 ``LockTimeout``。

    Windows 上另一进程持有字节区间锁时，``os.open`` 本身也可能返回
    ``EACCES``（不只是 ``msvcrt.locking``），因此「打开 + 加锁」必须在同一个
    重试循环里，每次重新打开。
    """
    while True:
        fd: Optional[int] = None
        error: Optional[OSError] = None
        try:
            fd = _open_lock_file(lock_path)
        except OSError as exc:
            if os.name != "nt" or not _is_contention(exc):
                raise
            error = exc
        if fd is not None:
            try:
                _try_lock(fd)
                return fd
            except OSError as exc:
                os.close(fd)
                if not _is_contention(exc):
                    raise
                error = exc
        wait = _remaining(deadline)
        if wait is not None and wait <= 0:
            raise LockTimeout(lock_path, timeout) from error
        time.sleep(_RETRY_INTERVAL if wait is None else min(_RETRY_INTERVAL, wait))


def _try_lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        # 空文件也要能锁：先补 1 字节，再锁第 0 字节区间。
        if os.fstat(fd).st_size == 0:
            try:
                os.write(fd, b"\0")
            except OSError:
                pass
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_os_lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            # 进程退出 / 文件被替换时锁已自动释放，不必把清理错误抛给写路径。
            pass
    else:
        import fcntl

        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def _is_contention(exc: OSError) -> bool:
    """区分「锁被占用」与真实 IO 错误。"""
    if os.name == "nt":
        # msvcrt.locking 争用通常是 EACCES / EDEADLK(36) / EDEADLOCK。
        return exc.errno in {
            None,
            errno.EACCES,
            errno.EDEADLK,
            getattr(errno, "EDEADLOCK", errno.EDEADLK),
            errno.EAGAIN,
        }
    return exc.errno in (errno.EACCES, errno.EAGAIN)


@contextmanager
def vault_lock(path: Path, timeout: Optional[float] = DEFAULT_TIMEOUT) -> Iterator[None]:
    """对 ``<path>.lock`` 加跨进程独占锁，块内安全地读-改-写 ``path``。

    ``timeout=None`` 表示无限等待；其余情况超时抛 ``LockTimeout``。
    同线程嵌套安全（只加一次 OS 锁），同进程不同线程会排队。
    """
    lock_path = _lock_path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    state = _state_for(lock_path)

    deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    wait = _remaining(deadline)
    acquired = state.rlock.acquire() if wait is None else state.rlock.acquire(timeout=wait)
    if not acquired:
        raise LockTimeout(lock_path, timeout)

    try:
        if state.depth == 0:
            state.fd = _acquire_fd(lock_path, deadline, timeout)
        state.depth += 1
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0:
                fd, state.fd = state.fd, None
                if fd is not None:
                    try:
                        _release_os_lock(fd)
                    finally:
                        os.close(fd)
    finally:
        state.rlock.release()


__all__ = ["vault_lock", "LockTimeout", "DEFAULT_TIMEOUT"]
