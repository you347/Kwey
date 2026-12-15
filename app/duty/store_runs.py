"""DutyStore 的运行记录 / 队列部分（mixin，从 store.py 抽出）。

依赖宿主 DutyStore 提供的 _lock / _c / _now 与同名错误类型；
对外仍是 DutyStore 的方法，调用方无感知。
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence

from app.duty.recipes import DEFAULT_LIMITS, PROPOSAL_TTL_SECONDS, DutyDefinition
from app.duty.schema import (
    SCHEMA_VERSION, RUN_STATUSES, RUN_TRANSITIONS, PROPOSAL_STATUSES,
    PROPOSAL_TRANSITIONS, APPLY_ITEM_STATUSES, DECISIONS, _DDL,
)
from app.duty.store_base import (
    DutyConflictError, DutyDecisionError, DutySchemaVersionError, DutyStateError,
    DutyStoreError, _json_dump, _json_load,
)



class DutyRunMixin:
    # ------------------------------------------------------------------ runs
    def create_run(
        self,
        *,
        duty_id: str,
        vault_generation: int,
        slot: Optional[str],
        config_version: int = 1,
        run_id: Optional[str] = None,
        status: str = "queued",
        idempotency_key: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """插入 run；``idempotency_key`` 冲突时返回既有 run（不重复入队）。"""
        if status not in RUN_STATUSES:
            raise DutyStateError(f"未知 run 状态: {status}")
        run_id = run_id or f"run_{uuid.uuid4().hex}"
        moment = self._now(now)
        with self._lock, self._c():
            try:
                self._c().execute(
                    """
                    INSERT INTO runs(
                        run_id, duty_id, vault_generation, config_version,
                        slot, status, queued_at, idempotency_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(duty_id),
                        int(vault_generation),
                        int(config_version),
                        slot,
                        status,
                        moment,
                        idempotency_key,
                    ),
                )
                self._c().commit()
            except sqlite3.IntegrityError:
                if idempotency_key:
                    row = self._c().execute(
                        "SELECT * FROM runs WHERE idempotency_key = ?",
                        (idempotency_key,),
                    ).fetchone()
                    if row:
                        return {"created": False, "run": self._run_row(row)}
                raise DutyConflictError("run 唯一键冲突") from None
        return {"created": True, "run": self.get_run(run_id)}  # type: ignore[dict-item]

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM runs WHERE run_id = ?", (str(run_id),)
            ).fetchone()
        return self._run_row(row) if row else None

    def list_runs(
        self,
        *,
        status: Optional[str] = None,
        duty_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM runs"
        clauses: List[str] = []
        params: List[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if duty_id:
            clauses.append("duty_id = ?")
            params.append(duty_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY queued_at DESC, rowid DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self._lock:
            rows = self._c().execute(sql, params).fetchall()
        return [self._run_row(row) for row in rows]

    def count_active_runs(self) -> int:
        with self._lock:
            row = self._c().execute(
                "SELECT COUNT(*) AS n FROM runs WHERE status IN ('queued', 'running')"
            ).fetchone()
        return int(row["n"])

    def started_run_timestamps(self, duty_id: str, since: float) -> List[float]:
        with self._lock:
            rows = self._c().execute(
                "SELECT started_at FROM runs"
                " WHERE duty_id = ? AND started_at IS NOT NULL AND started_at >= ?",
                (str(duty_id), float(since)),
            ).fetchall()
        return [float(row["started_at"]) for row in rows]

    def claim_next_queued(self, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """原子领取最早 queued run 并置 running；单 worker 下的有限队列。"""
        moment = self._now(now)
        with self._lock:
            for _ in range(20):
                row = self._c().execute(
                    "SELECT run_id FROM runs WHERE status = 'queued'"
                    " ORDER BY queued_at ASC, rowid ASC LIMIT 1"
                ).fetchone()
                if row is None:
                    return None
                run_id = str(row["run_id"])
                cursor = self._c().execute(
                    "UPDATE runs SET status = 'running', started_at = ?"
                    " WHERE run_id = ? AND status = 'queued'",
                    (moment, run_id),
                )
                self._c().commit()
                if cursor.rowcount:
                    return self.get_run(run_id)
            return None

    def set_run_input(
        self,
        run_id: str,
        input_hash: str,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """写输入哈希 / 幂等键；键冲突返回既有 run，不覆盖。"""
        with self._lock, self._c():
            try:
                cursor = self._c().execute(
                    "UPDATE runs SET input_hash = ?, idempotency_key = ?"
                    " WHERE run_id = ? AND status IN ('queued', 'running')",
                    (str(input_hash), idempotency_key, str(run_id)),
                )
                self._c().commit()
            except sqlite3.IntegrityError:
                row = self._c().execute(
                    "SELECT * FROM runs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                return {
                    "ok": False,
                    "conflict": self._run_row(row) if row else None,
                    "run": self.get_run(run_id),
                }
            if cursor.rowcount == 0:
                raise DutyConflictError(f"run 不存在或状态不可更新: {run_id}")
        return {"ok": True, "conflict": None, "run": self.get_run(run_id)}

    def find_prior_runs(
        self,
        *,
        duty_id: str,
        config_version: int,
        input_hash: str,
        slot: Optional[str],
        exclude_run_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = (
            "SELECT * FROM runs WHERE duty_id = ? AND config_version = ?"
            " AND input_hash = ?"
        )
        params: List[Any] = [str(duty_id), int(config_version), str(input_hash)]
        if slot is not None:
            sql += " AND slot = ?"
            params.append(slot)
        if exclude_run_id:
            sql += " AND run_id <> ?"
            params.append(str(exclude_run_id))
        sql += " ORDER BY queued_at DESC, rowid DESC"
        with self._lock:
            rows = self._c().execute(sql, params).fetchall()
        return [self._run_row(row) for row in rows]

    def transition_run(
        self,
        run_id: str,
        status: str,
        *,
        expected: Optional[str] = None,
        error_code: Optional[str] = None,
        summary: Optional[Mapping[str, Any]] = None,
        model_usage: Optional[Mapping[str, Any]] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if status not in RUN_STATUSES:
            raise DutyStateError(f"未知 run 状态: {status}")
        moment = self._now(now)
        with self._lock, self._c():
            row = self._c().execute(
                "SELECT * FROM runs WHERE run_id = ?", (str(run_id),)
            ).fetchone()
            if row is None:
                raise DutyConflictError(f"run 不存在: {run_id}")
            current = str(row["status"])
            if expected is not None and current != expected:
                raise DutyStateError(
                    f"run {run_id} 期望状态 {expected}，实际 {current}"
                )
            if status not in RUN_TRANSITIONS.get(current, set()):
                raise DutyStateError(f"run 状态非法迁移: {current} → {status}")

            ended = moment if status not in {"queued", "running"} else row["ended_at"]
            self._c().execute(
                """
                UPDATE runs SET status = ?, ended_at = ?, error_code = ?,
                    summary = ?, model_usage = ?
                WHERE run_id = ? AND status = ?
                """,
                (
                    status,
                    ended,
                    error_code if error_code is not None else row["error_code"],
                    _json_dump(dict(summary))
                    if summary is not None
                    else row["summary"],
                    _json_dump(dict(model_usage))
                    if model_usage is not None
                    else row["model_usage"],
                    str(run_id),
                    current,
                ),
            )
            self._c().commit()
        return self.get_run(run_id)  # type: ignore[return-value]

    @staticmethod
    def _run_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "run_id": row["run_id"],
            "duty_id": row["duty_id"],
            "vault_generation": int(row["vault_generation"]),
            "config_version": int(row["config_version"]),
            "input_hash": row["input_hash"],
            "slot": row["slot"],
            "status": row["status"],
            "queued_at": row["queued_at"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "model_usage": dict(_json_load(row["model_usage"], {})),
            "error_code": row["error_code"],
            "summary": dict(_json_load(row["summary"], {})),
            "idempotency_key": row["idempotency_key"],
        }
