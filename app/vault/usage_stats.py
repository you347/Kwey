"""本地使用指标（默认不上传）：只记录事件名、时间与数值，不记录笔记内容/路径/查询词。

这是「把差异化做成可证明的数据」的本地底座（批次 A）：

- 存储：``<vault>/.kwey/usage-events.jsonl``，每行一个事件
  ``{"ts", "ts_epoch", "date", "name", "meta"?}``；只追加，不存正文/路径/搜索词。
  与 ``writing-stats.json`` 同属**用户行为历史**（删掉不会从笔记重建），
  位于 ``.kwey/`` 所以不会进入整库备份，也不会被上传到任何服务器。
- 事件白名单（服务端强校验；meta 只允许白名单字段）：
  ``app_open``（页面打开知识库一次）、``note_open``（用户显式打开笔记）、
  ``search``（一次停稳的搜索结果，meta: mode/hits/total）、
  ``search_open``（从搜索结果点开笔记）、``rag_ask``（发起一次 RAG 提问）、
  ``rag_citation``（点击回答引用来源）。
- ``summary()`` 汇总：
  * 活跃：今日是否活跃（DAU）、近 7 天是否活跃（WAU）、活跃天数；
  * 次周留存：某自然周活跃且下一自然周也活跃的周占比；
  * 搜索后 30 秒内打开率（needle: 搜索事件之后 30s 内有 note_open / search_open）；
  * RAG 引用点击（点击次数 / 提问次数）；
  * 值班：近 N 周有运行的周数/周复用率、提案采纳率、人工审阅耗时中位数（来自 ``duty.db`` 的只读聚合）。
- 指标定义随返回值一起给出（``definitions``），避免口径漂移。
"""

from __future__ import annotations

import json
import logging
import math
import sqlite3
import statistics
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger("kwey.usage")

FILENAME = "usage-events.jsonl"
ALLOWED_EVENTS = frozenset({
    "app_open",
    "note_open",
    "search",
    "search_open",
    "rag_ask",
    "rag_citation",
})
EVENT_META_FIELDS = {
    "search": ("mode", "hits", "total"),
}
SEARCH_MODES = frozenset({"fts", "hybrid"})
SEARCH_OPEN_WINDOW_S = 30.0
_WRITE_LOCK = threading.Lock()

DEFINITIONS: Dict[str, str] = {
    "dau": "今日至少有一次使用事件记为 1，否则 0（单用户本地应用）",
    "wau": "近 7 个自然日（含今天）至少有一天使用事件记为 1，否则 0",
    "search_open_rate": "search 事件后 30 秒内出现 note_open/search_open 的占比",
    "citation_rate": "RAG 提问后点击引用来源的次数 / 提问次数",
    "adoption_rate": "已采纳提案（applied/partial/uncertain）/（已采纳 + rejected）",
    "review_time_median_s": "人工决策时间 − 提案创建时间的中位数（秒）",
    "weekly_reuse_rate": "近 N 周中有值班运行（任意状态）的周数 / N",
    "next_week_rate": "某自然周活跃且下一自然周也活跃的周数 / 已完成活跃周数",
}


def _clean_meta(name: str, meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    allowed = EVENT_META_FIELDS.get(name)
    if not allowed or not isinstance(meta, dict):
        return {}
    clean: Dict[str, Any] = {}
    for key in allowed:
        if key not in meta:
            continue
        value = meta[key]
        if key == "mode":
            text = str(value or "")
            if text in SEARCH_MODES:
                clean[key] = text
        else:
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and math.isfinite(value):
                number = int(value)
                if 0 <= number <= 100_000:
                    clean[key] = number
    return clean


class UsageStats:
    """本地使用事件日志与汇总（无内存态，每次以磁盘文件为准）。"""

    def __init__(self, vault_root: Path, *, clock: Callable[[], datetime] = datetime.now) -> None:
        self.root = Path(vault_root)
        self.path = self.root / ".kwey" / FILENAME
        self.clock = clock

    # ------------------------------------------------------------------ 写入
    def record(self, name: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """追加一条白名单事件；未知事件抛 ValueError（路由转 400）。"""
        name = str(name or "").strip()
        if name not in ALLOWED_EVENTS:
            raise ValueError(f"未知使用事件: {name!r}")
        now = self.clock()
        if now.tzinfo is None:
            now = now.astimezone()
        event: Dict[str, Any] = {
            "ts": now.isoformat(timespec="seconds"),
            "ts_epoch": round(now.timestamp(), 3),
            "date": now.date().isoformat(),
            "name": name,
        }
        clean = _clean_meta(name, meta)
        if clean:
            event["meta"] = clean
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with _WRITE_LOCK:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                logger.debug("写入使用事件失败（忽略）", exc_info=True)
        return event

    # ------------------------------------------------------------------ 读取
    def load(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        try:
            raw = self.path.read_text(encoding="utf-8-sig")
        except OSError:
            return events
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(item, dict) or item.get("name") not in ALLOWED_EVENTS:
                continue
            day = item.get("date")
            try:
                date.fromisoformat(str(day))
            except (TypeError, ValueError):
                continue
            epoch = item.get("ts_epoch")
            if not isinstance(epoch, (int, float)) or isinstance(epoch, bool):
                try:
                    epoch = datetime.fromisoformat(str(item.get("ts") or "")).timestamp()
                except (ValueError, TypeError):
                    continue
            events.append({
                "ts": str(item.get("ts") or ""),
                "ts_epoch": float(epoch),
                "date": str(day),
                "name": str(item["name"]),
                "meta": item.get("meta") if isinstance(item.get("meta"), dict) else {},
            })
        events.sort(key=lambda e: e["ts_epoch"])
        return events

    # ------------------------------------------------------------------ 汇总
    def summary(self, *, weeks: int = 4, now: Optional[datetime] = None) -> Dict[str, Any]:
        weeks = max(1, min(int(weeks or 4), 52))
        moment = now or self.clock()
        if moment.tzinfo is None:
            moment = moment.astimezone()
        today = moment.date()
        now_epoch = moment.timestamp()
        events = self.load()

        activity = self._activity(events, today)
        retention = self._retention(events, today)
        search = self._search(events)
        rag = self._rag(events)
        duty = self._duty(weeks=weeks, now_epoch=now_epoch)
        return {
            "generated_at": moment.isoformat(timespec="seconds"),
            "window_weeks": weeks,
            "privacy": "仅本机统计：事件名与数值，不含笔记内容、路径或查询词；默认不上传。",
            "definitions": dict(DEFINITIONS),
            "activity": activity,
            "retention": retention,
            "search": search,
            "rag": rag,
            "duty": duty,
            "events_total": len(events),
            "store": FILENAME,
        }

    @staticmethod
    def _activity(events: List[Dict[str, Any]], today: date) -> Dict[str, Any]:
        dates = set()
        for ev in events:
            try:
                dates.add(date.fromisoformat(ev["date"]))
            except ValueError:
                continue
        today_active = today in dates

        def days_back(n: int) -> int:
            start = today - timedelta(days=n - 1)
            return sum(1 for d in dates if start <= d <= today)

        return {
            "today": today.isoformat(),
            "active_today": today_active,
            "dau": 1 if today_active else 0,
            "wau": 1 if days_back(7) > 0 else 0,
            "active_days_7": days_back(7),
            "active_days_28": days_back(28),
            "total_active_days": len(dates),
        }

    @staticmethod
    def _retention(events: List[Dict[str, Any]], today: date) -> Dict[str, Any]:
        active_weeks = set()
        for ev in events:
            try:
                day = date.fromisoformat(ev["date"])
            except ValueError:
                continue
            active_weeks.add(day - timedelta(days=day.weekday()))
        current_week = today - timedelta(days=today.weekday())
        eligible = sorted(w for w in active_weeks if w < current_week)
        retained = [w for w in eligible if (w + timedelta(days=7)) in active_weeks]
        rate = round(len(retained) / len(eligible), 4) if eligible else None
        return {
            "eligible_weeks": len(eligible),
            "retained_weeks": len(retained),
            "next_week_rate": rate,
        }

    @staticmethod
    def _search(events: List[Dict[str, Any]]) -> Dict[str, Any]:
        searches = [ev for ev in events if ev["name"] == "search"]
        opens = [ev for ev in events if ev["name"] in ("search_open", "note_open")]
        opened = 0
        for s in searches:
            t0 = s["ts_epoch"]
            if any(t0 <= o["ts_epoch"] <= t0 + SEARCH_OPEN_WINDOW_S for o in opens):
                opened += 1
        hits_values = [
            int(ev["meta"]["hits"]) for ev in searches
            if isinstance(ev.get("meta"), dict) and isinstance(ev["meta"].get("hits"), (int, float))
        ]
        return {
            "searches": len(searches),
            "opens_within_30s": opened,
            "open_rate": round(opened / len(searches), 4) if searches else None,
            "avg_hits": round(statistics.mean(hits_values), 2) if hits_values else None,
        }

    @staticmethod
    def _rag(events: List[Dict[str, Any]]) -> Dict[str, Any]:
        asks = sum(1 for ev in events if ev["name"] == "rag_ask")
        clicks = sum(1 for ev in events if ev["name"] == "rag_citation")
        return {
            "asks": asks,
            "citations_clicked": clicks,
            "citation_rate": round(clicks / asks, 4) if asks else None,
        }

    def _duty(self, *, weeks: int, now_epoch: float) -> Dict[str, Any]:
        empty: Dict[str, Any] = {
            "runs_total": 0,
            "runs_window": 0,
            "proposals_total": 0,
            "accepted": 0,
            "rejected": 0,
            "adoption_rate": None,
            "review_time_median_s": None,
            "weeks_with_runs": 0,
            "weekly_reuse_rate": 0.0,
            "model_cost_yuan_window": None,
        }
        db_path = self.root / ".kwey" / "duty.db"
        if not db_path.is_file():
            return empty
        window_start = now_epoch - weeks * 7 * 86400
        try:
            uri = db_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
        except (sqlite3.Error, ValueError):
            return empty
        try:
            conn.row_factory = sqlite3.Row
            runs_total = int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
            run_rows = conn.execute(
                "SELECT queued_at, model_usage FROM runs WHERE queued_at >= ?",
                (window_start,),
            ).fetchall()
            runs_window = len(run_rows)
            week_starts = set()
            cost_sum = 0.0
            cost_seen = False
            for row in run_rows:
                q = float(row["queued_at"] or 0.0)
                d = datetime.fromtimestamp(q).astimezone().date()
                week_starts.add(d - timedelta(days=d.weekday()))
                try:
                    usage = json.loads(row["model_usage"] or "{}")
                except (TypeError, ValueError):
                    usage = {}
                if isinstance(usage, dict) and usage.get("cost") is not None:
                    try:
                        cost_sum += float(usage["cost"])
                        cost_seen = True
                    except (TypeError, ValueError):
                        pass

            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM proposals GROUP BY status"
            ).fetchall()
            status_counts = {str(r["status"]): int(r["c"]) for r in status_rows}
            accepted = sum(status_counts.get(s, 0) for s in ("applied", "partial", "uncertain"))
            rejected = int(status_counts.get("rejected", 0))
            denom = accepted + rejected
            adoption_rate = round(accepted / denom, 4) if denom else None

            decision_rows = conn.execute(
                "SELECT d.ts AS decided_at, p.created_at AS created_at"
                " FROM decisions d JOIN proposals p ON p.proposal_id = d.proposal_id"
                " WHERE d.decision IN ('approve', 'reject')"
            ).fetchall()
            durations = [
                max(0.0, float(r["decided_at"]) - float(r["created_at"]))
                for r in decision_rows
                if r["decided_at"] is not None and r["created_at"] is not None
            ]
            median_s = round(statistics.median(durations), 2) if durations else None
            return {
                "runs_total": runs_total,
                "runs_window": runs_window,
                "proposals_total": sum(status_counts.values()),
                "accepted": accepted,
                "rejected": rejected,
                "adoption_rate": adoption_rate,
                "review_time_median_s": median_s,
                "weeks_with_runs": len(week_starts),
                "weekly_reuse_rate": round(len(week_starts) / weeks, 4),
                "model_cost_yuan_window": round(cost_sum, 6) if cost_seen else None,
            }
        except sqlite3.Error:
            logger.debug("读取值班指标失败（按无值班数据降级）", exc_info=True)
            return empty
        finally:
            try:
                conn.close()
            except sqlite3.Error:
                pass
