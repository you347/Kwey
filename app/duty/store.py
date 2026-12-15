"""值班控制存储：``<vault>/.kwey/duty.db``（独立 SQLite，带 schema_version）。

- 与可删除重建的 ``index.db`` 分离：审批、run、故障状态是控制数据，
  不能靠重建索引恢复（INNOVATION-PLAN §4.5）。
- 所有写入经本类；调用方注入时钟，测试用假时钟即可确定性推进。
- 正文敏感信息不进普通日志；本模块不打印 ops / diff 内容。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from app.duty.recipes import DEFAULT_LIMITS, PROPOSAL_TTL_SECONDS, DutyDefinition

logger = logging.getLogger("kwey.duty")

from app.duty.schema import (SCHEMA_VERSION, RUN_STATUSES, RUN_TRANSITIONS, PROPOSAL_STATUSES, PROPOSAL_TRANSITIONS, APPLY_ITEM_STATUSES, DECISIONS, _DDL)

from app.duty.store_base import (  # noqa: F401 —— 兼容旧导入路径
    DutyConflictError, DutyDecisionError, DutySchemaVersionError, DutyStateError,
    DutyStoreError, _json_dump, _json_load,
)
from app.duty.store_runs import DutyRunMixin
from app.duty.store_proposals import DutyProposalMixin


class DutyStore(DutyRunMixin, DutyProposalMixin):

    """线程安全控制存储：单连接 + RLock（与 IndexDatabase 同风格）。"""

    SCHEMA_VERSION = SCHEMA_VERSION

    def __init__(self, db_path: Path, *, clock: Optional[Any] = None) -> None:
        self._path = Path(db_path)
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._connect()

    @classmethod
    def for_vault(cls, vault_root: Path, *, clock: Optional[Any] = None) -> "DutyStore":
        return cls(Path(vault_root) / ".kwey" / "duty.db", clock=clock)

    # ------------------------------------------------------------------ setup
    def _connect(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self._conn = conn
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            for statement in _DDL:
                conn.execute(statement)
            self._check_schema()
            conn.commit()
        except Exception:
            conn.close()
            self._conn = None
            raise

    def _check_schema(self) -> None:
        conn = self._c()
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return
        try:
            found = int(row["value"])
        except (TypeError, ValueError) as exc:
            raise DutySchemaVersionError(
                f"duty.db schema_version 非法: {row['value']!r}"
            ) from exc
        if found > SCHEMA_VERSION:
            raise DutySchemaVersionError(
                f"duty.db schema_version={found} 高于当前代码 {SCHEMA_VERSION}，"
                "请升级 Kwey 或备份后手动处理"
            )
        if found < SCHEMA_VERSION:
            raise DutySchemaVersionError(
                f"duty.db schema_version={found} 低于当前代码 {SCHEMA_VERSION}，"
                "当前版本没有可用的迁移路径"
            )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.commit()
                except sqlite3.Error:
                    pass
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    def _c(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DutyStoreError("DutyStore 已关闭")
        return self._conn

    def _now(self, now: Optional[float]) -> float:
        return float(now) if now is not None else float(self._clock())

    @property
    def schema_version(self) -> int:
        with self._lock:
            row = self._c().execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            return int(row["value"]) if row else 0

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------ duties
    def save_definition(self, definition: DutyDefinition | Mapping[str, Any]) -> Dict[str, Any]:
        data = definition.to_dict() if hasattr(definition, "to_dict") else dict(definition)
        now = self._now(None)
        with self._lock, self._c():
            self._c().execute(
                """
                INSERT INTO duties(
                    duty_id, recipe, enabled, scope, schedule, limits,
                    config_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(duty_id) DO UPDATE SET
                    recipe=excluded.recipe,
                    enabled=excluded.enabled,
                    scope=excluded.scope,
                    schedule=excluded.schedule,
                    limits=excluded.limits,
                    config_version=excluded.config_version,
                    updated_at=excluded.updated_at
                """,
                (
                    str(data["duty_id"]),
                    str(data["recipe"]),
                    1 if data.get("enabled") else 0,
                    _json_dump(list(data.get("scope") or [])),
                    _json_dump(dict(data.get("schedule") or {})),
                    _json_dump(dict(data.get("limits") or {})),
                    int(data.get("config_version", 1)),
                    now,
                    now,
                ),
            )
            # 「曾经启用过」：一旦置为启用就记住，之后停用也不清（用于前端只对首次启用做计费确认）
            if data.get("enabled"):
                self._c().execute(
                    "INSERT INTO meta(key, value) VALUES (?, '1')"
                    " ON CONFLICT(key) DO UPDATE SET value = '1'",
                    (f"ever_enabled:{data['duty_id']}",),
                )
            self._c().commit()
        return self.get_definition(str(data["duty_id"]))  # type: ignore[return-value]

    def get_definition(self, duty_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._c().execute(
                "SELECT * FROM duties WHERE duty_id = ?", (str(duty_id),)
            ).fetchone()
        return self._definition_row(row) if row else None

    def list_definitions(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._c().execute(
                "SELECT * FROM duties ORDER BY duty_id"
            ).fetchall()
        return [self._definition_row(row) for row in rows]

    def _ever_enabled(self, duty_id: str, enabled: bool) -> bool:
        if enabled:
            return True
        row = self._c().execute(
            "SELECT value FROM meta WHERE key = ?", (f"ever_enabled:{duty_id}",)
        ).fetchone()
        return bool(row and str(row["value"]) == "1")

    def _definition_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        duty_id = str(row["duty_id"])
        stored_limits = {k: int(v) for k, v in dict(_json_load(row["limits"], {})).items()}
        return {
            "duty_id": duty_id,
            "recipe": row["recipe"],
            "enabled": bool(row["enabled"]),
            "ever_enabled": self._ever_enabled(duty_id, bool(row["enabled"])),
            "scope": list(_json_load(row["scope"], [])),
            "schedule": dict(_json_load(row["schedule"], {})),
            # 旧库里的定义可能缺少后来新增的预算键：读时补默认值，写回时自然补齐
            "limits": {**DEFAULT_LIMITS, **stored_limits},
            "config_version": int(row["config_version"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
