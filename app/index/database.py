"""SQLite 连接管理、建表 DDL、FTS5 虚表、检索查询。

文件位置：``<vault>/.kwey/index.db``。全部表可整库重建（删除文件即可，G4）。

FTS5 中文策略（风险点④）：unicode61 tokenizer 不切分 CJK，因此索引与查询前
统一按字切分（``cjk_space``），查询短语用双引号保证相邻；snippet 输出后用
``cjk_compact`` 去掉字符间空格，中文截断显示正常。
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.telemetry import log_event, record_lock_wait

logger = logging.getLogger("kwey.db")

CJK_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff])")


def cjk_space(text: str) -> str:
    """CJK 相邻字符之间插入空格（按字切分），供 FTS5 索引/查询。"""
    return CJK_RE.sub(r"\1 ", text)


def cjk_compact(text: str) -> str:
    """去掉 CJK 字符之间的空格（snippet 后处理，中文截断还原）。"""
    return re.sub(r"([\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]) (?=[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff])", r"\1", text)


DDL = [
    """
    CREATE TABLE IF NOT EXISTS notes (
        path     TEXT PRIMARY KEY,
        title    TEXT NOT NULL,
        mtime    REAL NOT NULL,
        size     INTEGER NOT NULL,
        created  TEXT,
        updated  TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tags (
        note_path TEXT NOT NULL,
        tag       TEXT NOT NULL,
        source    TEXT NOT NULL,
        PRIMARY KEY (note_path, tag, source)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS links (
        source_path TEXT NOT NULL,
        target      TEXT NOT NULL,
        target_path TEXT,
        kind        TEXT NOT NULL,
        line        INTEGER,
        PRIMARY KEY (source_path, target, kind, line)
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5 (
        path UNINDEXED,
        title,
        body,
        tags,
        tokenize = 'unicode61 remove_diacritics 2'
    )
    """,
    # 附件全文索引：与笔记库完全隔离（不含标签/双链语义、不参与图扩展）
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS attachments_fts USING fts5 (
        path UNINDEXED,
        title,
        body,
        tokenize = 'unicode61 remove_diacritics 2'
    )
    """,
    # 附件索引状态：让「超限/截断/缺转换器」等未完整索引原因在界面上可见
    """
    CREATE TABLE IF NOT EXISTS attachment_status (
        path    TEXT PRIMARY KEY,
        state   TEXT NOT NULL,
        detail  TEXT,
        mtime   REAL,
        size    INTEGER,
        updated REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)
    """,
    # 结构化视图（Bases）：frontmatter 原样 JSON 入索引，避免每次查询读盘解析。
    # 属于可重建索引，永不作为事实源。
    """
    CREATE TABLE IF NOT EXISTS props (
        note_path TEXT PRIMARY KEY,
        data      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_path)",
    "CREATE INDEX IF NOT EXISTS idx_tags_tag ON tags(tag)",
    # notes_fts 的 path 列是 UNINDEXED：按 path 删除会全表扫描（大库逐篇重索引时
    # 变成 O(n²)）。这里记住 path → FTS5 rowid，更新/删除按 rowid O(1) 定位；
    # 老库缺失映射时首次仍回退按 path 删除一次，之后自动补齐。
    """
    CREATE TABLE IF NOT EXISTS fts_rows (
        path  TEXT PRIMARY KEY,
        rowid INTEGER NOT NULL
    )
    """,
]


class IndexDatabase:
    """SQLite 索引封装。线程安全：单连接 + 锁（写频率低，足够）。"""

    def __init__(self, vault_root: Path) -> None:
        self._lock = threading.RLock()
        self._root = Path(vault_root)
        self._conn: Optional[sqlite3.Connection] = None
        # 索引损坏被自动重建时为 True（启动一致性检查在 vault.info().maintenance 里透出）
        self.repaired = False
        # 批量写入嵌套深度：>0 时各写方法不单独 commit，由 batch() 最外层统一提交
        self._batch = 0
        self.connect()

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _is_corruption(exc: sqlite3.DatabaseError) -> bool:
        """SQLite 报告的「文件不是数据库 / 镜像损坏」类错误（区别于 locked/busy）。"""
        text = str(exc).lower()
        return any(token in text for token in (
            "not a database", "malformed", "corrupt", "file is encrypted",
        ))

    def _quarantine_corrupt_db(self, db_path: Path, reason: str) -> None:
        """把损坏的索引文件改名留档（旁路保留现场），下次连接会新建空库并全量重建。"""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(db_path) + suffix)
            if not src.exists():
                continue
            target = src.with_name(f"{src.name}.corrupt-{stamp}")
            index = 2
            while target.exists():
                target = src.with_name(f"{src.name}.corrupt-{stamp}-{index}")
                index += 1
            try:
                os.replace(src, target)
            except OSError:
                try:
                    src.unlink()
                except OSError:
                    pass
        self.repaired = True
        logger.warning("索引文件损坏（%s），已隔离旧文件并重建: %s", reason, db_path)

    def connect(self, allow_repair: bool = True) -> None:
        db_path = self._root / ".kwey" / "index.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        started = time.perf_counter()
        try:
            self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
            # 瞬时写冲突先等 5s，而不是直接 database is locked；等待与失败都留痕。
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            for stmt in DDL:
                self._conn.execute(stmt)
            self._migrate()
            self._conn.commit()
        except sqlite3.DatabaseError as exc:
            text = str(exc).lower()
            if "locked" in text or "busy" in text:
                record_lock_wait("index.connect", (time.perf_counter() - started) * 1000,
                                 False, str(exc))
                raise
            if not allow_repair or not self._is_corruption(exc):
                raise
            # 索引只是派生数据：损坏不再让知识库打不开，隔离旧库后重建空库
            try:
                if self._conn is not None:
                    self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None
            self._quarantine_corrupt_db(db_path, str(exc))
            log_event("db", "repair", ok=True, reason="corrupt", error=str(exc)[:200])
            self.connect(allow_repair=False)
        else:
            log_event("db", "connect", ok=True, busy_timeout_ms=5000,
                      duration_ms=round((time.perf_counter() - started) * 1000, 2))

    def _migrate(self) -> None:
        """老库增列（CREATE TABLE IF NOT EXISTS 不会补列）。幂等，失败不阻断启动。"""
        try:
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(notes)")}
            if "excerpt" not in cols:
                self._conn.execute("ALTER TABLE notes ADD COLUMN excerpt TEXT")
        except sqlite3.Error:
            pass

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.commit()
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.connect()
        return self._conn

    def _commit(self) -> None:
        """写方法统一提交点：批量事务内延迟到最外层 `batch()` 再提交。"""
        if self._batch == 0 and self._conn is not None:
            self._conn.commit()

    @contextmanager
    def batch(self):
        """把多次写入合并成一次提交（整库重建 / 单篇增量索引）。

        嵌套调用时只有最外层提交；中途抛错由最外层回滚（索引是可重建派生数据，
        下次打开会按需重扫）。批内持锁，其它线程不会读到半批状态。
        """
        with self._lock:
            outer = self._batch == 0
            self._batch += 1
            try:
                yield
            except BaseException:
                self._batch -= 1
                if outer and self._conn is not None:
                    try:
                        self._conn.rollback()
                    except sqlite3.Error:
                        pass
                raise
            else:
                self._batch -= 1
                if outer and self._conn is not None:
                    self._conn.commit()

    def flush(self) -> None:
        """立即提交当前批量事务内的已写内容（整库扫描按批提交，控制 WAL 体积）。"""
        with self._lock:
            if self._conn is not None:
                self._conn.commit()

    def reset(self) -> None:
        """整库重建入口：清空全部索引数据（保留连接）。"""
        with self._lock:
            c = self.conn
            c.execute("DELETE FROM notes")
            c.execute("DELETE FROM tags")
            c.execute("DELETE FROM links")
            c.execute("DELETE FROM notes_fts")
            c.execute("DELETE FROM fts_rows")
            c.execute("DELETE FROM attachments_fts")
            c.execute("DELETE FROM attachment_status")
            c.execute("DELETE FROM props")
            c.execute("DELETE FROM meta")
            self._commit()

    # ------------------------------------------------------------------ notes
    def upsert_note(
        self,
        path: str,
        title: str,
        mtime: float,
        size: int,
        created: Optional[str] = None,
        updated: Optional[str] = None,
        excerpt: Optional[str] = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO notes (path, title, mtime, size, created, updated, excerpt)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    title=excluded.title, mtime=excluded.mtime, size=excluded.size,
                    created=excluded.created, updated=excluded.updated,
                    excerpt=excluded.excerpt
                """,
                (path, title, mtime, size, created, updated, excerpt),
            )
            self._commit()

    def remove_note(self, path: str) -> None:
        with self._lock:
            c = self.conn
            c.execute("DELETE FROM notes WHERE path = ?", (path,))
            c.execute("DELETE FROM tags WHERE note_path = ?", (path,))
            c.execute("DELETE FROM links WHERE source_path = ?", (path,))
            self._delete_note_fts(path)
            c.execute("DELETE FROM props WHERE note_path = ?", (path,))
            self._commit()

    def get_note(self, path: str) -> Optional[Dict]:
        with self._lock:
            row = self.conn.execute(
                "SELECT path, title, mtime, size, created, updated, excerpt"
                " FROM notes WHERE path = ?",
                (path,),
            ).fetchone()
        if row is None:
            return None
        keys = ("path", "title", "mtime", "size", "created", "updated", "excerpt")
        return dict(zip(keys, row))

    def all_notes(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT path, title, mtime, size, created, updated, excerpt FROM notes"
            ).fetchall()
        keys = ("path", "title", "mtime", "size", "created", "updated", "excerpt")
        return [dict(zip(keys, r)) for r in rows]

    def all_note_paths(self) -> List[str]:
        """全部笔记路径（重开恢复链接图用：省去 50k 个 dict 的构造）。"""
        with self._lock:
            rows = self.conn.execute("SELECT path FROM notes").fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------ props
    def upsert_props(self, path: str, data: Dict) -> None:
        """写入 frontmatter 快照（JSON）。空 dict 也写，代表"有笔记但无属性"。"""
        import json as _json

        with self._lock:
            self.conn.execute(
                "INSERT INTO props (note_path, data) VALUES (?, ?)"
                " ON CONFLICT(note_path) DO UPDATE SET data=excluded.data",
                (path, _json.dumps(data or {}, ensure_ascii=False, default=str)),
            )
            self._commit()

    def get_props(self, path: str) -> Dict:
        import json as _json

        with self._lock:
            row = self.conn.execute(
                "SELECT data FROM props WHERE note_path = ?", (path,)
            ).fetchone()
        if row is None:
            return {}
        try:
            return _json.loads(row[0])
        except (ValueError, TypeError):
            return {}

    def all_props(self) -> Dict[str, Dict]:
        """全部 frontmatter 快照 → {path: dict}。结构化视图一次查询用。"""
        import json as _json

        with self._lock:
            rows = self.conn.execute("SELECT note_path, data FROM props").fetchall()
        out: Dict[str, Dict] = {}
        for path, raw in rows:
            try:
                out[path] = _json.loads(raw)
            except (ValueError, TypeError):
                out[path] = {}
        return out

    def props_keys(self) -> List[str]:
        """全部出现过的 frontmatter 键（去重）。"""
        import json as _json

        with self._lock:
            rows = self.conn.execute("SELECT data FROM props").fetchall()
        keys = set()
        for (raw,) in rows:
            try:
                data = _json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict):
                keys.update(str(k) for k in data)
        return sorted(keys)

    def count_notes(self) -> int:
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])

    # ------------------------------------------------------------------ fts
    def _delete_note_fts(self, path: str) -> None:
        """按 rowid 删 FTS 行（O(1)）；老库无映射时回退按 path 删除一次。"""
        c = self.conn
        row = c.execute("SELECT rowid FROM fts_rows WHERE path = ?", (path,)).fetchone()
        if row is not None:
            c.execute("DELETE FROM notes_fts WHERE rowid = ?", (int(row[0]),))
            c.execute("DELETE FROM fts_rows WHERE path = ?", (path,))
        else:
            c.execute("DELETE FROM notes_fts WHERE path = ?", (path,))

    def upsert_fts(
        self, path: str, title: str, body: str, tags_joined: str, replace: bool = True
    ) -> None:
        """写入 FTS 行；正文/标题/标签均按字切分。

        replace=False 只插入（整库重建刚 reset 后的快路径，省掉按 path 的清理扫描）。
        """
        with self._lock:
            c = self.conn
            if replace:
                self._delete_note_fts(path)
            cur = c.execute(
                "INSERT INTO notes_fts (path, title, body, tags) VALUES (?, ?, ?, ?)",
                (path, cjk_space(title), cjk_space(body), cjk_space(tags_joined)),
            )
            if cur.lastrowid is not None:
                c.execute(
                    "INSERT INTO fts_rows (path, rowid) VALUES (?, ?)"
                    " ON CONFLICT(path) DO UPDATE SET rowid = excluded.rowid",
                    (path, int(cur.lastrowid)),
                )
            self._commit()

    # ------------------------------------------------------------------ attachments
    def upsert_attachment_fts(self, path: str, title: str, body: str) -> None:
        """写入附件全文（先删后插）；与 notes_fts 完全隔离。"""
        with self._lock:
            c = self.conn
            c.execute("DELETE FROM attachments_fts WHERE path = ?", (path,))
            c.execute(
                "INSERT INTO attachments_fts (path, title, body) VALUES (?, ?, ?)",
                (path, cjk_space(title), cjk_space(body)),
            )
            self._commit()

    def remove_attachment_fts(self, path: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM attachments_fts WHERE path = ?", (path,))
            self._commit()

    def count_attachments(self) -> int:
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM attachments_fts").fetchone()[0])

    def set_attachment_status(
        self,
        path: str,
        state: str,
        detail: str = "",
        mtime: Optional[float] = None,
        size: Optional[int] = None,
    ) -> None:
        """记录附件索引状态（indexed / too_large / truncated / empty / ...）。"""
        with self._lock:
            self.conn.execute(
                "INSERT INTO attachment_status (path, state, detail, mtime, size, updated)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET"
                " state=excluded.state, detail=excluded.detail, mtime=excluded.mtime,"
                " size=excluded.size, updated=excluded.updated",
                (path, state, detail or "", mtime, size, time.time()),
            )
            self._commit()

    def attachment_status(self, path: str) -> Optional[Dict[str, object]]:
        with self._lock:
            row = self.conn.execute(
                "SELECT path, state, detail, mtime, size, updated"
                " FROM attachment_status WHERE path = ?",
                (path,),
            ).fetchone()
        if row is None:
            return None
        return {
            "path": row[0],
            "state": row[1],
            "detail": row[2] or "",
            "mtime": row[3],
            "size": row[4],
            "updated": row[5],
        }

    def attachment_statuses(self) -> Dict[str, Dict[str, str]]:
        """全部附件状态（文件树批量标注用）→ {path: {state, detail}}。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT path, state, detail FROM attachment_status"
            ).fetchall()
        return {r[0]: {"state": r[1], "detail": r[2] or ""} for r in rows}

    def remove_attachment_status(self, path: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM attachment_status WHERE path = ?", (path,))
            self._commit()

    def search_attachments(
        self,
        terms: List[str],
        path_prefix: Optional[str] = None,
        file_pattern: Optional[str] = None,
        limit: int = 50,
    ) -> Tuple[List[Dict], int]:
        """附件全文检索。返回 (hits, total)，hit 带 ``kind='attachment'``。

        附件没有标签/双链，只支持 path:/file: 过滤（tag: 不适用于附件）。
        """
        if not terms:
            return [], 0
        where = ["attachments_fts MATCH :match"]
        params: Dict[str, object] = {"match": " ".join(terms), "limit": limit}
        if path_prefix:
            where.append("path LIKE :pp")
            params["pp"] = path_prefix.rstrip("/") + "/%"
        if file_pattern:
            where.append("(title LIKE :fp OR path LIKE :fp2)")
            params["fp"] = f"%{file_pattern}%"
            params["fp2"] = f"%{file_pattern}%"
        where_sql = " WHERE " + " AND ".join(where)

        with self._lock:
            c = self.conn
            total = int(
                c.execute(f"SELECT COUNT(*) FROM attachments_fts{where_sql}", params).fetchone()[0]
            )
            rows = c.execute(
                "SELECT path, title, -bm25(attachments_fts) AS score,"
                " snippet(attachments_fts, 2, '<mark>', '</mark>', '…', 24) AS snip"
                f" FROM attachments_fts{where_sql}"
                " ORDER BY score DESC, path ASC LIMIT :limit",
                params,
            ).fetchall()

        hits = [
            {
                "path": r[0],
                # 标题取路径末段原文：FTS 里按字切分会带空格，不能直接展示
                "title": str(r[0]).rsplit("/", 1)[-1],
                "score": round(float(r[2]), 6),
                "snippet": cjk_compact(r[3] or ""),
                "tags": [],
                "kind": "attachment",
                "format": str(r[0]).rsplit(".", 1)[-1].lower() if "." in str(r[0]) else "",
            }
            for r in rows
        ]
        return hits, total

    # ------------------------------------------------------------------ links
    def replace_links(self, path: str, rows: Sequence[Tuple[str, Optional[str], str, int]]) -> None:
        """覆盖某笔记全部出链。rows: (target, target_path|None, kind, line)。"""
        with self._lock:
            c = self.conn
            c.execute("DELETE FROM links WHERE source_path = ?", (path,))
            c.executemany(
                "INSERT OR IGNORE INTO links (source_path, target, target_path, kind, line)"
                " VALUES (?, ?, ?, ?, ?)",
                [(path, t, tp, k, ln) for (t, tp, k, ln) in rows],
            )
            self._commit()

    def links_for(self, path: str) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT source_path, target, target_path, kind, line"
                " FROM links WHERE source_path = ?",
                (path,),
            ).fetchall()
        return [
            {"source_path": r[0], "target": r[1], "target_path": r[2], "kind": r[3], "line": r[4]}
            for r in rows
        ]

    def link_sources(self, target_path: str) -> List[str]:
        """引用某路径的全部源笔记（去重），供改名重写。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT source_path FROM links WHERE target_path = ?",
                (target_path,),
            ).fetchall()
        return [r[0] for r in rows]

    def break_links_to(self, target_path: str) -> None:
        """目标被删除后，把指向它的链接标记为断链（target_path = NULL）。"""
        with self._lock:
            self.conn.execute(
                "UPDATE links SET target_path = NULL WHERE target_path = ?",
                (target_path,),
            )
            self._commit()

    def all_links(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT source_path, target, target_path, kind, line FROM links"
            ).fetchall()
        return [
            {"source_path": r[0], "target": r[1], "target_path": r[2], "kind": r[3], "line": r[4]}
            for r in rows
        ]

    def all_link_pairs(self) -> List[Tuple[str, str]]:
        """全部已解析链接 (source_path, target_path)；恢复内存图无需其余列。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT source_path, target_path FROM links WHERE target_path IS NOT NULL"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def unresolved_links(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT source_path, target, target_path, kind, line"
                " FROM links WHERE target_path IS NULL"
            ).fetchall()
        return [
            {"source_path": r[0], "target": r[1], "target_path": r[2], "kind": r[3], "line": r[4]}
            for r in rows
        ]

    def update_link_resolution(self, source_path: str, target: str, target_path: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE links SET target_path = ? WHERE source_path = ? AND target = ?",
                (target_path, source_path, target),
            )
            self._commit()

    # ------------------------------------------------------------------ tags
    def replace_tags(self, path: str, rows: Sequence[Tuple[str, str]]) -> None:
        """覆盖某笔记全部标签。rows: (tag, source)。"""
        with self._lock:
            c = self.conn
            c.execute("DELETE FROM tags WHERE note_path = ?", (path,))
            c.executemany(
                "INSERT OR IGNORE INTO tags (note_path, tag, source) VALUES (?, ?, ?)",
                [(path, t, s) for (t, s) in rows],
            )
            self._commit()

    def tags_of_note(self, path: str) -> List[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT tag FROM tags WHERE note_path = ? ORDER BY tag", (path,)
            ).fetchall()
        return [r[0] for r in rows]

    def tag_counts(self) -> List[Tuple[str, int]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT tag, COUNT(DISTINCT note_path) AS n FROM tags GROUP BY tag ORDER BY tag"
            ).fetchall()
        return [(r[0], int(r[1])) for r in rows]

    def notes_with_tag(self, tag: str) -> List[Tuple[str, str]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT t.note_path, n.title FROM tags t"
                " LEFT JOIN notes n ON n.path = t.note_path"
                " WHERE t.tag = ? ORDER BY t.note_path",
                (tag,),
            ).fetchall()
        return [(r[0], r[1] or r[0]) for r in rows]

    def all_tag_note_pairs(self) -> List[Tuple[str, str]]:
        """全部 (note_path, tag) 去重对，供标签树按前缀聚合。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT note_path, tag FROM tags ORDER BY tag, note_path"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    # ------------------------------------------------------------------ search
    @staticmethod
    def _prefix_conditions(column: str, path_prefix: Optional[str]) -> Tuple[List[str], Dict[str, object]]:
        if not path_prefix:
            return [], {}
        prefix = path_prefix.rstrip("/")
        if not prefix:
            return ["1 = 0"], {}
        # 归一化路径无前导斜杠；prefix + "/" 起、prefix + "0" 止（'/' < '0'）覆盖所有子路径
        return [f"{column} >= :pp_lo AND {column} < :pp_hi"], {
            "pp_lo": prefix + "/",
            "pp_hi": prefix + "0",
        }

    @classmethod
    def _filter_sql(
        cls, path_prefix: Optional[str], tag: Optional[str], file_pattern: Optional[str]
    ) -> Tuple[List[str], Dict[str, object]]:
        """path:/tag:/file: 过滤的 SQL 片段（notes 表）；只读操作符查询与候选过滤共用。"""
        where: List[str] = []
        params: Dict[str, object] = {}
        path_where, path_params = cls._prefix_conditions("n.path", path_prefix)
        where += path_where
        params.update(path_params)
        if tag:
            where.append("n.path IN (SELECT note_path FROM tags WHERE tag = :tag)")
            params["tag"] = tag
        if file_pattern:
            where.append("(n.title LIKE :fp OR n.path LIKE :fp2)")
            params["fp"] = f"%{file_pattern}%"
            params["fp2"] = f"%{file_pattern}%"
        return where, params

    @classmethod
    def _fts_filter_sql(
        cls, path_prefix: Optional[str], tag: Optional[str], file_pattern: Optional[str]
    ) -> Tuple[List[str], Dict[str, object]]:
        """过滤条件直接作用在 notes_fts 行上，避免对全部命中做 notes 表连接。

        路径范围用 notes_fts.path；标签走 tags 子查询；file: 仍需 notes 的原始标题，
        用 path IN (SELECT ...) 一次子查询（比逐命中连接省去 50k 次笔记表查找）。
        """
        where: List[str] = []
        params: Dict[str, object] = {}
        path_where, path_params = cls._prefix_conditions("notes_fts.path", path_prefix)
        where += path_where
        params.update(path_params)
        if tag:
            where.append("notes_fts.path IN (SELECT note_path FROM tags WHERE tag = :tag)")
            params["tag"] = tag
        if file_pattern:
            where.append(
                "notes_fts.path IN (SELECT path FROM notes WHERE title LIKE :fp OR path LIKE :fp2)"
            )
            params["fp"] = f"%{file_pattern}%"
            params["fp2"] = f"%{file_pattern}%"
        return where, params

    def _tags_for_paths(self, paths: Sequence[str]) -> Dict[str, List[str]]:
        """批量取笔记标签 → {path: [tag...]}；一次查询替代逐条 tags_of_note。"""
        out: Dict[str, List[str]] = {}
        unique = list(dict.fromkeys(p for p in paths if p))
        for start in range(0, len(unique), 400):
            chunk = unique[start : start + 400]
            placeholders = ",".join("?" * len(chunk))
            with self._lock:
                rows = self.conn.execute(
                    "SELECT DISTINCT note_path, tag FROM tags"
                    f" WHERE note_path IN ({placeholders}) ORDER BY note_path, tag",
                    chunk,
                ).fetchall()
            for path, tag in rows:
                out.setdefault(path, []).append(tag)
        return out

    def paths_matching(
        self,
        path_prefix: Optional[str] = None,
        tag: Optional[str] = None,
        file_pattern: Optional[str] = None,
    ) -> Set[str]:
        """满足 path:/tag:/file: 过滤的全部笔记路径（不限条数，不含已删除的残留）。"""
        where, params = self._filter_sql(path_prefix, tag, file_pattern)
        sql = "SELECT n.path FROM notes n"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._lock:
            rows = self.conn.execute(sql, params).fetchall()
        return {row[0] for row in rows}

    def search(
        self,
        terms: List[str],
        path_prefix: Optional[str] = None,
        tag: Optional[str] = None,
        file_pattern: Optional[str] = None,
        limit: int = 50,
    ) -> Tuple[List[Dict], int]:
        """FTS5 BM25 检索 + 结构化过滤。返回 (hits, total)。

        - terms 非空：MATCH（每个 term 已由调用方构造为合法 MATCH 片段）。
        - terms 为空：纯操作符过滤查询（score=0），供切换器/标签浏览复用。
        """
        params: Dict[str, object] = {"limit": limit}

        if terms:
            # FTS 计数不连接 notes 表（仅对命中 doc 计数，50k 全库命中从 ~100ms → ~3ms），
            # 过滤条件作用在 notes_fts 上；排名子查询先取 top N 再连接 notes 取标题。
            where_fts: List[str] = ["notes_fts MATCH :match"]
            params["match"] = " ".join(terms)
            filter_where, filter_params = self._fts_filter_sql(path_prefix, tag, file_pattern)
            where_fts += filter_where
            params.update(filter_params)
            where_sql = "WHERE " + " AND ".join(where_fts)
            with self._lock:
                c = self.conn
                total = int(
                    c.execute(f"SELECT COUNT(*) FROM notes_fts {where_sql}", params).fetchone()[0]
                )
                select_sql = (
                    "SELECT t.path, n.title, t.score, t.snip FROM ("
                    " SELECT path, -bm25(notes_fts) AS score,"
                    "  snippet(notes_fts, 2, '<mark>', '</mark>', '…', 24) AS snip"
                    f" FROM notes_fts {where_sql}"
                    # 先只按 score 取 top-N：带 path 次序会让 FTS5 退化成全量打分+临时 B 树
                    # （50k 全库命中 120ms → 29ms）；并列名次在外层 150 行里按 path 稳定排序。
                    " ORDER BY score DESC LIMIT :limit"
                    ") t JOIN notes n ON n.path = t.path"
                    " ORDER BY t.score DESC, t.path ASC"
                )
                rows = c.execute(select_sql, params).fetchall()
        else:
            # 纯操作符过滤（无检索词）：按笔记表过滤与排序
            where_n: List[str] = []
            filter_where, filter_params = self._filter_sql(path_prefix, tag, file_pattern)
            where_n += filter_where
            params.update(filter_params)
            where_sql_n = ("WHERE " + " AND ".join(where_n)) if where_n else ""
            with self._lock:
                c = self.conn
                total = int(
                    c.execute(f"SELECT COUNT(*) FROM notes n {where_sql_n}", params).fetchone()[0]
                )
                rows = c.execute(
                    "SELECT n.path, n.title, 0.0 AS score, '' AS snip"
                    f" FROM notes n {where_sql_n}"
                    " ORDER BY n.path ASC LIMIT :limit",
                    params,
                ).fetchall()

        tags_map = self._tags_for_paths([r[0] for r in rows])
        hits = []
        for r in rows:
            path, title, score, snip = r[0], r[1], float(r[2]), cjk_compact(r[3] or "")
            hits.append(
                {
                    "path": path,
                    "title": title,
                    "score": score,
                    "snippet": snip,
                    "tags": tags_map.get(path, []),
                }
            )
        return hits, total

    def body_mentions(self, title: str, exclude_paths: Iterable[str]) -> List[Dict]:
        """在 body 中按标题做短语匹配，返回提及笔记（剔除已链接者与自身）。"""
        phrase = '"' + cjk_space(title).strip() + '"'
        exclude = set(exclude_paths)
        with self._lock:
            rows = self.conn.execute(
                "SELECT f.path, n.title,"
                " snippet(notes_fts, 2, '<mark>', '</mark>', '…', 24) AS snip"
                " FROM notes_fts f JOIN notes n ON n.path = f.path"
                " WHERE notes_fts MATCH :m"
                " ORDER BY bm25(notes_fts) LIMIT 50",
                {"m": f"body:{phrase}"},
            ).fetchall()
        result = []
        for r in rows:
            if r[0] in exclude:
                continue
            result.append(
                {
                    "path": r[0],
                    "title": r[1],
                    "snippet": cjk_compact(r[2] or ""),
                    "line": 0,
                }
            )
        return result

    # ------------------------------------------------------------------ meta
    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._commit()

    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        return row[0] if row else None

    def stamp_index_ready(self) -> None:
        self.set_meta("index_ready_at", str(time.time()))
