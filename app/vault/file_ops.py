"""VaultService 的 file_ops 职责（Phase 3 拆分，方法体原样搬移）。"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import hashlib
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from fastapi import HTTPException

from app.config import AppSettings
from app.events import EventBus, EventType, VaultEvent
from app.index.database import IndexDatabase
from app.index.indexer import Indexer
from app.parser import frontmatter as fm_mod
from app.parser.wikilink import parse_wikilink_text, split_anchor
from app.paths import (
    AppPaths,
    ILLEGAL_FILENAME_CHARS,
    PathError,
    is_ignored,
    normalize_rel,
    sanitize_filename,
    validate_relative,
)
from app.vault.links import LinkRewriter
from app.viewers.extract import IMAGE_EXTS
from app.viewers.table import build_table
from app.vault.provenance import (
    ActorContext,
    FIELD_GENERATED,
    FIELD_HASH_VERSION,
    FIELD_REVIEWED_AT,
    FIELD_REVIEWED_HASH,
    FIELD_RUN_ID,
    PAYLOAD_SERIALIZATION_VERSION,
    ProvenanceStore,
    SYSTEM_ACTOR,
    actor_fields,
    describe_note,
    payload_hash,
    read_declared_fields,
    resolve_actor,
)

MARKDOWN_EXTS = {".md", ".markdown"}
# 允许纯文本编辑（不注入 frontmatter、按原编码/换行写回）的格式
PLAIN_TEXT_EXTS = {".txt", ".text", ".log", ".csv", ".tsv"}
TRASH_ROOT = ".trash"  # 回收站根目录（vault 相对，IGNORED_DIRS 内）

from app.vault.common import (MARKDOWN_EXTS, PLAIN_TEXT_EXTS, TRASH_ROOT, _validate, detect_text_storage, encode_text_storage)

logger = logging.getLogger("kwey.vault")

class FileOpsMixin:
    def rename_note(self, rel: str, new_name: str) -> Dict[str, Any]:
        rel = _validate(rel)
        new_name = sanitize_filename(new_name)
        if not new_name.lower().endswith(tuple(MARKDOWN_EXTS)):
            new_name += ".md"
        parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
        new_rel = f"{parent}/{new_name}" if parent else new_name
        return self._move(rel, new_rel)

    def move_note(self, rel: str, new_dir: str) -> Dict[str, Any]:
        rel = _validate(rel)
        new_dir = normalize_rel(new_dir)
        basename = rel.rsplit("/", 1)[-1]
        new_rel = f"{new_dir}/{basename}" if new_dir else basename
        return self._move(rel, new_rel)

    def _move(self, rel: str, new_rel: str) -> Dict[str, Any]:
        with self.lock:
            if rel == new_rel:
                return {"new_path": rel, "rewritten_links": 0}
            new_rel = _validate(new_rel)
            old_abs = self.paths.to_abs(rel)
            new_abs = self.paths.to_abs(new_rel)
            if not old_abs.is_file():
                raise HTTPException(status_code=404, detail=f"笔记不存在: {rel}")
            if new_abs.exists():
                raise HTTPException(status_code=409, detail=f"目标路径已存在: {new_rel}")
            new_abs.parent.mkdir(parents=True, exist_ok=True)
            os.replace(old_abs, new_abs)
            self._mark_self_write(rel)
            self._mark_self_write(new_rel)

            # 索引迁移：旧条目移除、新条目建立（含内存图）
            self.indexer.remove_note(rel)
            self.indexer.reindex_note(new_rel)
            # 复活此前无法解析、现在指向新路径的链接
            revived = self.indexer.revive_for(new_rel)
            # 全库重写指向旧路径的链接（含 ![[嵌入]] 与附件路径，0 断链）
            rewritten = self.rewriter.rewrite_on_rename(rel, new_rel, writer=self)

            self.eventbus.publish(
                VaultEvent(EventType.MOVED, path=new_rel, old_path=rel)
            )
            if rewritten or revived:
                self.eventbus.publish(VaultEvent(EventType.LINKS_CHANGED, path=new_rel, old_path=rel))
            self._auto_snapshot("move", new_rel)
            return {"new_path": new_rel, "rewritten_links": rewritten + revived}

    # ------------------------------------------------------------------ delete
    def delete_note(self, rel: str, *, actor: Optional[ActorContext] = None) -> str:
        """删除笔记 → 移入 .trash/（保持相对结构，重名追加序号）。返回 trash 相对路径。

        显式传入 actor 时写一条 delete journal（UI 删除归到 local-ui）；
        Agent 路径由 registry.invoke 统一留痕，不在此重复记录。
        """
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"笔记不存在: {rel}")
            trash_rel = AppPaths.unique_path(
                f".trash/{rel}", exists_fn=lambda p: (self.paths.root / p).exists()
            )
            trash_abs = self.paths.root / trash_rel
            trash_abs.parent.mkdir(parents=True, exist_ok=True)
            os.replace(abs_path, trash_abs)
            self._mark_self_write(rel)
            self._mark_self_write(trash_rel)
            self.indexer.remove_note(rel, break_links=True)
            self.eventbus.publish(VaultEvent(EventType.DELETED, path=rel))
            self._auto_snapshot("delete", rel)
            if actor is not None:
                self._journal_delete(rel, actor)
            return trash_rel

    def _journal_delete(self, rel: str, actor: ActorContext) -> None:
        """记录删除动作（失败只记日志，绝不阻断删除）。"""
        try:
            from app.agent import journal

            ctx = resolve_actor(actor)
            journal.append(
                self.paths.ensure_root(),
                {
                    "role": ctx.kind or "unknown",
                    "name": ctx.display_name,
                    "action": "delete",
                    "path": rel,
                },
            )
        except Exception:  # noqa: BLE001
            logger.warning("删除 journal 记录失败: %s", rel, exc_info=True)

    def delete_dir(self, rel: str, confirm: bool = False) -> str:
        """删除目录 → 整目录移入 .trash/。非空目录需 confirm=True。"""
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if not abs_path.is_dir():
                raise HTTPException(status_code=404, detail=f"目录不存在: {rel}")
            if not confirm and any(abs_path.rglob("*")):
                raise HTTPException(status_code=409, detail="目录非空，需要 confirm 确认")

            # B3 修复：移动前枚举目录内全部文件（笔记 + 附件等），逐一清理索引与链接图
            child_rels: List[str] = []
            for p in abs_path.rglob("*"):
                if not p.is_file():
                    continue
                try:
                    child_rel = self.paths.to_rel(p)
                except Exception:  # noqa: BLE001
                    continue
                if is_ignored(child_rel) or child_rel.endswith(".kwey-tmp"):
                    continue
                child_rels.append(child_rel)

            trash_rel = AppPaths.unique_path(
                f".trash/{rel}", exists_fn=lambda p: (self.paths.root / p).exists()
            )
            trash_abs = self.paths.root / trash_rel
            trash_abs.parent.mkdir(parents=True, exist_ok=True)
            os.replace(abs_path, trash_abs)
            self._mark_self_write(rel)
            self._mark_self_write(trash_rel)

            # 清理索引与内存图：笔记（含断链标记）+ 附件等非笔记文件的图登记（B3）
            for child_rel in sorted(child_rels):
                if child_rel.lower().endswith(tuple(MARKDOWN_EXTS)):
                    self.indexer.remove_note(child_rel, break_links=True)
                else:
                    self.indexer.remove_file_entry(child_rel)
                self.eventbus.publish(VaultEvent(EventType.DELETED, path=child_rel))
            self.eventbus.publish(VaultEvent(EventType.DELETED, path=rel))
            self._auto_snapshot("delete-dir", rel)
            return trash_rel

    # ------------------------------------------------------------------ trash
    # 回收站读写统一走「root / rel 直拼绝对路径 + os.replace」，与 delete_note 一致：
    # validate_relative 会拒绝含 .trash 片段的 API 路径（QA B2 修复），故此处
    # 自行逐段安全校验，绝不复用 validate_relative。
    def _trash_abs(self, trash_path: str) -> tuple[str, Path]:
        """校验 .trash/ 内路径 → (rel, abs_path)；越界/非法一律 400。"""
        rel = normalize_rel(trash_path)
        if not rel.startswith(TRASH_ROOT + "/") or rel == TRASH_ROOT:
            raise HTTPException(status_code=400, detail="路径必须位于 .trash/ 内")
        for part in rel.split("/"):
            if part in ("", ".", ".."):
                raise HTTPException(status_code=400, detail=f"非法路径片段: {part!r}")
            if part in (".kwey", ".git"):
                raise HTTPException(status_code=400, detail=f"禁止穿越到保留目录: {part!r}")
            if ":" in part or any(c in ILLEGAL_FILENAME_CHARS for c in part):
                raise HTTPException(status_code=400, detail=f"路径含非法字符: {part!r}")
            if re.search(r"[\x00-\x1f]", part):
                raise HTTPException(status_code=400, detail="路径含控制字符")
        root = self.paths.ensure_root()
        abs_path = (root / rel).resolve()
        trash_root = (root / TRASH_ROOT).resolve()
        try:
            abs_path.relative_to(trash_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="路径越出回收站") from exc
        return rel, abs_path

    def _dest_abs(self, dest_rel: str) -> Path:
        """恢复目标：root / rel 直拼 + 越界校验（不套 IGNORED_DIRS 限制）。"""
        rel = normalize_rel(dest_rel)
        for part in rel.split("/"):
            if part in ("", ".", ".."):
                raise HTTPException(status_code=400, detail=f"非法恢复目标片段: {part!r}")
            if ":" in part or any(c in ILLEGAL_FILENAME_CHARS for c in part):
                raise HTTPException(status_code=400, detail=f"恢复目标含非法字符: {part!r}")
            if re.search(r"[\x00-\x1f]", part):
                raise HTTPException(status_code=400, detail="恢复目标含控制字符")
        root = self.paths.ensure_root()
        abs_path = (root / rel).resolve()
        try:
            abs_path.relative_to(root.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="恢复目标越出 vault") from exc
        return abs_path

    def _prune_empty_trash_dirs(self, start: Path) -> None:
        """恢复/永久删除后自底向上清理 .trash/ 内空目录（到 .trash 根为止）。"""
        root = self.paths.ensure_root()
        trash_root = (root / TRASH_ROOT).resolve()
        if start.is_dir():
            for d in sorted(start.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                if d.is_dir():
                    try:
                        d.rmdir()  # 仅空目录可删
                    except OSError:
                        pass
        cur = start.resolve()
        while cur != trash_root:
            try:
                cur.rmdir()
            except OSError:
                break
            try:
                cur.parent.relative_to(trash_root)
            except ValueError:
                break
            cur = cur.parent

    def list_trash(self) -> List[Dict[str, Any]]:
        """列出 .trash/ 顶层条目（文件/目录），按 mtime 倒序。

        original_path = 去掉 .trash/ 前缀（保留子目录结构）。目录条目可整体
        恢复/永久删除；恢复目录时按其内部文件逐一映射回原子路径重索引。
        """
        root = self.paths.ensure_root()
        trash_root = root / TRASH_ROOT
        items: List[Dict[str, Any]] = []
        if not trash_root.is_dir():
            return items
        for p in trash_root.iterdir():
            if p.name.endswith(".kwey-tmp"):
                continue
            try:
                rel = self.paths.to_rel(p)
            except Exception:  # noqa: BLE001
                continue
            original = (
                rel[len(TRASH_ROOT) + 1:]
                if rel.startswith(TRASH_ROOT + "/") else p.name
            )
            try:
                mtime = p.stat().st_mtime
            except OSError:
                mtime = 0.0
            items.append({
                "trash_path": rel,
                "original_path": original,
                "name": p.name,
                "is_dir": p.is_dir(),
                "mtime": mtime,
            })
        items.sort(key=lambda x: x["mtime"], reverse=True)
        return items

    def _restore_one(self, src_abs: Path, dest_rel: str) -> int:
        """移动单个文件回 vault → 增量索引 → 复活链接 → 广播 CREATED。"""
        dest_abs = self._dest_abs(dest_rel)
        dest_abs.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src_abs, dest_abs)
        self._mark_self_write(dest_rel)
        self.indexer.reindex_note(dest_rel)
        self._auto_snapshot("restore", dest_rel)
        revived = self.indexer.revive_for(dest_rel)
        self.eventbus.publish(VaultEvent(EventType.CREATED, path=dest_rel))
        if revived:
            self.eventbus.publish(VaultEvent(EventType.LINKS_CHANGED, path=dest_rel))
        return revived

    def restore_from_trash(self, trash_path: str, target_path: Optional[str] = None) -> Dict[str, Any]:
        """从 .trash/ 恢复：目标已存在自动去重、不覆盖；目录恢复逐文件重索引。"""
        with self.lock:
            trash_rel, src_abs = self._trash_abs(trash_path)
            if not src_abs.exists():
                raise HTTPException(status_code=404, detail=f"回收站条目不存在: {trash_rel}")
            original = trash_rel[len(TRASH_ROOT) + 1:]
            base = normalize_rel(target_path) if target_path else original
            if base.split("/")[0] in (".trash", ".kwey", ".git"):
                raise HTTPException(status_code=400, detail="恢复目标不可位于系统保留目录")
            root = self.paths.ensure_root()
            revived_total = 0

            if src_abs.is_dir():
                # 逐文件恢复到各自原路径：目标目录已存在时只给冲突文件去重，
                # 不能把整个目录改名（否则删除子目录内单篇笔记后恢复不到原位置）。
                children = [
                    c for c in sorted(src_abs.rglob("*"))
                    if c.is_file() and not c.name.endswith(".kwey-tmp")
                ]
                for child in children:
                    sub = child.relative_to(src_abs).as_posix()
                    dest_rel = AppPaths.unique_path(
                        f"{base}/{sub}", exists_fn=lambda p: (root / p).exists()
                    )
                    revived_total += self._restore_one(child, dest_rel)
                self._prune_empty_trash_dirs(src_abs)
                return_path = base
            else:
                dest_rel = AppPaths.unique_path(base, exists_fn=lambda p: (root / p).exists())
                revived_total += self._restore_one(src_abs, dest_rel)
                self._prune_empty_trash_dirs(src_abs.parent)
                return_path = dest_rel

            return {"path": return_path, "rewritten_links": revived_total}

    def purge_trash_path(self, trash_path: str) -> int:
        """永久删除回收站单条（真实 unlink/rmtree）。返回删除条目数。"""
        with self.lock:
            trash_rel, abs_path = self._trash_abs(trash_path)
            if not abs_path.exists():
                raise HTTPException(status_code=404, detail=f"回收站条目不存在: {trash_rel}")
            if abs_path.is_dir():
                shutil.rmtree(abs_path)
            else:
                abs_path.unlink()
            self._prune_empty_trash_dirs(abs_path.parent)
            return 1

    def purge_trash_all(self) -> int:
        """清空 .trash/ 全部条目（真实删除）。返回删除的顶层条目数。"""
        with self.lock:
            root = self.paths.ensure_root()
            trash_root = root / TRASH_ROOT
            if not trash_root.is_dir():
                return 0
            count = 0
            for p in list(trash_root.iterdir()):
                if p.name.endswith(".kwey-tmp"):
                    continue
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
                count += 1
            return count

    # ------------------------------------------------------------------ dirs
    def create_dir(self, rel: str) -> str:
        rel = _validate(rel)
        abs_path = self.paths.to_abs(rel)
        if abs_path.exists():
            raise HTTPException(status_code=409, detail=f"目录已存在: {rel}")
        abs_path.mkdir(parents=True, exist_ok=True)
        return rel

    # ------------------------------------------------------------------ attachments
    def save_attachment(self, filename: str, data: bytes) -> str:
        """保存附件到配置目录（重名自动追加序号），登记进链接图。"""
        with self.lock:
            name = sanitize_filename(filename)
            attach_dir = normalize_rel(str(self.config.get("attachment_dir") or "attachments"))
            rel = AppPaths.unique_path(
                f"{attach_dir}/{name}",
                exists_fn=lambda p: self.paths.to_abs(p).exists(),
            )
            abs_path = self.paths.to_abs(rel)
            self._atomic_write_bytes(abs_path, data)
            self._mark_self_write(rel)
            self.indexer.linkgraph.upsert_file(rel)
            self.eventbus.publish(VaultEvent(EventType.CREATED, path=rel))
            return rel

    # ------------------------------------------------------------------ tree
    def tree(self) -> List[Dict[str, Any]]:
        """嵌套文件树（隐藏 .kwey/.trash/.git；目录在前、名称不区分大小写排序）。

        非笔记文件若附件索引未完整建立（超限/截断/缺转换器），附 ``index_state`` /
        ``index_detail``，供文件树显示「未全索引」角标。
        """
        statuses = self.db.attachment_statuses()

        def build(dir_rel: str) -> List[Dict[str, Any]]:
            entries: List[Dict[str, Any]] = []
            for p in self.paths.list_dir(dir_rel):
                try:
                    rel = self.paths.to_rel(p)
                except Exception:  # noqa: BLE001
                    continue
                if is_ignored(rel):
                    continue
                if p.is_dir():
                    entries.append(
                        {"name": p.name, "path": rel, "type": "dir", "children": build(rel)}
                    )
                else:
                    suffix = p.suffix.lower()
                    if suffix in MARKDOWN_EXTS:
                        kind = "note"
                    elif suffix in IMAGE_EXTS:
                        kind = "image"
                    else:
                        kind = "file"
                    entry: Dict[str, Any] = {"name": p.name, "path": rel, "type": kind}
                    status = statuses.get(rel)
                    if status and status.get("state") not in (None, "indexed"):
                        entry["index_state"] = status["state"]
                        entry["index_detail"] = status.get("detail", "")
                    entries.append(entry)
            entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
            return entries

        return build("")
