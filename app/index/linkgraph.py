"""内存链接图：邻接表、反向链接、wikilink 解析、basename 索引。

解析优先级（ARCHITECTURE.md §3.2）：
1. 精确相对路径（target 原样 / 补 .md，相对 vault 根）
2. 相对源笔记所在目录（补 .md）
3. basename 全局匹配（大小写不敏感，Windows 语义；优先 md 笔记，其次附件等文件）
4. 未解析（None）
"""

from __future__ import annotations

import threading
from typing import Dict, Iterable, Optional, Set, Tuple

from app.paths import normalize_rel


class LinkGraph:
    """进程内单例，由 Indexer 在全量/增量索引时同步维护。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # path → basename（不含 .md）；notes 与其他文件（附件）分表，解析时优先笔记
        self.notes: Dict[str, str] = {}
        self.files: Dict[str, str] = {}
        self.out_links: Dict[str, Set[str]] = {}
        self.in_links: Dict[str, Set[str]] = {}
        self.by_basename: Dict[str, Set[str]] = {}       # lower(basename) → md 路径集合
        self.file_by_basename: Dict[str, Set[str]] = {}  # lower(basename) → 非笔记文件路径集合

    # ------------------------------------------------------------------ registry
    def clear(self) -> None:
        """整库重建前清空内存图（含基名索引），避免残留已删除笔记。"""
        with self._lock:
            self.notes.clear()
            self.files.clear()
            self.out_links.clear()
            self.in_links.clear()
            self.by_basename.clear()
            self.file_by_basename.clear()

    @staticmethod
    def _note_key(path: str) -> str:
        """笔记的 basename 索引键（去掉 .md、小写）。由路径直接算出，O(1)。"""
        base = path.rsplit("/", 1)[-1]
        if base.lower().endswith(".md"):
            base = base[:-3]
        return base.lower()

    @staticmethod
    def _file_key(path: str) -> str:
        return path.rsplit("/", 1)[-1].lower()

    @staticmethod
    def _discard_from(table: Dict[str, Set[str]], key: str, path: str) -> None:
        bucket = table.get(key)
        if bucket is not None:
            bucket.discard(path)
            if not bucket:
                del table[key]

    def upsert_note(self, path: str) -> None:
        path = normalize_rel(path)
        basename = path.rsplit("/", 1)[-1]
        if basename.lower().endswith(".md"):
            basename = basename[: -len(".md")]
        with self._lock:
            self._discard_from(self.by_basename, self._note_key(path), path)
            self._discard_from(self.file_by_basename, self._file_key(path), path)
            self.notes[path] = basename
            self.by_basename.setdefault(basename.lower(), set()).add(path)
            self.files.pop(path, None)

    def upsert_file(self, path: str) -> None:
        """登记非笔记文件（附件等），供嵌入 ![[图.png]] 按文件名全局解析。"""
        path = normalize_rel(path)
        basename = path.rsplit("/", 1)[-1]
        with self._lock:
            self._discard_from(self.file_by_basename, self._file_key(path), path)
            self._discard_from(self.by_basename, self._note_key(path), path)
            self.files[path] = basename
            self.file_by_basename.setdefault(basename.lower(), set()).add(path)
            self.notes.pop(path, None)

    def remove_entry(self, path: str) -> None:
        """从 notes/files 登记表移除（不影响链接图，链接走 remove）。"""
        path = normalize_rel(path)
        with self._lock:
            self.notes.pop(path, None)
            self.files.pop(path, None)
            self._discard_from(self.by_basename, self._note_key(path), path)
            self._discard_from(self.file_by_basename, self._file_key(path), path)

    # ------------------------------------------------------------------ resolve
    @staticmethod
    def _candidates(target: str) -> list:
        t = normalize_rel(target).lstrip("./")
        if not t:
            return []
        if t.lower().endswith(".md"):
            return [t, t[:-3]]
        return [t, t + ".md"]

    def resolve(self, target: str, source_path: Optional[str] = None) -> Optional[str]:
        """wikilink 目标 → vault 相对路径；未解析返回 None。"""
        cands = self._candidates(target)
        if not cands:
            return None
        with self._lock:
            # 1) 精确相对路径（vault 根）
            for c in cands:
                if c in self.notes or c in self.files:
                    return c
            # 2) 相对源笔记所在目录
            if source_path and "/" in source_path:
                src_dir = source_path.rsplit("/", 1)[0]
                for c in cands:
                    joined = f"{src_dir}/{c}"
                    if joined in self.notes or joined in self.files:
                        return joined
            # 3) basename 全局匹配（大小写不敏感），优先笔记
            base = cands[0].rsplit("/", 1)[-1].lower()
            if base.lower().endswith(".md"):
                base = base[:-3]
            note_hits = self.by_basename.get(base)
            if note_hits:
                return sorted(note_hits)[0]
            file_hits = self.file_by_basename.get(base)
            if file_hits:
                return sorted(file_hits)[0]
        return None

    def load_note_paths(self, paths: Iterable[str]) -> None:
        """整库恢复时批量装载笔记登记表（一次构造，避免逐篇 upsert 的锁与清理开销）。"""
        notes: Dict[str, str] = {}
        by_basename: Dict[str, Set[str]] = {}
        for raw_path in paths:
            path = normalize_rel(raw_path)
            base = path.rsplit("/", 1)[-1]
            if base.lower().endswith(".md"):
                base = base[:-3]
            notes[path] = base
            by_basename.setdefault(base.lower(), set()).add(path)
        with self._lock:
            self.notes = notes
            self.by_basename = by_basename

    def load_file_paths(self, paths: Iterable[str]) -> None:
        """整库恢复时批量装载附件登记表；与笔记路径重叠的条目跳过（笔记优先）。"""
        with self._lock:
            note_paths = self.notes
        files: Dict[str, str] = {}
        by_basename: Dict[str, Set[str]] = {}
        for raw_path in paths:
            path = normalize_rel(raw_path)
            if path in note_paths:
                continue
            base = path.rsplit("/", 1)[-1]
            files[path] = base
            by_basename.setdefault(base.lower(), set()).add(path)
        with self._lock:
            self.files = files
            self.file_by_basename = by_basename

    def rebuild_pairs(self, pairs: Iterable[Tuple[str, str]]) -> None:
        """按 (source_path, target_path) 对整库重建邻接表（路径已在索引层归一化）。"""
        out_links: Dict[str, Set[str]] = {}
        in_links: Dict[str, Set[str]] = {}
        for src, target in pairs:
            if not target:
                continue
            out_links.setdefault(src, set()).add(target)
        for src, targets in out_links.items():
            for target in targets:
                in_links.setdefault(target, set()).add(src)
        with self._lock:
            self.out_links = out_links
            self.in_links = in_links

    # ------------------------------------------------------------------ graph
    def apply(self, path: str, rows: Iterable[dict]) -> None:
        """同步某笔记的出链（rows: links 表行 dict，target_path 可为 None）。"""
        path = normalize_rel(path)
        new_out: Set[str] = set()
        for row in rows:
            tp = row.get("target_path")
            if tp:
                new_out.add(normalize_rel(tp))
        with self._lock:
            old_out = self.out_links.pop(path, set())
            for target in old_out:
                targets = self.in_links.get(target)
                if targets is not None:
                    targets.discard(path)
                    if not targets:
                        del self.in_links[target]
            self.out_links[path] = new_out
            for target in new_out:
                self.in_links.setdefault(target, set()).add(path)

    def remove(self, path: str) -> None:
        """笔记删除/改名时移除其全部链接关系。"""
        path = normalize_rel(path)
        with self._lock:
            old_out = self.out_links.pop(path, set())
            for target in old_out:
                targets = self.in_links.get(target)
                if targets is not None:
                    targets.discard(path)
                    if not targets:
                        del self.in_links[target]
            # 作为目标被引用的关系也清掉
            for sources in self.in_links.values():
                sources.discard(path)
            self.in_links.pop(path, None)

    def rebuild(self, rows: Iterable[dict]) -> None:
        """整库重建：按 links 表全量灌入（先按源笔记归并，避免逐行锁/集合操作）。"""
        grouped: Dict[str, Set[str]] = {}
        for row in rows:
            tp = row.get("target_path")
            if not tp:
                continue
            src = normalize_rel(row["source_path"])
            grouped.setdefault(src, set()).add(normalize_rel(tp))
        with self._lock:
            self.out_links.clear()
            self.in_links.clear()
            for src, targets in grouped.items():
                self.out_links[src] = targets
                for target in targets:
                    self.in_links.setdefault(target, set()).add(src)

    # ------------------------------------------------------------------ query
    def backlinks(self, path: str) -> Set[str]:
        path = normalize_rel(path)
        with self._lock:
            return set(self.in_links.get(path, set()))

    def out_links_of(self, path: str) -> Set[str]:
        path = normalize_rel(path)
        with self._lock:
            return set(self.out_links.get(path, set()))

    def note_count(self) -> int:
        with self._lock:
            return len(self.notes)
