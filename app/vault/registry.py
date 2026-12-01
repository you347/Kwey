"""最近知识库历史注册表。

只持久化最近打开过的 vault 根目录（路径 / 名称 / 最近打开时间 / 打开次数），
不含任何 vault 内容。历史文件独立于 vault，默认落在用户数据目录，可用
``KWEY_VAULTS_FILE`` 覆盖（测试隔离用）。

设计要点：
- 线程安全：实例内 ``RLock`` 保护全部读写，锁不与其他模块的锁嵌套持有。
- 原子写：同目录临时文件 + ``os.replace``，避免半截文件。
- 容错：文件缺失、损坏、字段类型异常一律按空列表处理；读取/写入失败绝不抛出，
  以免影响 vault 打开或前端列表接口。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import runtime

logger = logging.getLogger(__name__)

_TMP_SUFFIX = ".kwey-tmp"
_FILE_NAME = "vaults.json"


class VaultRegistry:
    """最近知识库历史注册表（最多 :attr:`MAX_ITEMS` 条）。"""

    MAX_ITEMS: int = 20

    def __init__(self, path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._path = self._resolve_file_path(path)

    @property
    def file_path(self) -> Path:
        """历史文件绝对路径。"""
        return self._path

    def list(self) -> List[Dict[str, Any]]:
        """返回按 ``last_opened`` 降序、最多 ``MAX_ITEMS`` 条的条目副本。"""
        with self._lock:
            items = self._read()
            items.sort(key=lambda item: item["last_opened"], reverse=True)
            return [dict(item) for item in items[: self.MAX_ITEMS]]

    def last_path(self) -> Optional[str]:
        """返回最近一次打开的知识库路径；无历史时返回 ``None``。"""
        items = self.list()
        return items[0]["path"] if items else None

    def record(self, path: str) -> Optional[Dict[str, Any]]:
        """记录一次打开；同路径去重并刷新时间/计数，返回写入后的条目副本。"""
        canonical = self._canonicalize(path)
        if canonical is None:
            return None
        key = self._dedup_key(canonical)
        now = datetime.now().astimezone().isoformat(timespec="seconds")

        with self._lock:
            items = self._read()
            previous: Optional[Dict[str, Any]] = None
            rest: List[Dict[str, Any]] = []
            for item in items:
                if self._dedup_key(item["path"]) == key:
                    previous = item
                else:
                    rest.append(item)

            open_count = int(previous["open_count"]) + 1 if previous else 1
            entry = {
                "path": canonical,
                "name": Path(canonical).name,
                "last_opened": now,
                "open_count": open_count,
            }
            new_items = [entry] + rest
            new_items = new_items[: self.MAX_ITEMS]
            self._write(new_items)
            return dict(entry)

    def forget(self, path: str) -> bool:
        """按路径删除历史记录，仅动历史文件，不触碰磁盘上的 vault 目录。"""
        canonical = self._canonicalize(path)
        if canonical is None:
            return False
        key = self._dedup_key(canonical)

        with self._lock:
            items = self._read()
            kept = [item for item in items if self._dedup_key(item["path"]) != key]
            removed = len(kept) != len(items)
            if removed:
                self._write(kept)
            return removed

    # ------------------------------------------------------------------ 内部

    def _resolve_file_path(self, path: Optional[Path]) -> Path:
        env = os.environ.get("KWEY_VAULTS_FILE")
        if env:
            return Path(env).resolve()
        if path is not None:
            return Path(path).resolve()
        return runtime.data_dir() / _FILE_NAME

    def _canonicalize(self, path: str) -> Optional[str]:
        if not path or not str(path).strip():
            return None
        try:
            return str(Path(path).resolve())
        except (OSError, RuntimeError, ValueError):
            return None

    @staticmethod
    def _dedup_key(canonical: str) -> str:
        return os.path.normcase(canonical)

    def _read(self) -> List[Dict[str, Any]]:
        """读取历史列表；任何缺失/损坏/类型异常都返回空列表。"""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError:
            return []

        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []

        if not isinstance(data, dict):
            return []
        items = data.get("items")
        if not isinstance(items, list):
            return []

        result: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                return []
            path = item.get("path")
            name = item.get("name")
            last_opened = item.get("last_opened")
            open_count = item.get("open_count")
            if not isinstance(path, str) or not isinstance(name, str):
                return []
            if not isinstance(last_opened, str):
                return []
            if isinstance(open_count, bool) or not isinstance(open_count, int):
                return []
            result.append(
                {
                    "path": path,
                    "name": name,
                    "last_opened": last_opened,
                    "open_count": open_count,
                }
            )
        return result

    def _write(self, items: List[Dict[str, Any]]) -> None:
        """原子写历史文件；失败仅记录日志，不影响调用方。"""
        payload = {"version": 1, "items": items}
        tmp_path = self._path.with_name(self._path.name + _TMP_SUFFIX)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp_path, self._path)
        except OSError:
            logger.warning("写入最近知识库历史失败：%s", self._path, exc_info=True)
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass