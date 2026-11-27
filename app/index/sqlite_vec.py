"""sqlite-vec 向量后端：向量与索引同库同机，零外部服务、零模型依赖。

为什么换掉 Chroma：
- chromadb 依赖链重（pydantic 版本冲突、onnxruntime 自带下载），打包 100MB+；
- sqlite-vec 是单文件扩展（~1MB），和 FTS 一样是 SQLite，备份/迁移/删库都简单；
- 500 文档实测 1.46ms 量级，个人知识库规模完全够用。

存储：``<vault>/.kwey/vector.db``（独立于 index.db，避免给主索引连接加载扩展）。
可重建：``Indexer.full_scan`` 会 reset 后重灌，向量永远不是事实源。

v2 起改为**分块索引**：一篇笔记按 Markdown 标题切段、超长段落再滑窗，
一个 chunk 一行向量；检索时先取 chunk 命中，再按笔记聚合（max + 次优加权）。
这样 2,000 字之后的正文不会再被截断丢失（旧实现 ``text[:2000]`` 是最大质量缺陷）。

``vec_items`` 是 vec0 虚拟表，无法建二级索引；因此另建只存 ``(chunk_id, path)``
的普通表 ``vec_chunk_ids`` 并在 ``path`` 上建索引，用于 O(log n) 的按路径删除。
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

logger = logging.getLogger("kwey.sqlitevec")

VECTOR_DB = "vector.db"

# 元数据 schema 版本：结构变化时 +1，旧库自动 DROP 重建（索引只是缓存）
SCHEMA_VERSION = "2"

# 分块参数：600 字 ≈ bge-small 的 512 token 上限内，100 字重叠避免句子被切断
CHUNK_MAX_CHARS = 600
CHUNK_OVERLAP = 100
# 笔记级聚合：取分数最高的 k 个 chunk，第 1 名全额、其余按小权重累加
TOP_K_CHUNKS = 3
CHUNK_CORROBORATION = 0.15
# sqlite-vec 的 k 上限保护
MAX_K = 4096
# embedding 批大小：限制单次推理的显存/内存峰值
EMBED_BATCH = 128

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


class TextChunk(NamedTuple):
    """纯分块结果：ord 为全篇序号，offset 为在输入正文中的字符偏移。"""

    ord: int
    heading: str
    offset: int
    text: str


class ChunkHit(NamedTuple):
    """chunk 级检索命中（未聚合）。"""

    chunk_id: str
    path: str
    ord: int
    heading: str
    offset: int
    text: str
    score: float


class NoteHit(NamedTuple):
    """笔记级聚合命中；chunk 为最佳片段（旧后端回落时为 None）。"""

    path: str
    score: float
    chunk: Optional[ChunkHit]
    matched: int


# ------------------------------------------------------------------ 分块（纯函数）
def _split_sections(text: str) -> List[Tuple[Tuple[str, ...], int, int]]:
    """按 ATX 标题切段 → [(标题面包屑, 正文起点, 正文终点)]；围栏代码块内的 # 不算标题。"""
    sections: List[Tuple[Tuple[str, ...], int, int]] = []
    stack: List[Tuple[int, str]] = []
    pos = 0
    body_start = 0
    in_fence = False
    for line in text.splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(line.rstrip("\r\n"))
        if match is None:
            continue
        # 先用「当前」面包屑收尾上一段，再更新标题栈
        if line_start > body_start:
            sections.append(
                (tuple(title for _level, title in stack), body_start, line_start)
            )
        level = len(match.group(1))
        title = match.group(2).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        body_start = pos
    if len(text) > body_start:
        sections.append((tuple(title for _level, title in stack), body_start, len(text)))
    return sections


def chunk_markdown(
    text: str,
    max_chars: int = CHUNK_MAX_CHARS,
    overlap: int = CHUNK_OVERLAP,
) -> List[TextChunk]:
    """Markdown → 分块列表（确定性、无模型依赖，可单测）。

    - 先按标题切段，标题面包屑形如 ``H1 > H2``；
    - 段正文超过 ``max_chars`` 时按 ``max_chars`` 宽度、``overlap`` 重叠滑窗；
    - 空白 chunk 直接丢弃；``offset`` 是相对输入的字符偏移，分块不含标题行本身。
    """
    text = text or ""
    if not text.strip():
        return []
    max_chars = max(1, int(max_chars))
    step = max(1, max_chars - max(0, int(overlap)))
    chunks: List[TextChunk] = []
    for breadcrumb, start, end in _split_sections(text):
        heading = " > ".join(breadcrumb)
        raw = text[start:end]
        if not raw.strip():
            continue
        lead = len(raw) - len(raw.lstrip())
        base = start + lead
        body = raw.strip()
        cursor = 0
        while cursor < len(body):
            piece = body[cursor : cursor + max_chars]
            if piece.strip():
                inner = len(piece) - len(piece.lstrip())
                chunks.append(
                    TextChunk(
                        ord=len(chunks),
                        heading=heading,
                        offset=base + cursor + inner,
                        text=piece.strip(),
                    )
                )
            if cursor + max_chars >= len(body):
                break
            cursor += step
    return chunks


# ------------------------------------------------------------ 笔记级聚合（纯函数）
def aggregate_chunk_hits(
    hits: Sequence[ChunkHit],
    limit: int,
    top_k: int = TOP_K_CHUNKS,
    corroboration: float = CHUNK_CORROBORATION,
) -> List[NoteHit]:
    """chunk 命中 → 笔记级命中。

    ``score = best + w * Σ(第 2..k 名)``，再夹到 [-1, 1]：
    最佳片段才是「证据本体」，所以取 max 而不是平均——平均会让长笔记因为
    大量无关段落被稀释；次优片段只按小权重（0.15）作佐证加分，
    既让「多处命中」的笔记略占优，又不至于让长文档靠篇幅压过精准短笔记。
    """
    if limit <= 0 or not hits:
        return []
    grouped: Dict[str, List[ChunkHit]] = {}
    for hit in hits:
        grouped.setdefault(hit.path, []).append(hit)
    notes: List[NoteHit] = []
    for path, items in grouped.items():
        items.sort(key=lambda h: (-h.score, h.chunk_id))
        best = items[0]
        extra = sum(h.score for h in items[1:max(1, int(top_k))])
        score = best.score + corroboration * extra
        notes.append(
            NoteHit(
                path=path,
                score=round(max(-1.0, min(1.0, score)), 6),
                chunk=best,
                matched=len(items),
            )
        )
    notes.sort(key=lambda n: (-n.score, n.path))
    return notes[:limit]


def snippet_of(chunk: Optional[ChunkHit], limit: int = 160) -> str:
    """最佳 chunk → 可读片段（带标题面包屑，便于引用定位到章节）。"""
    if chunk is None:
        return ""
    body = re.sub(r"\s+", " ", chunk.text or "").strip()
    if not body:
        return ""
    if chunk.heading:
        return f"{chunk.heading}: {body[:limit]}"
    return body[:limit]


def query_note_hits(
    vector,
    text: str,
    limit: int,
    chunk_limit: Optional[int] = None,
) -> List[NoteHit]:
    """统一取「笔记级」向量命中：分块后端走聚合，旧后端回落 ``query()``。

    任何异常都吞掉返回空列表——检索降级不应影响 FTS 结果。
    """
    if vector is None or limit <= 0:
        return []
    query_chunks = getattr(vector, "query_chunks", None)
    if callable(query_chunks):
        k = chunk_limit if chunk_limit is not None else max(limit * TOP_K_CHUNKS * 2, 64)
        try:
            hits = query_chunks(text, min(MAX_K, int(k)))
        except Exception:  # noqa: BLE001 —— 运行期向量失败本轮降级
            logger.exception("分块向量检索失败（本轮降级）")
            return []
        return aggregate_chunk_hits(hits, limit)
    try:
        pairs = vector.query(text, limit)
    except Exception:  # noqa: BLE001
        logger.exception("向量检索失败（本轮降级）")
        return []
    return [NoteHit(str(path), float(score), None, 1) for path, score in pairs]


def _load_extension(conn: sqlite3.Connection) -> None:
    import sqlite_vec

    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)


def available() -> bool:
    """sqlite-vec 是否可用（装了包且能加载扩展）。"""
    try:
        import sqlite_vec  # noqa: F401
    except ImportError:
        return False
    try:
        conn = sqlite3.connect(":memory:")
        _load_extension(conn)
        conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


class SqliteVecBackend:
    """VectorIndex 的 sqlite-vec 实现（鸭子类型，避免循环 import）。"""

    name = "sqlite-vec"

    def __init__(self, root: Path, embedder, model_key: str = "") -> None:
        self._embedder = embedder
        self._model_key = model_key or getattr(embedder, "model", "") or getattr(embedder, "name", "unknown")
        self.dim = int(getattr(embedder, "dim", 0) or 0)
        if self.dim <= 0:
            # API embedding 的维度要探测一次才知道；本地模型自带 dim
            probe = embedder.embed(["维度探测"])[0]
            self.dim = len(probe)
            try:
                setattr(embedder, "dim", self.dim)
            except Exception:  # noqa: BLE001
                pass
        if self.dim <= 0:
            raise ValueError("embedder 缺少 dim，无法建向量表")
        self._lock = threading.RLock()
        path = Path(root) / ".kwey" / VECTOR_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        _load_extension(self._conn)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._ensure_table()

    # ---------------------------------------------------------------- schema
    def _table_columns(self, name: str) -> set:
        try:
            rows = self._conn.execute(f"PRAGMA table_info({name})").fetchall()
        except sqlite3.Error:
            return set()
        return {str(row[1]) for row in rows}

    def _meta(self, key: str) -> Optional[str]:
        row = self._conn.execute("SELECT value FROM vec_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row and row[0] is not None else None

    def _create_tables(self) -> None:
        c = self._conn
        c.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_items USING vec0("
            f"chunk_id TEXT PRIMARY KEY, "
            f"+path TEXT, +ord INTEGER, +heading TEXT, +offset INTEGER, +text TEXT, "
            f"embedding float[{self.dim}] distance_metric=cosine)"
        )
        # vec0 虚拟表不支持二级索引 → 伴随普通表承接 path 索引（按路径删除用）
        c.execute(
            "CREATE TABLE IF NOT EXISTS vec_chunk_ids ("
            "chunk_id TEXT PRIMARY KEY, path TEXT NOT NULL)"
        )
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_vec_chunk_ids_path ON vec_chunk_ids(path)"
        )

    def _ensure_table(self) -> None:
        with self._lock:
            c = self._conn
            c.execute("CREATE TABLE IF NOT EXISTS vec_meta (key TEXT PRIMARY KEY, value TEXT)")
            model = self._meta("model")
            version = self._meta("schema_version")
            dim = self._meta("dim")
            drop = False
            reason = ""
            if model is not None and model != self._model_key:
                # 换模型 = 向量空间变了，旧向量必须整体丢弃
                drop, reason = True, f"模型变更（{model} → {self._model_key}）"
            elif version is not None and version != SCHEMA_VERSION:
                drop, reason = True, f"schema 版本变更（{version} → {SCHEMA_VERSION}）"
            elif dim is not None and dim != str(self.dim):
                drop, reason = True, f"维度变更（{dim} → {self.dim}）"
            elif version is None:
                columns = self._table_columns("vec_items")
                if columns and "chunk_id" not in columns:
                    # 老库（path 主键）没有 schema_version，按旧结构重建
                    drop, reason = True, "旧版整篇向量结构"
            if not drop and self._table_columns("vec_items"):
                # 半写入/手工损坏：向量行存在但 path 映射缺失 → 以缓存语义重建
                has_items = c.execute("SELECT 1 FROM vec_items LIMIT 1").fetchone()
                has_ids = bool(self._table_columns("vec_chunk_ids")) and c.execute(
                    "SELECT 1 FROM vec_chunk_ids LIMIT 1"
                ).fetchone()
                if has_items and not has_ids:
                    drop, reason = True, "chunk 元数据缺失"
            if drop:
                c.execute("DROP TABLE IF EXISTS vec_items")
                c.execute("DROP TABLE IF EXISTS vec_chunk_ids")
                logger.info("向量表重建：%s", reason)
            self._create_tables()
            for key, value in (
                ("model", self._model_key),
                ("dim", str(self.dim)),
                ("schema_version", SCHEMA_VERSION),
            ):
                c.execute(
                    "INSERT INTO vec_meta(key, value) VALUES (?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
            c.commit()

    # ---------------------------------------------------------------- write
    def _embed_docs(self, texts: Sequence[str]) -> List[List[float]]:
        return self._embedder.embed(list(texts))

    def _embed_batched(self, texts: Sequence[str]) -> List[List[float]]:
        """分块后按批推理，避免一次塞几千段进模型。"""
        out: List[List[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            out.extend(self._embed_docs(texts[start : start + EMBED_BATCH]))
        return out

    @staticmethod
    def _is_zero(vector: Sequence[float]) -> bool:
        return not any(abs(float(v)) > 1e-9 for v in vector)

    @staticmethod
    def _embed_input(chunk: TextChunk) -> str:
        # 面包屑参与编码：同名小节也能被「所属章节」的语义带出来
        return f"{chunk.heading}\n{chunk.text}" if chunk.heading else chunk.text

    @staticmethod
    def _payload(vector: Sequence[float]) -> str:
        return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"

    def _delete_path_locked(self, path: str) -> None:
        c = self._conn
        ids = [row[0] for row in c.execute(
            "SELECT chunk_id FROM vec_chunk_ids WHERE path=?", (path,)
        )]
        if ids:
            # sqlite-vec 没有 INSERT OR REPLACE，且按主键删除才走索引
            c.executemany("DELETE FROM vec_items WHERE chunk_id=?", [(i,) for i in ids])
            c.executemany("DELETE FROM vec_chunk_ids WHERE chunk_id=?", [(i,) for i in ids])

    def _insert_locked(
        self, path: str, chunks: Sequence[TextChunk], vectors: Sequence[Sequence[float]]
    ) -> None:
        rows: List[Tuple[str, str, int, str, int, str, str]] = []
        ids: List[Tuple[str, str]] = []
        for chunk, vector in zip(chunks, vectors):
            if self._is_zero(vector):
                # 零向量在余弦距离下是未定义（distance=NULL），宁可不入索引
                continue
            chunk_id = f"{path}#{chunk.ord}"
            rows.append(
                (
                    chunk_id,
                    path,
                    int(chunk.ord),
                    chunk.heading,
                    int(chunk.offset),
                    chunk.text,
                    self._payload(vector),
                )
            )
            ids.append((chunk_id, path))
        if not rows:
            return
        self._conn.executemany(
            "INSERT INTO vec_items"
            "(chunk_id, path, ord, heading, offset, text, embedding)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        self._conn.executemany(
            "INSERT INTO vec_chunk_ids(chunk_id, path) VALUES (?, ?)", ids
        )

    def upsert_chunks(self, path: str, chunks: Sequence[TextChunk]) -> None:
        """整篇替换：先按 path 删旧 chunk，再批量写入新 chunk。"""
        chunks = list(chunks)
        vectors = self._embed_batched([self._embed_input(c) for c in chunks]) if chunks else []
        with self._lock:
            self._delete_path_locked(path)
            self._insert_locked(path, chunks, vectors)
            self._conn.commit()

    def upsert(self, path: str, text: str) -> None:
        """向后兼容入口：text 整篇切块后写入（不再截断 2,000 字）。"""
        self.upsert_chunks(path, chunk_markdown(text or ""))

    def upsert_many(self, items: Sequence[Tuple[str, str]]) -> None:
        """批量写入（重建索引时减少 commit 次数）：所有文本一次性分批编码。"""
        if not items:
            return
        plans: List[Tuple[str, List[TextChunk]]] = []
        docs: List[str] = []
        for path, text in items:
            chunks = chunk_markdown(text or "")
            plans.append((path, chunks))
            docs.extend(self._embed_input(c) for c in chunks)
        vectors = self._embed_batched(docs) if docs else []
        cursor = 0
        with self._lock:
            for path, chunks in plans:
                self._delete_path_locked(path)
                if chunks:
                    piece = vectors[cursor : cursor + len(chunks)]
                    cursor += len(chunks)
                    self._insert_locked(path, chunks, piece)
            self._conn.commit()

    def remove(self, path: str) -> None:
        with self._lock:
            self._delete_path_locked(path)
            self._conn.commit()

    def reset(self) -> None:
        with self._lock:
            c = self._conn
            c.execute("DROP TABLE IF EXISTS vec_items")
            c.execute("DROP TABLE IF EXISTS vec_chunk_ids")
            c.commit()
            self._create_tables()

    # ---------------------------------------------------------------- read
    def query_chunks(self, text: str, limit: int) -> List[ChunkHit]:
        """chunk 级 KNN：返回按相似度降序的原始片段命中。"""
        text = (text or "").strip()
        if limit <= 0 or not text:
            return []
        embed_query = getattr(self._embedder, "embed_query", None)
        vector = embed_query(text) if callable(embed_query) else self._embed_docs([text])[0]
        payload = self._payload(vector)
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT chunk_id, path, ord, heading, offset, text, distance"
                    " FROM vec_items WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                    (payload, min(MAX_K, int(limit))),
                ).fetchall()
            except sqlite3.Error:
                logger.exception("sqlite-vec 查询失败")
                return []
        # cosine distance → similarity；NULL（零向量）直接丢弃
        return [
            ChunkHit(
                chunk_id=str(chunk_id),
                path=str(path),
                ord=int(ord_ or 0),
                heading=str(heading or ""),
                offset=int(offset or 0),
                text=str(body or ""),
                score=round(1.0 - float(distance), 6),
            )
            for chunk_id, path, ord_, heading, offset, body, distance in rows
            if distance is not None
        ]

    def query(self, text: str, limit: int) -> List[Tuple[str, float]]:
        """笔记级检索（兼容旧接口）：chunk 命中按笔记聚合后取 top-limit。"""
        if limit <= 0:
            return []
        hits = self.query_chunks(text, min(MAX_K, max(limit * TOP_K_CHUNKS * 2, 64)))
        return [(note.path, note.score) for note in aggregate_chunk_hits(hits, limit)]

    def count(self) -> int:
        """已索引的笔记数（按 path 去重；/api/vector/status 的「篇」口径）。"""
        with self._lock:
            try:
                return int(
                    self._conn.execute("SELECT COUNT(DISTINCT path) FROM vec_chunk_ids").fetchone()[0]
                )
            except sqlite3.Error:
                return 0

    def count_chunks(self) -> int:
        """已索引的 chunk 数（诊断/测试用；verify 幂等性）。"""
        with self._lock:
            try:
                return int(self._conn.execute("SELECT COUNT(*) FROM vec_chunk_ids").fetchone()[0])
            except sqlite3.Error:
                return 0

    @property
    def available(self) -> bool:
        return True

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ---------------------------------------------------------------- test helper
    @staticmethod
    def cosine(a: Sequence[float], b: Sequence[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0
