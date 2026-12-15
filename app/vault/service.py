"""VaultService：全库唯一写路径（G5 核心）。

任何进程内代码（UI API、未来 agent）写 vault 必须经此，禁止直接 open()/Path.write_text()。

写流程（时序 5.1）：
    RLock 加锁 → paths.validate 安全校验 → 临时文件 + os.replace 原子写盘
    → 记录自写路径+时间戳（防 watcher 回环）→ reindex_note 增量索引
    → EventBus 广播（UPDATED / MOVED / DELETED / LINKS_CHANGED / INDEX_READY）

新建与保存笔记另会累计每日写作量（``writing_stats``，见 app/vault/writing_stats.py）；
统计失败只记日志，不影响已经落盘的笔记。

领域异常统一抛 fastapi HTTPException（由 server.py 包装为 {code,data,message}）：
    404 不存在 / 409 已存在或 mtime 冲突 / 400 路径非法。
"""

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
from app.vault.common import (MARKDOWN_EXTS, PLAIN_TEXT_EXTS, TRASH_ROOT, _validate, detect_text_storage, encode_text_storage)
from app.vault.doc_ops import DocOpsMixin
from app.vault.file_ops import FileOpsMixin
from app.vault.links import LinkRewriter
from app.vault.note_ops import NoteOpsMixin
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
from app.vault.writing_stats import WritingStats

logger = logging.getLogger("kwey.vault")
class VaultService(NoteOpsMixin, FileOpsMixin, DocOpsMixin):
    """vault 门面：读接口 + 唯一写路径 + 文件管理。"""

    SELF_WRITE_WINDOW = 15.0  # 自写记录有效期（秒），防 watcher 回环

    def __init__(
        self,
        root: Path,
        config: AppSettings,
        eventbus: EventBus,
        db: IndexDatabase,
        indexer: Indexer,
        rewriter: LinkRewriter,
        provenance: Optional[ProvenanceStore] = None,
    ) -> None:
        self.paths = AppPaths(root)
        self.config = config
        self.eventbus = eventbus
        self.db = db
        self.indexer = indexer
        self.rewriter = rewriter
        self.provenance = provenance if provenance is not None else ProvenanceStore(root)
        self.writing_stats = WritingStats(root)  # 每日写作量（.kwey/writing-stats.json）
        self.lock = threading.RLock()
        self.recent_self_writes: Dict[str, float] = {}
        self._watcher = None  # 由 deps 装配；start_watcher/stop_watcher 转发
        self._snapshots = None  # M2 git 快照服务，由 deps 装配
        self._suppress_snapshots = 0  # >0 时暂停自动快照（批量导入/迁移用）
        # 本次打开时自愈过的项目（残留临时文件数、回滚中断的恢复、索引损坏重建），
        # 由 info() 以 maintenance 字段透出，正常启动为空字典。
        self._open_maintenance: Dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def bind_watcher(self, watcher) -> None:
        self._watcher = watcher

    def bind_snapshots(self, snapshots) -> None:
        """注入 M2 git 快照服务（可选能力，关闭时不影响主写路径）。"""
        self._snapshots = snapshots

    @contextmanager
    def bulk_write(self) -> Iterator[None]:
        """批量写模式：期间跳过逐篇自动快照，结束后统一提交一次。

        导入 800 篇笔记若逐篇 commit，会生成 800 次 git 快照（分钟级开销）；
        批量模式下只在收尾提交一条 ``bulk: N 篇`` 记录。
        """
        with self.lock:
            self._suppress_snapshots += 1
        try:
            yield
        finally:
            with self.lock:
                self._suppress_snapshots = max(0, self._suppress_snapshots - 1)

    def _auto_snapshot(self, action: str, rel: str = "") -> None:
        """统一写路径的快照挂钩：写盘成功后按设置生成 commit。

        快照只是增强能力，任何失败都只记日志，绝不阻断笔记写入。
        ``enabled`` 每次从 settings 实时读取，支持设置页运行时开关。
        """
        svc = self._snapshots
        cfg = self.config.get("snapshots") or {}
        if svc is None or not cfg.get("enabled", False):
            return
        if not cfg.get("auto_commit", True):
            return
        if self._suppress_snapshots:
            return
        try:
            svc.enabled = True
            if not (svc.root / ".git").exists():
                svc.ensure_repo()
            svc.commit(f"{action}: {rel}" if rel else action)
        except Exception:  # noqa: BLE001
            logger.warning("git 快照失败（不影响写盘）: %s %s", action, rel, exc_info=True)

    def start_watcher(self) -> None:
        if self._watcher is not None:
            self._watcher.start()

    def stop_watcher(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()

    def open_vault(self) -> Dict[str, Any]:
        """打开 vault：已有索引直接可用，缺失时才全量扫描重建。

        每次启动都 ``full_scan`` 会把整库（含图片 OCR / docx 抽取）重做一遍，
        大库启动期间长时间无 vault，预览与设置全部不可用。磁盘 Markdown 仍是
        唯一事实源；已有索引先服务 UI，启动后的文件变化由 watcher 增量更新。
        需要强制重建时删除 ``.kwey/index.db`` 再打开即可（与索引损坏恢复一致）。
        """
        with self.lock:
            # 启动一致性检查：① 上次恢复中断留下的 journal → 回滚；
            # ② 崩溃残留的 *.kwey-tmp 原子写临时文件 → 清理；③ 索引损坏由
            # IndexDatabase 在连接时隔离重建（此处只读取标记透出给 UI/排查）。
            maintenance: Dict[str, Any] = {}
            try:
                from app.vault.backup import recover_interrupted_restore

                if recover_interrupted_restore(self.paths.ensure_root()):
                    maintenance["recovered_restore"] = True
            except Exception:  # noqa: BLE001 —— 自愈失败不阻断打开
                logger.exception("启动恢复中断的备份恢复失败")
            try:
                removed_tmp = self._cleanup_stale_temp_files()
                if removed_tmp:
                    maintenance["removed_temp_files"] = removed_tmp
            except Exception:  # noqa: BLE001
                logger.exception("清理残留临时文件失败")
            if getattr(self.db, "repaired", False):
                maintenance["index_repaired"] = True
            self._open_maintenance = maintenance
            ready = False
            existing = 0
            try:
                # full_scan 完成会写 index_ready_at；有标记说明上次已建过索引，
                # 即使库内没有 Markdown（纯附件库）也不应每次启动重扫附件/OCR。
                ready = bool(self.db.get_meta("index_ready_at"))
                existing = int(self.db.count_notes())
            except Exception:  # noqa: BLE001 —— 元信息/计数失败按未建索引处理
                ready = False
                existing = 0
            if ready:
                # 已有索引只加载不重建；但内存 LinkGraph 必须从索引恢复，
                # 否则所有 wikilink 解析/反链/图谱都会失效（“目标不存在”误报）。
                try:
                    self.indexer.restore_graph()
                except Exception:  # noqa: BLE001 —— 图恢复失败不阻塞打开，仅降级
                    logger.exception("恢复链接图失败（链接预览/反链可能不可用）")
                self.eventbus.publish(VaultEvent(EventType.INDEX_READY, path=""))
                info = self.info()
                info["note_count"] = existing
                return info
            count = self.indexer.full_scan()
            self.eventbus.publish(VaultEvent(EventType.INDEX_READY, path=""))
            info = self.info()
            info["note_count"] = count
            return info

    def info(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "name": self.paths.name,
            "path": str(self.paths.root) if self.paths.root else "",
            "note_count": self.db.count_notes(),
            "tag_count": len(self.db.tag_counts()),
        }
        if self._open_maintenance:
            data["maintenance"] = dict(self._open_maintenance)
        return data

    def _cleanup_stale_temp_files(self) -> int:
        """清理上次写入被中断留下的 `*.kwey-tmp`（原子写临时文件）。

        启动时不可能有本进程的写入进行中，残留的一律视为陈旧；跳过 `.kwey/.git/.trash`
        （`templates/` 等用户目录照常清理）。返回清理数量。
        """
        root = self.paths.ensure_root()
        removed = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in (".kwey", ".git", ".trash")]
            for name in filenames:
                if not name.endswith(".kwey-tmp"):
                    continue
                try:
                    (Path(dirpath) / name).unlink()
                    removed += 1
                except OSError:
                    continue
        return removed

    # ------------------------------------------------------------------ self-write
    def _mark_self_write(self, rel: str) -> None:
        self.recent_self_writes[normalize_rel(rel)] = time.time()

    def is_self_write(self, rel: str) -> bool:
        """watcher 回环防护：命中自写记录则消费掉并返回 True。"""
        rel = normalize_rel(rel)
        now = time.time()
        # 清理过期记录
        expired = [k for k, ts in self.recent_self_writes.items() if now - ts > self.SELF_WRITE_WINDOW]
        for k in expired:
            self.recent_self_writes.pop(k, None)
        ts = self.recent_self_writes.pop(rel, None)
        return ts is not None and (now - ts) <= self.SELF_WRITE_WINDOW

    # ------------------------------------------------------------------ io helpers
    @staticmethod
    def _read_text(abs_path: Path) -> str:
        return abs_path.read_text(encoding="utf-8-sig")

    def _atomic_write(self, abs_path: Path, text: str) -> None:
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = abs_path.with_name(abs_path.name + ".kwey-tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, abs_path)

    def _atomic_write_bytes(self, abs_path: Path, data: bytes) -> None:
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = abs_path.with_name(abs_path.name + ".kwey-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, abs_path)

    # ------------------------------------------------------------------ read
