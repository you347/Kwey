"""批次 B 索引性能优化的回归测试：批量事务、FTS rowid 映射、整库扫描快路径。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.index.database import IndexDatabase, cjk_space
from app.index.indexer import Indexer
from app.index.linkgraph import LinkGraph
from app.index.vector import NullBackend
from app.paths import AppPaths


def _db_with_note(root: Path, name: str = "a.md") -> IndexDatabase:
    db = IndexDatabase(root)
    db.reset()
    db.upsert_note(name, "标题", 1.0, 10)
    return db


def test_batch_defers_commit_until_outer_exit(tmp_path: Path):
    db = _db_with_note(tmp_path)
    other = sqlite3.connect(str(tmp_path / ".kwey" / "index.db"))
    try:
        with db.batch():
            db.upsert_note("b.md", "B", 1.0, 1)
            assert other.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 1
            # 批内显式 flush 立即对外可见；后续写入继续延迟
            db.flush()
            assert other.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 2
            db.upsert_note("c.md", "C", 1.0, 1)
            assert other.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 2
        assert other.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 3
    finally:
        other.close()
        db.close()


def test_batch_rolls_back_on_error(tmp_path: Path):
    db = _db_with_note(tmp_path)
    try:
        with pytest.raises(RuntimeError):
            with db.batch():
                db.upsert_note("rollback.md", "X", 1.0, 1)
                db.upsert_fts("rollback.md", "X", "临时内容", "")
                raise RuntimeError("boom")
        assert db.get_note("rollback.md") is None
        assert db.conn.execute(
            "SELECT COUNT(*) FROM notes_fts WHERE path = 'rollback.md'"
        ).fetchone()[0] == 0
        # 外层事务回滚后连接仍可继续写入
        db.upsert_note("after.md", "A", 1.0, 1)
        assert db.get_note("after.md")["title"] == "A"
    finally:
        db.close()


def test_fts_rowid_mapping_update_and_delete(tmp_path: Path):
    db = _db_with_note(tmp_path)
    try:
        db.upsert_fts("a.md", "标题", "旧内容", "")
        row = db.conn.execute(
            "SELECT rowid FROM fts_rows WHERE path = 'a.md'"
        ).fetchone()
        assert row is not None
        fts_rowid = db.conn.execute(
            "SELECT rowid FROM notes_fts WHERE path = 'a.md'"
        ).fetchone()[0]
        assert int(row[0]) == int(fts_rowid)

        # 更新走 rowid 定位：只留一行新内容
        db.upsert_fts("a.md", "标题", "新内容", "")
        rows = db.conn.execute(
            "SELECT rowid, body FROM notes_fts WHERE path = 'a.md'"
        ).fetchall()
        assert len(rows) == 1
        assert "新 内 容" in rows[0][1] and "旧 内 容" not in rows[0][1]
        assert db.conn.execute(
            "SELECT rowid FROM fts_rows WHERE path = 'a.md'"
        ).fetchone()[0] == rows[0][0]

        # 老库无映射：回退按 path 删除旧行并补齐映射
        db.conn.execute("DELETE FROM fts_rows WHERE path = 'a.md'")
        db.conn.commit()
        db.upsert_fts("a.md", "标题", "回退更新", "")
        rows = db.conn.execute(
            "SELECT rowid, body FROM notes_fts WHERE path = 'a.md'"
        ).fetchall()
        assert len(rows) == 1 and "回 退 更 新" in rows[0][1]
        assert db.conn.execute(
            "SELECT rowid FROM fts_rows WHERE path = 'a.md'"
        ).fetchone()[0] == rows[0][0]

        # remove_note 同时清掉 FTS 行与映射
        db.remove_note("a.md")
        assert db.conn.execute(
            "SELECT COUNT(*) FROM notes_fts WHERE path = 'a.md'"
        ).fetchone()[0] == 0
        assert db.conn.execute(
            "SELECT COUNT(*) FROM fts_rows WHERE path = 'a.md'"
        ).fetchone()[0] == 0
    finally:
        db.close()


def test_full_scan_parallel_read_non_utf8_and_reindex(tmp_path: Path):
    """>=32 篇走并发预读路径；非 UTF-8 只登记文件名；增量更新走 FTS 映射不残留旧行。"""
    root = tmp_path / "vault"
    notes = root / "notes"
    notes.mkdir(parents=True)
    for i in range(40):
        (notes / f"笔记{i:03d}.md").write_text(
            f"# 笔记{i:03d}\n\n正文内容 [[笔记{(i + 1) % 40:03d}]]\n", encoding="utf-8"
        )
    (notes / "bad.md").write_bytes(b"\xff\xfe\x00bad")

    db = IndexDatabase(root)
    lg = LinkGraph()
    indexer = Indexer(AppPaths(root), db, lg, vector=NullBackend())
    try:
        count = indexer.full_scan()
        assert count == 41                       # 含非 UTF-8 文件（与原口径一致）
        assert db.count_notes() == 40
        assert db.get_note("notes/bad.md") is None
        assert "notes/bad.md" in lg.files         # 仅登记文件名供嵌入解析
        assert lg.backlinks("notes/笔记001.md") == {"notes/笔记000.md"}
        assert db.get_meta("index_ready_at")
        assert db.conn.execute("SELECT COUNT(*) FROM fts_rows").fetchone()[0] == 40
        state = IndexDatabase(root)
        try:
            assert state.conn.execute(
                "SELECT COUNT(*) FROM notes_fts WHERE path = 'notes/笔记000.md'"
            ).fetchone()[0] == 1
        finally:
            state.close()

        # 增量更新：同一路径替换，FTS 只保留新正文，映射仍指向有效 rowid
        path = notes / "笔记000.md"
        path.write_text("# 笔记000\n\n更新后独特词甲\n", encoding="utf-8")
        indexer.reindex_note("notes/笔记000.md", broadcast=False)
        body = db.conn.execute(
            "SELECT body FROM notes_fts WHERE path = 'notes/笔记000.md'"
        ).fetchone()[0]
        assert "独 特 词 甲" in body and "正 文 内 容" not in body
        hits, _ = db.search(terms=[f'"{cjk_space("独特词甲").strip()}"'], limit=10)
        assert [h["path"] for h in hits] == ["notes/笔记000.md"]
        mapped = db.conn.execute(
            "SELECT rowid FROM fts_rows WHERE path = 'notes/笔记000.md'"
        ).fetchone()[0]
        actual = db.conn.execute(
            "SELECT rowid FROM notes_fts WHERE path = 'notes/笔记000.md'"
        ).fetchone()[0]
        assert mapped == actual
    finally:
        db.close()


def test_search_path_prefix_range_and_batch_tags(tmp_path: Path):
    """path: 前缀用范围条件（不走大小写不敏感 LIKE）：g1 不误匹配 g10；标签批量取回完整。"""
    db = IndexDatabase(tmp_path)
    try:
        db.reset()
        notes = {
            "notes/g1/a.md": ("笔记A", ["主题/一"]),
            "notes/g1/b.md": ("笔记B", ["主题/二"]),
            "notes/g10/c.md": ("笔记C", ["主题/一"]),
            "notes/g2/d.md": ("笔记D", ["主题/一"]),
        }
        for path, (title, tags) in notes.items():
            db.upsert_note(path, title, 1.0, 1)
            db.replace_tags(path, [(t, "frontmatter") for t in tags])
            db.upsert_fts(path, title, "共同 关键 词", " ".join(tags))
        terms = [f'"{cjk_space("共同").strip()}"']
        hits, total = db.search(terms=terms, path_prefix="notes/g1", limit=10)
        assert [h["path"] for h in hits] == ["notes/g1/a.md", "notes/g1/b.md"]
        assert total == 2
        hits2, total2 = db.search(terms=terms, tag="主题/一", limit=10)
        assert total2 == 3 and {h["path"] for h in hits2} == {
            "notes/g1/a.md", "notes/g10/c.md", "notes/g2/d.md"
        }
        assert all(isinstance(h["tags"], list) and h["tags"] for h in hits2)
        # 组合 path + tag：g1 下只有 a 命中「主题/一」
        hits3, total3 = db.search(terms=terms, path_prefix="notes/g1", tag="主题/一", limit=10)
        assert total3 == 1 and [h["path"] for h in hits3] == ["notes/g1/a.md"]
        # 无检索词（纯操作符）同样走范围过滤
        hits4, total4 = db.search(terms=[], path_prefix="notes/g1", limit=10)
        assert total4 == 2 and {h["path"] for h in hits4} == {"notes/g1/a.md", "notes/g1/b.md"}
        # 边界：g10 前缀（notes/g10）只命中 c.md，不误含 g1
        hits5, _ = db.search(terms=terms, path_prefix="notes/g10", limit=10)
        assert [h["path"] for h in hits5] == ["notes/g10/c.md"]
    finally:
        db.close()
