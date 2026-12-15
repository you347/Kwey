"""每日写作量：``.kwey/writing-stats.json``，按本地日期累计每次保存带来的字数增量。

- 统一写路径（``create_note`` / ``write_note``）在写盘成功后调用 ``add``，只累加正增量；
  删字与原样保存都不计入。
- 这是无法从笔记重建的状态（删掉的字数不会回到历史里），不属于索引缓存。
- 写入前从磁盘重读，并持有 ``.kwey/writing-stats.json.lock`` 做跨进程互斥，
  「桌面界面 + CLI / MCP stdio」同时保存不会互相覆盖；落盘用临时文件 + ``os.replace``。
- 存储失败时抛出异常；统一写路径捕获并只记日志，笔记保存不受影响。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List

from app.vault.filelock import vault_lock

#: ``GET /api/pulse`` 的 ``daily`` 固定返回的天数（含今天）。
DAILY_DAYS = 84


class WritingStats:
    """按本地日期累计写作字数；没有内存态，每次都以磁盘文件为准。"""

    FILENAME = "writing-stats.json"
    LOCK_TIMEOUT = 2.0

    def __init__(self, root: Path, *, clock: Callable[[], datetime] = datetime.now) -> None:
        self.path = Path(root) / ".kwey" / self.FILENAME
        self.clock = clock

    def add(self, delta: int) -> None:
        """把一次保存的正增量记到当天（本地日期）；非正数直接忽略。

        存储失败时原样抛出，由统一写路径捕获并记日志（笔记保存不受影响）。
        """
        if delta <= 0:
            return
        day = self.clock().date().isoformat()
        with vault_lock(self.path, timeout=self.LOCK_TIMEOUT):
            days = self._load()
            days[day] = days.get(day, 0) + int(delta)
            self._save(days)

    def series(self, days: int = DAILY_DAYS) -> List[Dict[str, Any]]:
        """最近 ``days`` 天（含今天）的逐日字数，按日期升序；没有记录的日子为 0。"""
        counts = self._load()
        today = self.clock().date()
        dates = [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]
        return [{"date": d.isoformat(), "words": counts.get(d.isoformat(), 0)} for d in dates]

    def _load(self) -> Dict[str, int]:
        """读取全部记录；文件缺失或损坏按没有记录处理。"""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            items = raw.get("days") if isinstance(raw, dict) else None
            if not isinstance(items, dict):
                return {}
            return {
                str(day): value
                for day, value in items.items()
                if isinstance(value, int) and not isinstance(value, bool) and value > 0
            }
        except (OSError, ValueError):
            return {}

    def _save(self, days: Dict[str, int]) -> None:
        """原子写：同目录临时文件（唯一名，避免多进程撞名）+ os.replace。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".writing-stats-", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "days": days}, handle, ensure_ascii=False, sort_keys=True)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
