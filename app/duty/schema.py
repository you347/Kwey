"""值班存储的 SQLite DDL 与状态机常量（Phase 3 拆分）。

只放纯数据与建表语句，不含任何 IO；store.py 与领域逻辑继续引用这些名字。
"""

from __future__ import annotations

from typing import Dict

SCHEMA_VERSION = 1

RUN_STATUSES = {
    "queued",
    "running",
    "no_change",
    "awaiting_review",
    "failed",
    "budget_exceeded",
    "skipped",
}

# queued → running → 终态；终态不再迁移（重启不把 applying 自动恢复成 pending）。
RUN_TRANSITIONS: Dict[str, set] = {
    "queued": {"running", "skipped", "failed", "budget_exceeded", "no_change"},
    "running": {"no_change", "awaiting_review", "failed", "budget_exceeded", "skipped"},
    "no_change": set(),
    "awaiting_review": set(),
    "failed": set(),
    "budget_exceeded": set(),
    "skipped": set(),
}

PROPOSAL_STATUSES = {
    "pending",
    "rejected",
    "expired",
    "stale",
    "applying",
    "applied",
    "partial",
    "uncertain",
    "interrupted",
}

PROPOSAL_TRANSITIONS: Dict[str, set] = {
    "pending": {"rejected", "expired", "stale", "applying"},
    "applying": {"applied", "partial", "uncertain", "interrupted"},
    "partial": {"applied", "uncertain", "interrupted"},
    "uncertain": {"applied", "partial", "interrupted"},
    "interrupted": {"applied", "partial", "uncertain"},
    "rejected": set(),
    "expired": set(),
    "stale": set(),
    "applied": set(),
}

APPLY_ITEM_STATUSES = {"intent", "applied", "failed", "uncertain"}

DECISIONS = {"approve", "reject"}

_DDL = [
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """
    CREATE TABLE IF NOT EXISTS duties (
        duty_id        TEXT PRIMARY KEY,
        recipe         TEXT NOT NULL,
        enabled        INTEGER NOT NULL,
        scope          TEXT NOT NULL,
        schedule       TEXT NOT NULL,
        limits         TEXT NOT NULL,
        config_version INTEGER NOT NULL,
        created_at     REAL NOT NULL,
        updated_at     REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS runs (
        run_id           TEXT PRIMARY KEY,
        duty_id          TEXT NOT NULL,
        vault_generation INTEGER NOT NULL,
        config_version   INTEGER NOT NULL,
        input_hash       TEXT,
        slot             TEXT,
        status           TEXT NOT NULL,
        queued_at        REAL NOT NULL,
        started_at       REAL,
        ended_at         REAL,
        model_usage      TEXT NOT NULL DEFAULT '{}',
        error_code       TEXT,
        summary          TEXT NOT NULL DEFAULT '{}',
        idempotency_key  TEXT UNIQUE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS proposals (
        proposal_id   TEXT PRIMARY KEY,
        run_id        TEXT NOT NULL,
        version       INTEGER NOT NULL,
        ops           TEXT NOT NULL,
        diffs         TEXT NOT NULL,
        manifest      TEXT NOT NULL,
        sources       TEXT NOT NULL,
        reason        TEXT NOT NULL DEFAULT '',
        proposal_hash TEXT NOT NULL,
        status        TEXT NOT NULL,
        created_at    REAL NOT NULL,
        expires_at    REAL NOT NULL,
        updated_at    REAL NOT NULL,
        UNIQUE (run_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS manifest_entries (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        proposal_id TEXT NOT NULL,
        path        TEXT NOT NULL,
        exists_flag INTEGER NOT NULL,
        raw_sha256  TEXT,
        mtime       REAL,
        role        TEXT NOT NULL,
        UNIQUE (proposal_id, path, role)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS apply_items (
        proposal_id  TEXT NOT NULL,
        op_index     INTEGER NOT NULL,
        intent_at    REAL,
        result_at    REAL,
        status       TEXT NOT NULL,
        result_paths TEXT NOT NULL DEFAULT '[]',
        error        TEXT,
        PRIMARY KEY (proposal_id, op_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS decisions (
        proposal_id TEXT PRIMARY KEY,
        version     INTEGER NOT NULL,
        decision    TEXT NOT NULL,
        actor       TEXT NOT NULL,
        ts          REAL NOT NULL,
        reason      TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_runs_duty_status ON runs(duty_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_runs_input ON runs(duty_id, config_version, input_hash)",
    "CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals(status)",
    "CREATE INDEX IF NOT EXISTS idx_proposals_run ON proposals(run_id)",
]


