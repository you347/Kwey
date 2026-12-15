"""DutyStore 的提案 / 审批 / 应用条目部分（mixin，从 store.py 抽出）。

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



class DutyProposalMixin:
    # ------------------------------------------------------------------ proposals
    def create_proposal(
        self,
        *,
        proposal_id: str,
        run_id: str,
        ops: Sequence[Mapping[str, Any]],
        diffs: Sequence[Mapping[str, Any]],
        manifest: Sequence[Mapping[str, Any]],
        sources: Sequence[str],
        reason: str,
        proposal_hash: str,
        version: int = 1,
        status: str = "pending",
        expires_at: Optional[float] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if status not in PROPOSAL_STATUSES:
            raise DutyStateError(f"未知提案状态: {status}")
        moment = self._now(now)
        expires = float(expires_at) if expires_at is not None else moment + PROPOSAL_TTL_SECONDS
        with self._lock, self._c():
            try:
                self._c().execute(
                    """
                    INSERT INTO proposals(
                        proposal_id, run_id, version, ops, diffs, manifest,
                        sources, reason, proposal_hash, status,
                        created_at, expires_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(proposal_id),
                        str(run_id),
                        int(version),
                        _json_dump([dict(op) for op in ops]),
                        _json_dump([dict(diff) for diff in diffs]),
                        _json_dump([dict(entry) for entry in manifest]),
                        _json_dump(list(sources)),
                        str(reason or ""),
                        str(proposal_hash),
                        status,
                        moment,
                        expires,
                        moment,
                    ),
                )
                for entry in manifest:
                    self._c().execute(
                        """
                        INSERT OR REPLACE INTO manifest_entries(
                            proposal_id, path, exists_flag, raw_sha256, mtime, role
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(proposal_id),
                            str(entry.get("path") or ""),
                            1 if entry.get("exists") else 0,
                            entry.get("raw_sha256"),
                            entry.get("mtime"),
                            str(entry.get("role") or "input"),
                        ),
                    )
                self._c().commit()
            except sqlite3.IntegrityError as exc:
                raise DutyConflictError("提案唯一键冲突（同一 run 版本重复）") from exc
        return self.get_proposal(proposal_id)  # type: ignore[return-value]

    def get_proposal(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if row is None:
                return None
            manifest_rows = self._c().execute(
                "SELECT * FROM manifest_entries WHERE proposal_id = ? ORDER BY id",
                (str(proposal_id),),
            ).fetchall()
        data = self._proposal_row(row)
        data["manifest"] = [
            {
                "path": item["path"],
                "exists": bool(item["exists_flag"]),
                "raw_sha256": item["raw_sha256"],
                "mtime": item["mtime"],
                "role": item["role"],
            }
            for item in manifest_rows
        ]
        return data

    def list_proposals(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        sql = (
            "SELECT p.*, (SELECT COUNT(*) FROM manifest_entries m"
            " WHERE m.proposal_id = p.proposal_id) AS manifest_count FROM proposals p"
        )
        params: List[Any] = []
        if status:
            sql += " WHERE p.status = ?"
            params.append(status)
        sql += " ORDER BY p.created_at DESC, p.rowid DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self._lock:
            rows = self._c().execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = self._proposal_row(row)
            item["manifest_count"] = int(row["manifest_count"])
            result.append(item)
        return result

    def latest_proposal_for_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM proposals WHERE run_id = ?"
                " ORDER BY version DESC, created_at DESC LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return self._proposal_row(row) if row else None

    def count_unresolved_proposals(self) -> int:
        with self._lock:
            row = self._c().execute(
                "SELECT COUNT(*) AS n FROM proposals"
                " WHERE status IN ('pending', 'applying', 'partial', 'uncertain')"
            ).fetchone()
        return int(row["n"])

    def transition_proposal(
        self,
        proposal_id: str,
        status: str,
        *,
        expected: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if status not in PROPOSAL_STATUSES:
            raise DutyStateError(f"未知提案状态: {status}")
        moment = self._now(now)
        with self._lock, self._c():
            row = self._c().execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if row is None:
                raise DutyConflictError(f"提案不存在: {proposal_id}")
            current = str(row["status"])
            if expected is not None and current != expected:
                raise DutyStateError(
                    f"提案 {proposal_id} 期望状态 {expected}，实际 {current}"
                )
            if status not in PROPOSAL_TRANSITIONS.get(current, set()):
                raise DutyStateError(f"提案状态非法迁移: {current} → {status}")
            self._c().execute(
                "UPDATE proposals SET status = ?, updated_at = ?"
                " WHERE proposal_id = ? AND status = ?",
                (status, moment, str(proposal_id), current),
            )
            self._c().commit()
        return self.get_proposal(proposal_id)  # type: ignore[return-value]

    def expire_pending(self, *, now: Optional[float] = None) -> int:
        moment = self._now(now)
        with self._lock, self._c():
            cursor = self._c().execute(
                "UPDATE proposals SET status = 'expired', updated_at = ?"
                " WHERE status = 'pending' AND expires_at <= ?",
                (moment, moment),
            )
            self._c().commit()
        return int(cursor.rowcount or 0)

    @staticmethod
    def _proposal_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "proposal_id": row["proposal_id"],
            "run_id": row["run_id"],
            "version": int(row["version"]),
            "ops": list(_json_load(row["ops"], [])),
            "diffs": list(_json_load(row["diffs"], [])),
            "manifest": list(_json_load(row["manifest"], [])),
            "sources": list(_json_load(row["sources"], [])),
            "reason": row["reason"],
            "proposal_hash": row["proposal_hash"],
            "status": row["status"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------ decisions
    def record_decision(
        self,
        proposal_id: str,
        *,
        version: int,
        decision: str,
        actor: str,
        reason: str = "",
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """原子记录批准/拒绝；重复批准返回既有 decision，不再次执行。"""
        if decision not in DECISIONS:
            raise DutyDecisionError(f"未知 decision: {decision}")
        moment = self._now(now)
        with self._lock, self._c():
            proposal = self._c().execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if proposal is None:
                raise DutyConflictError(f"提案不存在: {proposal_id}")
            if int(proposal["version"]) != int(version):
                raise DutyConflictError(
                    f"提案版本不匹配：期望 {proposal['version']}，收到 {version}"
                )
            existing = self._c().execute(
                "SELECT * FROM decisions WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
            if existing:
                return {
                    "created": False,
                    "decision": dict(existing),
                    "proposal_status": proposal["status"],
                }
            if str(proposal["status"]) != "pending":
                raise DutyStateError(
                    f"提案当前状态 {proposal['status']} 不可决策（仅 pending）"
                )
            target = "rejected" if decision == "reject" else "applying"
            self._c().execute(
                """
                INSERT INTO decisions(
                    proposal_id, version, decision, actor, ts, reason
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(proposal_id),
                    int(version),
                    decision,
                    str(actor or ""),
                    moment,
                    str(reason or ""),
                ),
            )
            self._c().execute(
                "UPDATE proposals SET status = ?, updated_at = ?"
                " WHERE proposal_id = ? AND status = 'pending'",
                (target, moment, str(proposal_id)),
            )
            self._c().commit()
        return {
            "created": True,
            "decision": {
                "proposal_id": str(proposal_id),
                "version": int(version),
                "decision": decision,
                "actor": str(actor or ""),
                "ts": moment,
                "reason": str(reason or ""),
            },
            "proposal_status": target,
        }

    def get_decision(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM decisions WHERE proposal_id = ?", (str(proposal_id),)
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------ apply items
    def record_apply_item(
        self,
        proposal_id: str,
        op_index: int,
        *,
        status: str,
        result_paths: Optional[Sequence[str]] = None,
        error: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if status not in APPLY_ITEM_STATUSES:
            raise DutyStateError(f"未知 apply 项状态: {status}")
        moment = self._now(now)
        with self._lock, self._c():
            existing = self._c().execute(
                "SELECT * FROM apply_items WHERE proposal_id = ? AND op_index = ?",
                (str(proposal_id), int(op_index)),
            ).fetchone()
            if existing and str(existing["status"]) == "applied" and status != "applied":
                raise DutyConflictError("已应用项不可重跑或改判")
            paths_json = _json_dump(list(result_paths or []))
            if existing:
                self._c().execute(
                    """
                    UPDATE apply_items SET status = ?, result_paths = ?, error = ?,
                        intent_at = ?, result_at = ?
                    WHERE proposal_id = ? AND op_index = ?
                    """,
                    (
                        status,
                        paths_json,
                        error,
                        existing["intent_at"] if existing["intent_at"] else (
                            moment if status == "intent" else None
                        ),
                        moment if status != "intent" else existing["result_at"],
                        str(proposal_id),
                        int(op_index),
                    ),
                )
            else:
                self._c().execute(
                    """
                    INSERT INTO apply_items(
                        proposal_id, op_index, intent_at, result_at,
                        status, result_paths, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(proposal_id),
                        int(op_index),
                        moment if status == "intent" else None,
                        moment if status != "intent" else None,
                        status,
                        paths_json,
                        error,
                    ),
                )
            self._c().commit()
        return self.get_apply_item(proposal_id, op_index)  # type: ignore[return-value]

    def get_apply_item(self, proposal_id: str, op_index: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM apply_items WHERE proposal_id = ? AND op_index = ?",
                (str(proposal_id), int(op_index)),
            ).fetchone()
        return self._apply_item_row(row) if row else None

    def list_apply_items(self, proposal_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._c().execute(
                "SELECT * FROM apply_items WHERE proposal_id = ? ORDER BY op_index",
                (str(proposal_id),),
            ).fetchall()
        return [self._apply_item_row(row) for row in rows]

    @staticmethod
    def _apply_item_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "proposal_id": row["proposal_id"],
            "op_index": int(row["op_index"]),
            "intent_at": row["intent_at"],
            "result_at": row["result_at"],
            "status": row["status"],
            "result_paths": list(_json_load(row["result_paths"], [])),
            "error": row["error"],
        }
