"""索引器：全量扫描 + 单文件增量索引（notes / links / tags / fts / 向量同步更新 + 内存图同步）。"""

from __future__ import annotations

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator, List, Optional, Sequence, Tuple

from app.config import AppSettings
from app.index.database import IndexDatabase
from app.index.linkgraph import LinkGraph
from app.index.vector import VectorIndex, build_vector_index
from app.parser import frontmatter as fm_mod
from app.parser.tags import extract_inline_tags, normalize_fm_tags
from app.parser.wikilink import extract_wikilinks, split_anchor
from app.paths import IGNORED_DIRS, AppPaths, is_ignored, normalize_rel
from app.viewers.extract import IMAGE_EXTS, SUPPORTED_EXTS, extract_text

logger = logging.getLogger("kwey.indexer")

MARKDOWN_EXTS = {".md", ".markdown"}
NOTE_EXTS = MARKDOWN_EXTS
# 整库重建的并发预读：Windows 上每个新文件的首次打开会被实时防护等过滤驱动拖慢
# （本机实测单线程 ~6ms/文件，预读线程池 ~0.7ms/文件），只并发读盘，解析/写库仍在主线程串行。
NOTE_READ_WORKERS = 8
NOTE_READ_BATCH = 256
# 可抽文本的附件格式（图片没有文本，跳过抽取）
ATTACHMENT_TEXT_EXTS = SUPPORTED_EXTS - IMAGE_EXTS
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENT_INDEX_CHARS = 200_000

_EXCERPT_STRIP = re.compile(r"(^|\s)#{1,6}\s+|[*_`>]+|!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")


def _excerpt(body: str, limit: int = 180) -> str:
    """正文前 limit 字摘要（去 markdown 噪声、压空白）。供卡片视图/列表预览。"""
    text = _EXCERPT_STRIP.sub(lambda m: m.group(2) or " ", body or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


class Indexer:
    """索引层门面。任何写盘后的索引更新都必须经这里（VaultService / Watcher 调用）。"""

    def __init__(
        self,
        paths: AppPaths,
        db: IndexDatabase,
        linkgraph: LinkGraph,
        vector: Optional[VectorIndex] = None,
    ) -> None:
        self.paths = paths
        self.db = db
        self.linkgraph = linkgraph
        if vector is None:
            cfg = AppSettings(paths.root).load().get("vector") or {}
            vector = build_vector_index(paths.root, cfg)
        self.vector = vector

    # ------------------------------------------------------------------ walk
    def _walk_vault_files(self, root: Path) -> Iterator[Tuple[Path, str]]:
        """确定性遍历 vault 内文件 → (绝对路径, 相对路径)。

        直接用 os.walk 与 relative_to 构造相对路径，省去每个文件一次
        Path.resolve()/realpath（Windows 上每次都要走 _getfinalpathname，大库
        全量扫描/重开占比明显）。忽略目录在进入前剪枝；符号链接（文件/目录）
        不跟随，链接文件回退到 paths 的解析校验（越界目标跳过），与 API 防护一致。
        """
        is_link = os.path.islink
        is_junction = getattr(os.path, "isjunction", lambda _p: False)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in IGNORED_DIRS
                and not is_link(base / d)
                and not is_junction(base / d)
            )
            for name in sorted(filenames):
                abs_path = base / name
                if is_link(abs_path) or is_junction(abs_path):
                    try:
                        rel = self.paths.to_rel(abs_path)
                    except Exception:  # noqa: BLE001 —— 越界链接跳过
                        continue
                    if is_ignored(rel):
                        continue
                    target = self.paths.to_abs(rel)
                    try:
                        if target.is_file():
                            yield target, rel
                    except OSError:
                        continue
                    continue
                rel = abs_path.relative_to(root).as_posix()
                if is_ignored(rel):
                    continue
                yield abs_path, rel

    # ------------------------------------------------------------------ full
    @staticmethod
    def _read_note_text(abs_path: Path) -> Tuple[str, Optional[str]]:
        """并发预读线程只做读盘+解码 → (status, text)；status: ok / non_utf8 / error。"""
        try:
            return "ok", abs_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return "non_utf8", None
        except OSError:
            return "error", None

    def _index_scanned_notes(
        self, chunk: Sequence[Tuple[Path, str]], results: Sequence[Tuple[str, Optional[str]]]
    ) -> None:
        """把一批预读结果串行写入索引（解析/DB 写仍在主线程保持确定性）。"""
        for (abs_path, rel), (status, text) in zip(chunk, results):
            if status == "non_utf8":
                logger.warning("跳过非 UTF-8 文件: %s", rel)
                self.linkgraph.upsert_file(rel)
                continue
            if status != "ok" or text is None:
                # 读盘失败（并发删除/占用）：走原路径重新检查，文件没了会被移除
                self.reindex_note(rel, broadcast=False, abs_path=abs_path, collect_changes=False)
                continue
            self.reindex_note(
                rel, broadcast=False, abs_path=abs_path, collect_changes=False, text=text
            )

    def full_scan(self) -> int:
        """全量扫描建索引；返回笔记数。完成后调 stamp_index_ready。"""
        root = self.paths.ensure_root()
        self.db.reset()
        self.linkgraph.clear()
        try:
            self.vector.reset()
        except Exception:  # noqa: BLE001 —— 向量是增强能力，失败不阻断整库重建
            logger.exception("向量索引重置失败（跳过，FTS 索引不受影响）")
        entries = list(self._walk_vault_files(root))
        notes = [(ap, rel) for ap, rel in entries if ap.suffix.lower() in NOTE_EXTS]
        others = [(ap, rel) for ap, rel in entries if ap.suffix.lower() not in NOTE_EXTS]
        count = len(notes)
        # 整库重建按批合并事务（每批一次 commit，控制 WAL 体积与锁开销）；中途失败
        # 最外层回滚（reset 已提交，下次打开重新扫描），不会使用半批索引（无 ready 标记）。
        with self.db.batch():
            if len(notes) >= 32:
                with ThreadPoolExecutor(
                    max_workers=NOTE_READ_WORKERS, thread_name_prefix="kwey-index-read"
                ) as pool:
                    for start in range(0, len(notes), NOTE_READ_BATCH):
                        chunk = notes[start : start + NOTE_READ_BATCH]
                        results = list(pool.map(self._read_note_text, [ap for ap, _ in chunk]))
                        self._index_scanned_notes(chunk, results)
                        self.db.flush()
            else:
                for start in range(0, len(notes), NOTE_READ_BATCH):
                    chunk = notes[start : start + NOTE_READ_BATCH]
                    results = [self._read_note_text(abs_path) for abs_path, _ in chunk]
                    self._index_scanned_notes(chunk, results)
                    self.db.flush()
            for abs_path, rel in others:
                # 附件等非笔记文件登记进图，并抽取纯文本进独立附件索引
                self.reindex_attachment(rel, abs_path=abs_path)
            # 全部 basename 就绪后，复活未解析链接
            self.revive_all_unresolved()
            self.db.stamp_index_ready()
            self.db.flush()
        return count

    # ------------------------------------------------------------------ restore
    def restore_graph(self) -> None:
        """从现有索引恢复内存 LinkGraph（不重扫、不 OCR）。

        快速打开已有索引时调用。若跳过 full_scan 却不恢复图，所有 wikilink
        解析、反链与图谱都会失效（表现为“目标不存在”，即便文件就在库里）。
        笔记取索引记录，附件按磁盘登记（只遍历文件名，不抽取文本）。

        大库重开快路径：笔记/链接从索引批量装载；目录遍历只用字符串拼接与
        后缀判断（跳过所有 .md，不构造 Path/不做 relative_to），仅少数链接文件
        回退带解析校验的转换。
        """
        root = self.paths.ensure_root()
        self.linkgraph.load_note_paths(self.db.all_note_paths())
        files: List[str] = []
        is_link = os.path.islink
        is_junction = getattr(os.path, "isjunction", lambda _p: False)
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            dirnames[:] = [
                d for d in dirnames
                if d not in IGNORED_DIRS
                and not is_link(base / d)
                and not is_junction(base / d)
            ]
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            prefix = "" if rel_dir == "." else rel_dir + "/"
            for name in filenames:
                lower = name.lower()
                if lower.endswith(".md") or lower.endswith(".markdown"):
                    continue
                abs_path = base / name
                if is_link(abs_path) or is_junction(abs_path):
                    try:
                        rel = self.paths.to_rel(abs_path)
                    except Exception:  # noqa: BLE001 —— 越界链接跳过
                        continue
                    if is_ignored(rel):
                        continue
                    files.append(rel)
                    continue
                rel = prefix + name
                if is_ignored(rel):
                    continue
                files.append(rel)
        self.linkgraph.load_file_paths(files)
        self.linkgraph.rebuild_pairs(self.db.all_link_pairs())

    # ------------------------------------------------------------------ single
    def reindex_attachment(self, rel: str, abs_path: Optional[Path] = None) -> None:
        """非笔记附件的增量索引：登记文件名 + 抽取纯文本进 attachments_fts。

        附件索引与笔记索引完全隔离（无标签/双链语义）；抽取失败只记日志。
        """
        rel = normalize_rel(rel)
        if is_ignored(rel):
            return
        self.linkgraph.upsert_file(rel)
        if abs_path is None:
            abs_path = self.paths.to_abs(rel)
        ext = abs_path.suffix.lower()
        if ext not in ATTACHMENT_TEXT_EXTS or not abs_path.is_file():
            return
        try:
            stat = abs_path.stat()
        except OSError:
            self.db.remove_attachment_fts(rel)
            self.db.remove_attachment_status(rel)
            return

        def mark(state: str, detail: str = "") -> None:
            self.db.set_attachment_status(rel, state, detail, stat.st_mtime, stat.st_size)

        if stat.st_size > MAX_ATTACHMENT_BYTES:
            self.db.remove_attachment_fts(rel)
            mark("too_large", f"文件 {stat.st_size} 字节，超过 20MB 索引上限")
            return
        if ext == ".doc":
            # .doc 必须先经 LibreOffice 转 docx；缺转换器时不做无效尝试
            from app.viewers.render import find_soffice

            if find_soffice() is None:
                self.db.remove_attachment_fts(rel)
                mark("missing_converter", "未检测到 LibreOffice/soffice，无法转换 .doc")
                return
        try:
            text = extract_text(abs_path, self.paths.ensure_root() / ".kwey" / "previews")
        except Exception:  # noqa: BLE001 —— 坏文件不阻断整体索引
            logger.warning("附件文本抽取失败（跳过）: %s", rel, exc_info=True)
            self.db.remove_attachment_fts(rel)
            mark("failed", "文本抽取失败")
            return
        text = (text or "").strip()
        if not text:
            self.db.remove_attachment_fts(rel)
            mark("empty", "未能抽取到文本")
            return
        if len(text) > MAX_ATTACHMENT_INDEX_CHARS:
            self.db.upsert_attachment_fts(
                rel, abs_path.name, text[:MAX_ATTACHMENT_INDEX_CHARS]
            )
            mark("truncated", f"原文 {len(text)} 字，仅索引前 {MAX_ATTACHMENT_INDEX_CHARS} 字")
            return
        self.db.upsert_attachment_fts(rel, abs_path.name, text)
        mark("indexed", "")

    def reindex_note(
        self,
        rel: str,
        broadcast: bool = True,
        *,
        abs_path: Optional[Path] = None,
        collect_changes: bool = True,
        text: Optional[str] = None,
    ) -> bool:
        """单文件增量索引。返回链接关系是否发生变化（links_changed 判定）。

        文件不存在时等价于 remove_note 并返回 False。
        abs_path 由整库扫描传入（walk 已保证路径在库内），省一次 resolve；
        collect_changes=False 时跳过旧链接查询并走 FTS 仅插入快路径（整库重建刚
        reset、返回值无人使用）；text 为整库扫描已并发预读的原文。
        """
        rel = normalize_rel(rel)
        if is_ignored(rel):
            return False
        if abs_path is None:
            abs_path = self.paths.to_abs(rel)
        if not abs_path.is_file():
            self.remove_note(rel)
            return False

        if text is not None:
            raw = text
        else:
            try:
                raw = abs_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                # 非 UTF-8 文件：不进笔记索引，只登记文件名供嵌入解析
                logger.warning("跳过非 UTF-8 文件: %s", rel)
                self.linkgraph.upsert_file(rel)
                return False
        try:
            fm, body = fm_mod.parse_frontmatter(raw)
        except Exception:  # noqa: BLE001 —— 单篇笔记解析异常不阻断整库索引
            logger.exception("笔记索引失败（跳过）: %s", rel)
            return False
        stat = abs_path.stat()

        if abs_path.suffix.lower() in NOTE_EXTS:
            old_links = (
                {(r["target"], r["target_path"], r["kind"]) for r in self.db.links_for(rel)}
                if collect_changes else set()
            )
            rows, _ = self._parse_links(rel, body)
            new_links = {(t, tp, k) for (t, tp, k, _ln) in rows}

            title = str(fm.get("title") or "").strip() or rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            # 单篇写入的 5 条 SQL 合并为一次提交；整库重建时外层 batch 再合并全部笔记
            with self.db.batch():
                self.db.upsert_note(
                    path=rel,
                    title=title,
                    mtime=stat.st_mtime,
                    size=stat.st_size,
                    created=fm.get("created") if isinstance(fm.get("created"), str) else None,
                    updated=fm.get("updated") if isinstance(fm.get("updated"), str) else None,
                    excerpt=_excerpt(body),
                )
                self.db.upsert_props(rel, fm)
                self.db.replace_links(rel, rows)
                self.db.replace_tags(rel, self._parse_tags(fm, body))
                self.db.upsert_fts(
                    rel, title, body, " ".join(self._all_tags(fm, body)),
                    replace=collect_changes,
                )
            self.linkgraph.upsert_note(rel)
            # 出链刚写入 DB，直接用手里的 rows 同步内存图，省一次 links_for 查询
            self.linkgraph.apply(rel, [{"target_path": tp} for (_t, tp, _k, _ln) in rows])
            try:
                # 只送 frontmatter 之后的正文：分块偏移与 vault.read_note()["content"]
                # 对齐，检索命中后才能按 offset 回取片段；标题仍由 FTS/title 字段承载，
                # 只有 frontmatter 的笔记因此零 chunk（不产生噪声向量）。
                self.vector.upsert(rel, body)
            except Exception:  # noqa: BLE001
                logger.exception("向量索引写入失败（跳过）: %s", rel)
            return old_links != new_links

        # 非笔记文件：登记进图 + 更新附件全文索引
        self.reindex_attachment(rel, abs_path=abs_path)
        return False

    def remove_note(self, rel: str, break_links: bool = False) -> None:
        """从索引与内存图移除（磁盘文件由调用方处理）。

        break_links=True 时把指向该笔记的链接置为断链（真实删除场景）；
        改名/移动场景传 False（重写器依赖既有 target_path 定位引用方）。
        """
        rel = normalize_rel(rel)
        self.db.remove_note(rel)
        self.db.remove_attachment_fts(rel)
        self.db.remove_attachment_status(rel)
        if break_links:
            self.db.break_links_to(rel)
        self.linkgraph.remove(rel)
        self.linkgraph.remove_entry(rel)
        try:
            self.vector.remove(rel)
        except Exception:  # noqa: BLE001
            logger.exception("向量索引移除失败（跳过）: %s", rel)

    def remove_file_entry(self, rel: str) -> None:
        """非笔记文件移除（附件删除）：同步清掉附件索引。"""
        rel = normalize_rel(rel)
        self.linkgraph.remove_entry(rel)
        self.db.remove_attachment_fts(rel)
        self.db.remove_attachment_status(rel)

    # ------------------------------------------------------------------ revive
    def revive_all_unresolved(self) -> int:
        """整库扫描后复活全部未解析链接（按 basename 二次解析）。"""
        revived = 0
        with self.db.batch():
            for row in self.db.unresolved_links():
                if self._try_revive(row):
                    revived += 1
        return revived

    def revive_for(self, target_rel: str) -> int:
        """目标笔记创建/改名后，复活指向它的未解析链接（target_path IS NULL 且
        解析结果等于新路径），并同步内存图。返回复活条数。"""
        target_rel = normalize_rel(target_rel)
        revived = 0
        for row in self.db.unresolved_links():
            resolved = self.linkgraph.resolve(row["target"], row["source_path"])
            if resolved == target_rel:
                if self._try_revive(row):
                    revived += 1
        return revived

    def _try_revive(self, row: dict) -> bool:
        resolved = self.linkgraph.resolve(row["target"], row["source_path"])
        if resolved is None:
            return False
        self.db.update_link_resolution(row["source_path"], row["target"], resolved)
        # 同步内存图：重放该源笔记的出链
        self.linkgraph.apply(row["source_path"], self.db.links_for(row["source_path"]))
        return True

    # ------------------------------------------------------------------ parse
    def _parse_links(self, source_rel: str, body: str) -> Tuple[List[Tuple[str, Optional[str], str, int]], List[dict]]:
        """解析正文 wikilink → [(target, target_path|None, kind, line)]。"""
        rows: List[Tuple[str, Optional[str], str, int]] = []
        seen = set()
        for ref in extract_wikilinks(body):
            target_only, _anchor = split_anchor(ref.target)
            resolved = self.linkgraph.resolve(target_only, source_rel)
            key = (ref.target, resolved, ref.kind, ref.line)
            if key in seen:
                continue
            seen.add(key)
            rows.append((ref.target, resolved, ref.kind, ref.line))
        return rows, []

    def _parse_tags(self, fm: dict, body: str) -> List[Tuple[str, str]]:
        """frontmatter tags 与行内标签合并。"""
        rows: List[Tuple[str, str]] = []
        for tag in normalize_fm_tags(fm.get("tags")):
            rows.append((tag, "frontmatter"))
        for tag in extract_inline_tags(body):
            rows.append((tag, "inline"))
        # 去重（同名标签以 inline 优先级让位——同 note_path+tag+source 主键）
        seen = set()
        result = []
        for tag, source in rows:
            key = (tag, source)
            if key not in seen:
                seen.add(key)
                result.append((tag, source))
        return result

    def _all_tags(self, fm: dict, body: str) -> List[str]:
        tags = normalize_fm_tags(fm.get("tags")) + extract_inline_tags(body)
        return list(dict.fromkeys(tags))

    # ------------------------------------------------------------------ stats
    def file_mtime(self, rel: str) -> Optional[float]:
        abs_path = self.paths.to_abs(rel)
        if not abs_path.is_file():
            return None
        return abs_path.stat().st_mtime
