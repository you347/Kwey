"""VaultService 的 doc_ops 职责（Phase 3 拆分，方法体原样搬移）。"""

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

class DocOpsMixin:
    def _backup_binary(self, rel: str, abs_path: Path, keep: int = 10) -> str:
        """二进制文档覆盖写前自动备份到 .kwey/backups/，每文件保留最近 keep 份。

        返回 vault 相对备份路径；备份失败不阻断保存（记日志），但调用方须知
        备份只是后悔药，主写路径的原子写与 409 乐观锁仍是主防线。
        """
        root = self.paths.ensure_root()
        key = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]
        backup_dir = root / ".kwey" / "backups" / key
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"{stamp}-{abs_path.name}"
        counter = 1
        while target.exists():
            target = backup_dir / f"{stamp}-{counter}-{abs_path.name}"
            counter += 1
        shutil.copyfile(abs_path, target)
        backups = sorted(
            backup_dir.glob(f"*-{abs_path.name}"), key=lambda p: p.name, reverse=True
        )
        for old in backups[keep:]:
            try:
                old.unlink()
            except OSError:
                pass
        return normalize_rel(str(target.relative_to(root)))

    def read_docx(self, rel: str) -> Dict[str, Any]:
        """docx 编辑读取：消毒 HTML（复用预览缓存）+ mtime 乐观锁基线。"""
        from app.viewers import preview_file

        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if abs_path.suffix.lower() != ".docx":
                raise HTTPException(status_code=415, detail="仅 .docx 支持应用内编辑")
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")
            data = preview_file(self.paths, rel)
            return {
                "path": rel,
                "html": data.get("html", ""),
                "mtime": abs_path.stat().st_mtime,
                "size": abs_path.stat().st_size,
            }

    def write_docx(
        self,
        rel: str,
        html: str,
        base_mtime: Optional[float] = None,
        *,
        actor: Optional[ActorContext] = None,
    ) -> Dict[str, Any]:
        """docx 富文本写回：消毒 → 以原文件为模板重建 → 备份 → 原子写 → 重索引。"""
        from app.viewers.docx_edit import DocxBuildError, html_to_docx_bytes
        from app.viewers.render import sanitize_html

        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if abs_path.suffix.lower() != ".docx":
                raise HTTPException(status_code=415, detail="仅 .docx 支持应用内编辑")
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")

            disk_mtime = abs_path.stat().st_mtime
            if base_mtime is not None and abs(disk_mtime - float(base_mtime)) > 1e-6:
                raise HTTPException(
                    status_code=409,
                    detail=f"文档已被外部修改（mtime 冲突），请刷新后重试: {rel}",
                )

            try:
                data = html_to_docx_bytes(sanitize_html(html), template=abs_path)
            except DocxBuildError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            try:
                backup = self._backup_binary(rel, abs_path)
            except OSError:
                logger.warning("docx 备份失败（继续保存）: %s", rel, exc_info=True)
                backup = ""
            self._atomic_write_bytes(abs_path, data)
            self._mark_self_write(rel)
            ctx = resolve_actor(actor)
            if ctx.kind == "unknown":
                ctx = SYSTEM_ACTOR
            try:
                self.provenance.record_write_bytes(rel, data, ctx, action="write_docx")
            except Exception:  # noqa: BLE001 —— 溯源失败不阻断写盘
                logger.warning("溯源基线记录失败（不影响写盘）: %s", rel, exc_info=True)
            self.indexer.reindex_attachment(rel)
            self.eventbus.publish(VaultEvent(EventType.UPDATED, path=rel))
            self._auto_snapshot("update", rel)
            return {
                "updated": True,
                "mtime": abs_path.stat().st_mtime,
                "size": len(data),
                "backup": backup,
            }

    # ------------------------------------------------------------------ image
    def write_image(
        self,
        rel: str,
        data: bytes,
        base_mtime: Optional[float] = None,
        *,
        save_as: Optional[str] = None,
        actor: Optional[ActorContext] = None,
    ) -> Dict[str, Any]:
        """图片编辑写回：save_as 另存副本（重名加序号），缺省覆盖原图（409+备份）。"""
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if not abs_path.is_file():
                raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")

            if save_as:
                new_rel = _validate(save_as)
                new_rel = AppPaths.unique_path(
                    new_rel, exists_fn=lambda p: self.paths.to_abs(p).exists()
                )
                new_abs = self.paths.to_abs(new_rel)
                self._atomic_write_bytes(new_abs, data)
                self._mark_self_write(new_rel)
                self.indexer.linkgraph.upsert_file(new_rel)
                self.eventbus.publish(VaultEvent(EventType.CREATED, path=new_rel))
                self._auto_snapshot("create", new_rel)
                return {"path": new_rel, "mtime": new_abs.stat().st_mtime, "size": len(data)}

            disk_mtime = abs_path.stat().st_mtime
            if base_mtime is not None and abs(disk_mtime - float(base_mtime)) > 1e-6:
                raise HTTPException(
                    status_code=409,
                    detail=f"图片已被外部修改（mtime 冲突），请刷新后重试: {rel}",
                )
            try:
                backup = self._backup_binary(rel, abs_path)
            except OSError:
                logger.warning("图片备份失败（继续保存）: %s", rel, exc_info=True)
                backup = ""
            self._atomic_write_bytes(abs_path, data)
            self._mark_self_write(rel)
            ctx = resolve_actor(actor)
            if ctx.kind == "unknown":
                ctx = SYSTEM_ACTOR
            try:
                self.provenance.record_write_bytes(rel, data, ctx, action="write_image")
            except Exception:  # noqa: BLE001 —— 溯源失败不阻断写盘
                logger.warning("溯源基线记录失败（不影响写盘）: %s", rel, exc_info=True)
            self.eventbus.publish(VaultEvent(EventType.UPDATED, path=rel))
            self._auto_snapshot("update", rel)
            return {
                "path": rel,
                "mtime": abs_path.stat().st_mtime,
                "size": len(data),
                "backup": backup,
            }

    # ------------------------------------------------------------------ plain text
    @staticmethod
    def _require_plain_path(rel: str, abs_path: Path) -> None:
        if abs_path.suffix.lower() not in PLAIN_TEXT_EXTS:
            raise HTTPException(
                status_code=415,
                detail=f"该格式不支持纯文本编辑: {rel.rsplit('/', 1)[-1]}",
            )
        if not abs_path.is_file():
            raise HTTPException(status_code=404, detail=f"文件不存在: {rel}")

    def read_plain_text(self, rel: str) -> Dict[str, Any]:
        """纯文本/CSV 读取：返回正文与存储编码、BOM、换行，供编辑器无损回写。"""
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            self._require_plain_path(rel, abs_path)
            data = abs_path.read_bytes()
            encoding, has_bom, newline = detect_text_storage(data)
            lossy = False
            try:
                content = data.decode("utf-8-sig" if has_bom else encoding)
            except UnicodeDecodeError:
                content = data.decode(encoding, errors="replace")
                lossy = True
            ext = abs_path.suffix.lower()
            result: Dict[str, Any] = {
                "path": rel,
                "content": content,
                "encoding": encoding,
                "bom": has_bom,
                "newline": newline,
                "lossy": lossy,
                "mtime": abs_path.stat().st_mtime,
                "size": len(data),
                "format": ext.lstrip("."),
            }
            if ext in {".csv", ".tsv"}:
                # 表格模型只读派生：无损往返校验失败的格式由前端退回源码编辑
                table = None if lossy else build_table(content, ext)
                result["table"] = table
                result["table_reason"] = ""
                if table is None:
                    result["table_reason"] = (
                        "文件编码无法严格解码，已退回源码编辑"
                        if lossy
                        else "无法无损解析为表格（引号/换行/分隔符不规则），已退回源码编辑"
                    )
            return result

    def write_plain_text(
        self,
        rel: str,
        content: str,
        base_mtime: Optional[float] = None,
        *,
        actor: Optional[ActorContext] = None,
    ) -> Dict[str, Any]:
        """纯文本/CSV 写回：不注入 frontmatter，沿用原编码/BOM/换行原子落盘。"""
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            self._require_plain_path(rel, abs_path)

            disk_mtime = abs_path.stat().st_mtime
            if base_mtime is not None and abs(disk_mtime - float(base_mtime)) > 1e-6:
                raise HTTPException(
                    status_code=409,
                    detail=f"文件已被外部修改（mtime 冲突），请刷新后重试: {rel}",
                )

            encoding, has_bom, newline = detect_text_storage(abs_path.read_bytes())
            try:
                data = encode_text_storage(content, encoding, has_bom, newline)
            except UnicodeEncodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"内容含无法用 {encoding} 编码保存的字符",
                ) from exc

            self._atomic_write_bytes(abs_path, data)
            self._mark_self_write(rel)
            ctx = resolve_actor(actor)
            if ctx.kind == "unknown":
                ctx = SYSTEM_ACTOR
            try:
                self.provenance.record_write_bytes(rel, data, ctx, action="write_text")
            except Exception:  # noqa: BLE001 —— 溯源失败不阻断写盘
                logger.warning("溯源基线记录失败（不影响写盘）: %s", rel, exc_info=True)
            self.indexer.reindex_attachment(rel)
            self.eventbus.publish(VaultEvent(EventType.UPDATED, path=rel))
            self._auto_snapshot("update", rel)
            return {
                "updated": True,
                "mtime": abs_path.stat().st_mtime,
                "encoding": encoding,
                "bom": has_bom,
                "newline": newline,
                "size": len(data),
            }

    def write_raw(
        self,
        rel: str,
        text: str,
        publish_event: bool = True,
        *,
        actor: Optional[ActorContext] = None,
        action: str = "write_raw",
    ) -> bool:
        """原样写文本（链接重写器内部使用）：统一锁/原子写/自写标记/增量索引。"""
        with self.lock:
            rel = _validate(rel)
            abs_path = self.paths.to_abs(rel)
            if not abs_path.is_file():
                return False
            self._atomic_write(abs_path, text)
            self._mark_self_write(rel)
            # 链接重写等内部原样写：无显式/上下文身份时记 system，不伪造成作者。
            ctx = resolve_actor(actor)
            if ctx.kind == "unknown":
                ctx = SYSTEM_ACTOR
            self._record_provenance(rel, text, ctx, action)
            links_changed = self.indexer.reindex_note(rel)
            if publish_event:
                self.eventbus.publish(VaultEvent(EventType.UPDATED, path=rel))
                if links_changed:
                    self.eventbus.publish(VaultEvent(EventType.LINKS_CHANGED, path=rel))
            self._auto_snapshot("update", rel)
            return True

    # ------------------------------------------------------------------ move/rename
