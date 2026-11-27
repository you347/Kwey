"""分块向量索引验收：长文尾部召回、chunker 纯函数、按路径幂等、schema 迁移、退化输入。

不依赖真实模型：FakeEmbedder 把同义词映射到固定维度，任何机器都能跑。
sqlite-vec 未安装时，涉及后端的用例自动 skip（chunker / 聚合的纯函数用例仍然跑）。
"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path

import pytest

from app.api import deps
from app.index import sqlite_vec
from app.index.context import build_context
from app.index.sqlite_vec import (
    CHUNK_MAX_CHARS,
    CHUNK_OVERLAP,
    ChunkHit,
    SqliteVecBackend,
    aggregate_chunk_hits,
    chunk_markdown,
    snippet_of,
)

needs_vec = pytest.mark.skipif(not sqlite_vec.available(), reason="sqlite-vec 未安装")


class FakeEmbedder:
    """4 维语义空间：番茄/西红柿 → 第 0 维，内容/填充 → 第 1 维，会议/碰头 → 第 2 维。

    第 1 维让填充正文的 chunk 也非零，避免「零向量不入索引」掩盖分块数量。
    """

    name = "fake"
    dim = 4

    GROUPS = [("番茄", "西红柿"), ("内容", "填充"), ("会议", "碰头")]

    def embed(self, texts):
        out = []
        for text in texts:
            vec = [float(sum(text.count(w) for w in group)) for group in self.GROUPS] + [0.0]
            norm = math.sqrt(sum(v * v for v in vec))
            out.append([v / norm for v in vec] if norm else vec)
        return out

    def embed_query(self, text):
        return self.embed([text])[0]


class FakeEmbedder2(FakeEmbedder):
    """换模型：维度也变，验证 DROP + 重建。"""

    name = "fake2"
    dim = 8

    def embed(self, texts):
        return [base + [0.0] * 4 for base in super().embed(texts)]


FILLER = "这是一段用于填充正文的中性内容，讨论项目管理与时间安排。"


def _long_note() -> str:
    """>6,000 字；只有最后一个章节出现「番茄」（尾部命中回归样本）。"""
    note = "# 长篇笔记\n\n"
    note += "## 概述\n\n" + FILLER * 80 + "\n\n"
    note += "## 细节\n\n" + FILLER * 80 + "\n\n"
    note += "## 附录\n\n" + FILLER * 80 + "最后一小节专门记录番茄工作法。\n"
    return note


LONG_NOTE = _long_note()


# --------------------------------------------------------------------- chunker
class TestChunker:
    def test_heading_split_and_breadcrumb(self):
        text = "# 一级\n\n甲段内容。\n\n## 二级\n\n乙段内容。\n\n### 三级\n\n丙段内容。\n"
        chunks = chunk_markdown(text)
        assert [c.heading for c in chunks] == ["一级", "一级 > 二级", "一级 > 二级 > 三级"]
        assert [c.text for c in chunks] == ["甲段内容。", "乙段内容。", "丙段内容。"]
        # offset 指向原文中该片段的起点，可用切片复核
        for chunk in chunks:
            assert text[chunk.offset : chunk.offset + len(chunk.text)] == chunk.text
        assert [c.ord for c in chunks] == [0, 1, 2]

    def test_heading_level_reset(self):
        text = "# A\n\na\n\n## B\n\nb\n\n# C\n\nc\n"
        assert [c.heading for c in chunk_markdown(text)] == ["A", "A > B", "C"]

    def test_long_section_window_overlap(self):
        body = "".join(f"{i:04d}" for i in range(400))  # 1600 字无空白，便于精确比对
        chunks = chunk_markdown("# 标题\n\n" + body, max_chars=600, overlap=100)
        assert len(chunks) > 1
        assert all(len(c.text) <= 600 for c in chunks)
        for prev, nxt in zip(chunks, chunks[1:]):
            assert nxt.text.startswith(prev.text[-CHUNK_OVERLAP:])
        # 滑窗覆盖到正文末尾，不丢字
        assert chunks[-1].text.endswith(body[-20:])
        assert chunks[0].text.startswith(body[:20])

    def test_deterministic(self):
        assert chunk_markdown(LONG_NOTE) == chunk_markdown(LONG_NOTE)

    def test_no_empty_chunks(self):
        text = "# A\n\n## B\n\n   \n\n# C\n\n正文\n\n## D\n\n\n"
        chunks = chunk_markdown(text)
        assert chunks
        assert all(c.text.strip() for c in chunks)
        assert [c.heading for c in chunks] == ["C"]

    def test_fenced_code_not_heading(self):
        text = "# 标题\n\n```bash\n# 这是注释不是标题\n```\n\n正文。\n"
        chunks = chunk_markdown(text)
        assert len(chunks) == 1 and chunks[0].heading == "标题"
        assert "# 这是注释不是标题" in chunks[0].text

    def test_frontmatter_only_body_is_empty(self):
        assert chunk_markdown("") == []
        assert chunk_markdown("   \n\n\t\n") == []


# --------------------------------------------------------------------- 聚合
class TestAggregation:
    def test_max_plus_corroboration(self):
        hits = [
            ChunkHit("a#0", "a.md", 0, "", 0, "x", 0.8),
            ChunkHit("a#1", "a.md", 1, "", 0, "y", 0.5),
            ChunkHit("b#0", "b.md", 0, "", 0, "z", 0.9),
        ]
        notes = aggregate_chunk_hits(hits, 10)
        by_path = {n.path: n for n in notes}
        assert by_path["a.md"].score == pytest.approx(0.8 + 0.15 * 0.5)
        assert by_path["a.md"].matched == 2
        assert by_path["a.md"].chunk.chunk_id == "a#0"      # 最佳片段
        assert [n.path for n in notes] == ["b.md", "a.md"]  # 0.9 > 0.875

    def test_score_clamped_to_similarity_range(self):
        hits = [ChunkHit(f"a#{i}", "a.md", i, "", 0, "x", 1.0) for i in range(5)]
        note = aggregate_chunk_hits(hits, 1)[0]
        assert note.score == 1.0

    def test_snippet_has_heading(self):
        chunk = ChunkHit("a#0", "a.md", 0, "H1 > H2", 0, "正文  片段", 1.0)
        assert snippet_of(chunk) == "H1 > H2: 正文 片段"
        assert snippet_of(None) == ""


# --------------------------------------------------------------------- 后端
@needs_vec
class TestChunkBackend:
    def test_tail_is_retrievable(self, tmp_path: Path):
        backend = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        assert len(LONG_NOTE) > 6000
        assert LONG_NOTE.index("番茄") > 5000
        backend.upsert("long.md", LONG_NOTE)
        assert backend.count_chunks() > 1

        chunks = backend.query_chunks("西红柿", 5)
        assert chunks and chunks[0].heading == "长篇笔记 > 附录"
        assert chunks[0].offset > 5000
        assert chunks[0].score > 0.0
        assert "番茄" in chunks[0].text

        notes = backend.query("西红柿", 5)
        assert notes[0][0] == "long.md"
        assert notes[0][1] > 0.0

    def test_reindex_idempotent(self, tmp_path: Path):
        backend = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        backend.upsert("long.md", LONG_NOTE)
        first = backend.count_chunks()
        backend.upsert("long.md", LONG_NOTE)
        assert backend.count_chunks() == first      # delete-by-path 先删后插
        assert backend.count() == 1

        backend.upsert("long.md", "# 短\n\n内容。\n")
        assert backend.count_chunks() == 1           # 旧 chunk 全部清掉
        backend.remove("long.md")
        assert backend.count() == 0 and backend.count_chunks() == 0

    def test_path_index_exists(self, tmp_path: Path):
        backend = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        names = {
            row[0]
            for row in backend._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_vec_chunk_ids_path" in names
        backend.close()

    def test_model_change_drops_vectors(self, tmp_path: Path):
        first = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        first.upsert("a.md", "番茄内容")
        assert first.count() == 1
        first.close()

        second = SqliteVecBackend(tmp_path, FakeEmbedder2(), model_key="fake2")
        assert second.count() == 0
        second.upsert("a.md", "番茄内容")
        assert second.count() == 1
        second.close()

    def test_schema_version_mismatch_rebuilds(self, tmp_path: Path):
        first = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        first.upsert("a.md", "番茄")
        first._conn.execute("UPDATE vec_meta SET value='1' WHERE key='schema_version'")
        first._conn.commit()
        first.close()

        second = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        assert second.count() == 0                  # 版本不符 → 自动重建而不是报错
        second.close()

    def test_legacy_whole_note_schema_rebuilds(self, tmp_path: Path):
        """老库（path 主键，无 schema_version）必须无痛重建。"""
        db_path = tmp_path / ".kwey" / sqlite_vec.VECTOR_DB
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        sqlite_vec._load_extension(conn)
        conn.execute("CREATE TABLE vec_meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO vec_meta VALUES ('model', 'fake')")
        conn.execute("CREATE VIRTUAL TABLE vec_items USING vec0(path TEXT PRIMARY KEY, embedding float[4])")
        conn.execute("INSERT INTO vec_items(path, embedding) VALUES ('old.md', '[1,0,0,0]')")
        conn.commit()
        conn.close()

        backend = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        assert backend.count() == 0                 # 旧整篇向量被丢弃
        backend.upsert("a.md", "番茄")
        assert backend.count() == 1
        backend.close()

    def test_degenerate_inputs(self, tmp_path: Path):
        backend = SqliteVecBackend(tmp_path, FakeEmbedder(), model_key="fake")
        backend.upsert("empty.md", "")
        backend.upsert("blank.md", "   \n\n\t")
        assert backend.count() == 0 and backend.count_chunks() == 0
        assert backend.query("", 5) == []
        assert backend.query("番茄", 5) == []
        assert backend.query_chunks("番茄", 0) == []
        backend.close()


# --------------------------------------------------------------------- 端到端
@needs_vec
class TestLongNoteEndToEnd:
    @pytest.fixture()
    def long_client(self, client):
        """注入分块后端并整库重建；长笔记只有尾部含「番茄」。"""
        root = deps.require_vault().paths.root
        (root / "长篇.md").write_text(LONG_NOTE, encoding="utf-8")
        indexer = deps.require_indexer()
        indexer.vector = SqliteVecBackend(root, FakeEmbedder(), model_key="fake")
        indexer.full_scan()
        return client

    def test_hybrid_recalls_tail_only_match(self, long_client):
        fts = long_client.get(
            "/api/search", params={"q": "西红柿", "mode": "fts"}
        ).json()["data"]
        assert fts["total"] == 0                    # 词面上完全没出现

        data = long_client.get(
            "/api/search", params={"q": "西红柿", "mode": "hybrid"}
        ).json()["data"]
        hit = next(h for h in data["hits"] if h["path"] == "长篇.md")
        assert hit["sources"] == ["vector"]
        assert hit["heading"] == "长篇笔记 > 附录"
        assert hit["snippet"].startswith("长篇笔记 > 附录: ")
        assert hit["chunk_offset"] > 5000

    def test_build_context_cites_tail_section(self, long_client):
        vault = deps.require_vault()
        ctx = build_context(vault, "西红柿", max_chars=3000)
        assert "## 长篇笔记 > 附录" in ctx["text"]
        assert "番茄工作法" in ctx["text"]
        source = next(s for s in ctx["sources"] if s["path"] == "长篇.md")
        assert source["heading"] == "长篇笔记 > 附录"

    def test_self_contained_frontmatter_note_has_no_chunks(self, client):
        root = deps.require_vault().paths.root
        (root / "空笔记.md").write_text(
            "---\ntitle: 空笔记\ntags: [占位]\n---\n\n", encoding="utf-8"
        )
        indexer = deps.require_indexer()
        indexer.vector = SqliteVecBackend(root, FakeEmbedder(), model_key="fake")
        indexer.full_scan()
        # FakeEmbedder 下只有「会议记录」有语义分量，其余笔记为零向量
        assert indexer.db.count_notes() == 4
        assert indexer.vector.count() == 1
        before = indexer.vector.count_chunks()
        indexer.reindex_note("空笔记.md")            # 幂等重扫不崩、不产 chunk
        assert indexer.vector.count_chunks() == before
