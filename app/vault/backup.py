"""整库备份与恢复：把 vault 的用户文件打成 zip，并可从备份整库恢复。

边界与取舍（与 AGENTS.md 的「Markdown = 唯一事实源」一致）：

- **备份范围** = 用户资产：笔记、附件、模板、视图、画布等 vault 内普通文件；
  明确排除 `.kwey/`（索引、设置、模型凭据、令牌）、`.git/`（快照历史）、
  `.trash/`（回收站）与原子写残留 `*.kwey-tmp`。索引在恢复后由 ``full_scan`` 重建，
  永远不是事实源；模型凭据不进入备份包，避免随备份外泄。
- **备份位置** = 用户数据目录（``%LOCALAPPDATA%/Kwey/backups/<库名>-<hash>/``，
  可用 ``KWEY_BACKUPS_DIR`` 覆盖），不写进 vault，也不会被自己打进备份。
- **归档结构** = 普通 zip + 根清单 ``.kwey/backup-manifest.json``（格式版本、时间、
  文件数、总字节、应用版本）。同目录生成 ``<name>.zip.sha256`` 侧车校验文件。
- **恢复** = 先校验清单/路径/大小/符号链接并解压到 ``.kwey/restore-stage-*``（CRC
  校验全部在碰当前内容之前完成）→ 自动创建一份 ``pre-restore`` 备份 → 在 vault
  写锁内交换用户文件（带 journal，崩溃后下次打开可回滚到恢复前）→ 整库重建索引。
- **安全**：只接受合法 vault 相对路径；拒绝绝对路径、盘符、``..``、保留目录
  （除清单本身）、符号链接条目、超量/超大归档；恢复失败自动回退。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.events import EventType, VaultEvent
from app.paths import ILLEGAL_FILENAME_CHARS, WINDOWS_RESERVED
from app.runtime import data_dir

logger = logging.getLogger("kwey.backup")

FORMAT = "kwey-backup"
FORMAT_VERSION = 1
MANIFEST_ENTRY = ".kwey/backup-manifest.json"
RESERVED_DIRS = frozenset({".kwey", ".git", ".trash"})
TEMP_SUFFIX = ".kwey-tmp"
JOURNAL_NAME = "restore-journal.json"
RESTORE_DIR_RE = re.compile(r"^restore-(old|stage)-[A-Za-z0-9.-]+$")

# 防 zip 炸弹 / 误选大文件：可通过常量在测试中收紧
MAX_MEMBERS = 200_000
MAX_TOTAL_BYTES = 8 * 1024 ** 3
MAX_MEMBER_BYTES = 4 * 1024 ** 3
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
PRE_RESTORE_KEEP = 20

_CHUNK = 1024 * 1024


class BackupError(Exception):
    """备份/恢复失败；带 HTTP 状态码，由路由层转成 HTTPException。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


# ------------------------------------------------------------------ 路径与工具
def backups_dir(vault_root: Path) -> Path:
    """当前知识库的备份目录（在用户数据目录下按 vault 绝对路径区分）。"""
    override = os.environ.get("KWEY_BACKUPS_DIR", "").strip()
    base = Path(override) if override else data_dir() / "backups"
    root = Path(vault_root).resolve()
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", root.name).strip("-.") or "vault"
    digest = hashlib.sha1(str(root).lower().encode("utf-8")).hexdigest()[:8]
    path = base / f"{slug}-{digest}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_sidecar(zip_path: Path, sha256: str) -> None:
    target = zip_path.with_name(zip_path.name + ".sha256")
    tmp = target.with_name(target.name + ".tmp-" + uuid.uuid4().hex[:8])
    tmp.write_text(f"{sha256}  {zip_path.name}\n", encoding="utf-8")
    os.replace(tmp, target)


def _read_sidecar(path: Path) -> Optional[str]:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    token = text.split()[0] if text else ""
    return token.lower() if re.fullmatch(r"[0-9a-fA-F]{64}", token) else None


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _iso_mtime(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _check_member_name(raw: str) -> str:
    """校验归档条目路径，返回规范化后的 vault 相对路径。非法即拒绝整个归档。"""
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise BackupError("备份包含非法路径")
    if "\\" in raw:
        raise BackupError(f"备份包含非法路径: {raw!r}")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise BackupError(f"备份包含绝对路径，拒绝恢复: {raw!r}")
    parts = raw.split("/")
    if any(part == "" for part in parts):
        raise BackupError(f"备份包含非法路径: {raw!r}")
    for part in parts:
        if part in (".", ".."):
            raise BackupError(f"备份包含目录穿越路径，拒绝恢复: {raw!r}")
        if part in RESERVED_DIRS:
            raise BackupError(f"备份包含系统保留目录，拒绝恢复: {raw!r}")
        if part.endswith(TEMP_SUFFIX):
            raise BackupError(f"备份包含临时文件路径，拒绝恢复: {raw!r}")
        if any(ch in ILLEGAL_FILENAME_CHARS for ch in part) or ":" in part:
            raise BackupError(f"备份路径含非法字符: {raw!r}")
        if re.search(r"[\x00-\x1f]", part):
            raise BackupError(f"备份路径含控制字符: {raw!r}")
        if part != part.rstrip(". "):
            raise BackupError(f"备份路径以点或空格结尾: {raw!r}")
        if part.rsplit(".", 1)[0].upper() in WINDOWS_RESERVED:
            raise BackupError(f"备份路径含 Windows 保留名: {raw!r}")
    return "/".join(parts)


def _iter_user_files(root: Path) -> Iterable[Tuple[Path, str]]:
    """遍历需要备份的用户文件（跳过保留目录、临时文件与越界符号链接）。"""
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        keep_dirs = []
        for name in sorted(dirnames):
            if name in RESERVED_DIRS:
                continue
            child = Path(dirpath) / name
            try:
                if child.is_symlink():
                    child.resolve().relative_to(root_resolved)
            except (OSError, ValueError):
                continue
            keep_dirs.append(name)
        dirnames[:] = keep_dirs
        for name in sorted(filenames):
            if name.endswith(TEMP_SUFFIX):
                continue
            abs_path = Path(dirpath) / name
            try:
                if abs_path.is_symlink():
                    abs_path.resolve().relative_to(root_resolved)
                if not abs_path.is_file():
                    continue
                rel = abs_path.relative_to(root).as_posix()
            except (OSError, ValueError):
                continue
            yield abs_path, rel


def _build_manifest(kind: str, vault_name: str, file_count: int, total_bytes: int) -> Dict[str, Any]:
    from app import __version__

    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "created_at": _iso_now(),
        "app_version": str(__version__),
        "vault_name": vault_name,
        "kind": kind,
        "file_count": file_count,
        "total_bytes": total_bytes,
        "excluded": [".kwey", ".git", ".trash", f"*{TEMP_SUFFIX}"],
    }


def _extract_members(archive: Path, members: List[Tuple[zipfile.ZipInfo, str]], stage: Path) -> None:
    """把归档成员解压到暂存目录；逐个校验目标仍在 stage 内（双保险防穿越）。"""
    stage_resolved = stage.resolve()
    with zipfile.ZipFile(archive) as zf:
        for info, rel in members:
            target = stage.joinpath(*rel.split("/"))
            try:
                target.resolve().relative_to(stage_resolved)
            except (OSError, ValueError) as exc:
                raise BackupError(f"备份路径越界: {rel}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, _CHUNK)


def _write_journal(journal: Path, old_dir: Path, stage: Path) -> None:
    payload = {
        "old_dir": old_dir.name,
        "stage": stage.name,
        "started_at": _iso_now(),
    }
    tmp = journal.with_name(journal.name + ".tmp-" + uuid.uuid4().hex[:6])
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, journal)


def read_journal(vault_root: Path) -> Optional[Dict[str, str]]:
    """读取未完成的恢复日志（供启动恢复使用）；没有或损坏返回 None。"""
    path = Path(vault_root) / ".kwey" / JOURNAL_NAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    old_dir = str(data.get("old_dir") or "")
    stage = str(data.get("stage") or "")
    if not RESTORE_DIR_RE.match(old_dir) or not old_dir.startswith("restore-old-"):
        return None
    if not RESTORE_DIR_RE.match(stage) or not stage.startswith("restore-stage-"):
        return None
    return {"old_dir": old_dir, "stage": stage}


def recover_interrupted_restore(vault_root: Path) -> bool:
    """启动自愈：上次恢复在交换文件时中断留下 journal → 回滚到恢复前状态。

    返回是否做了恢复。只在 journal 有效时动作；无法判断的残留目录保持原样留给人工。
    """
    root = Path(vault_root)
    journal_path = root / ".kwey" / JOURNAL_NAME
    if not journal_path.is_file():
        return False
    journal = read_journal(root)
    if journal is None:
        logger.warning("发现无法解析的恢复日志，跳过自动恢复: %s", journal_path)
        return False
    kwey = root / ".kwey"
    old_dir = kwey / journal["old_dir"]
    stage = kwey / journal["stage"]
    moved_back = 0
    try:
        if old_dir.is_dir():
            if not stage.exists():
                stage.mkdir(parents=True, exist_ok=True)
            # 当前用户文件挪回 stage（避免覆盖旧内容；随后整个 stage 删除）
            for child in list(root.iterdir()):
                if child.name in RESERVED_DIRS:
                    continue
                dest = stage / child.name
                if dest.exists():
                    dest = stage / f"{child.name}.{uuid.uuid4().hex[:6]}"
                os.replace(child, dest)
            for child in list(old_dir.iterdir()):
                dest = root / child.name
                if dest.exists():
                    dest = root / f"{child.name}.recovered-{uuid.uuid4().hex[:6]}"
                os.replace(child, dest)
                moved_back += 1
        _unlink_quiet(journal_path)
        shutil.rmtree(old_dir, ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)
        logger.warning("检测到中断的备份恢复，已回滚到恢复前状态（%d 个顶层条目）", moved_back)
        return True
    except OSError:
        logger.exception("启动回滚中断的恢复失败，保留恢复日志供下次重试")
        return False


# ------------------------------------------------------------------ 服务
class VaultBackupService:
    """vault 整库备份/恢复服务；构造时绑定当前 VaultService。"""

    def __init__(self, vault) -> None:
        self.vault = vault
        self.root = Path(vault.paths.ensure_root())
        self.lock = vault.lock
        self.dir = backups_dir(self.root)

    # ------------------------------------------------------------------ 列表/信息
    def list(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        try:
            paths = list(self.dir.glob("*.zip"))
        except OSError:
            paths = []
        usable = []
        for path in paths:
            try:
                usable.append((path, path.stat().st_mtime))
            except OSError:
                continue
        usable.sort(key=lambda pair: pair[1], reverse=True)
        for path, _mtime in usable:
            try:
                items.append(self._stat_item(path))
            except OSError:
                continue
        return items

    def _stat_item(self, path: Path, manifest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        stat = path.stat()
        entry: Dict[str, Any] = {
            "name": path.name,
            "size_bytes": stat.st_size,
            "modified_at": _iso_mtime(stat.st_mtime),
            "valid": False,
            "error": None,
            "sha256": None,
        }
        sidecar = path.with_name(path.name + ".sha256")
        if sidecar.is_file():
            entry["sha256"] = _read_sidecar(sidecar)
        try:
            if manifest is None:
                manifest = self._read_manifest(path)
            entry.update({
                "valid": True,
                "created_at": manifest.get("created_at"),
                "kind": "uploaded" if path.name.startswith("uploaded-") else (manifest.get("kind") or "manual"),
                "vault_name": manifest.get("vault_name"),
                "file_count": manifest.get("file_count"),
                "total_bytes": manifest.get("total_bytes"),
                "app_version": manifest.get("app_version"),
                "format_version": manifest.get("format_version"),
            })
        except BackupError as exc:
            entry["error"] = exc.message
        return entry

    def path_for(self, name: str) -> Path:
        """按文件名定位备份（只允许备份目录内的普通 zip 文件名）。"""
        name = str(name or "").strip()
        if (
            not name
            or len(name) > 160
            or "/" in name
            or "\\" in name
            or ".." in name
            or name.startswith(".")
            or not name.lower().endswith(".zip")
            or re.search(r"[<>:\"|?*\x00-\x1f]", name)
        ):
            raise BackupError("备份文件名非法")
        path = self.dir / name
        if not path.is_file():
            raise BackupError(f"备份不存在: {name}", 404)
        return path

    def _read_manifest(self, path: Path) -> Dict[str, Any]:
        try:
            with zipfile.ZipFile(path) as zf:
                try:
                    info = zf.getinfo(MANIFEST_ENTRY)
                except KeyError as exc:
                    raise BackupError("不是有效的 Kwey 备份：缺少清单") from exc
                if info.file_size > MAX_MANIFEST_BYTES:
                    raise BackupError("备份清单异常（体积过大）")
                raw = zf.read(info)
        except BackupError:
            raise
        except (zipfile.BadZipFile, OSError) as exc:
            raise BackupError("备份文件无法读取或已损坏") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BackupError("备份清单损坏") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise BackupError("不是有效的 Kwey 备份")
        try:
            version = int(data.get("format_version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version < 1 or version > FORMAT_VERSION:
            raise BackupError(f"不支持的备份格式版本: {data.get('format_version')!r}")
        return data

    # ------------------------------------------------------------------ 创建
    def create(self, kind: str = "manual") -> Dict[str, Any]:
        """把当前 vault 的用户文件打包成备份；返回新备份的列表项。"""
        if kind not in ("manual", "pre-restore"):
            raise BackupError("未知的备份类型")
        prefix = "kwey-pre-restore" if kind == "pre-restore" else "kwey-backup"
        with self.lock:
            name = self._unique_name(prefix)
            final = self.dir / name
            tmp = self.dir / (name + ".tmp-" + uuid.uuid4().hex[:8])
            try:
                with zipfile.ZipFile(
                    tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True
                ) as zf:
                    for abs_path, rel in _iter_user_files(self.root):
                        try:
                            zf.write(abs_path, arcname=rel)
                        except OSError:
                            continue  # 外部并发删除/占用：跳过该文件，清单统计仍与归档一致
                    entries = zf.infolist()
                    count = len(entries)
                    total = sum(int(item.file_size) for item in entries)
                    manifest = _build_manifest(kind, self.root.name, count, total)
                    zf.writestr(
                        MANIFEST_ENTRY,
                        json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                    )
                sha = _sha256_file(tmp)
                os.replace(tmp, final)
                _write_sidecar(final, sha)
            except BackupError:
                _unlink_quiet(tmp)
                raise
            except (OSError, zipfile.BadZipFile) as exc:
                _unlink_quiet(tmp)
                raise BackupError(f"备份失败: {exc}", 500) from exc
            if kind == "pre-restore":
                self._prune_pre_restore()
            return self._stat_item(final, manifest=manifest)

    def _unique_name(self, prefix: str) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = f"{prefix}-{stamp}"
        name = f"{base}.zip"
        index = 2
        while (self.dir / name).exists() or (self.dir / (name + ".sha256")).exists():
            name = f"{base}-{index}.zip"
            index += 1
        return name

    def _prune_pre_restore(self) -> None:
        """自动恢复前备份只保留最近若干份，避免反复恢复无限堆积（手动备份不删）。"""
        try:
            files = sorted(
                self.dir.glob("kwey-pre-restore-*.zip"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for old in files[PRE_RESTORE_KEEP:]:
            _unlink_quiet(old)
            _unlink_quiet(old.with_name(old.name + ".sha256"))

    # ------------------------------------------------------------------ 恢复
    def restore(self, name: str) -> Dict[str, Any]:
        return self.restore_archive(self.path_for(name))

    def restore_archive(self, archive_path: Path) -> Dict[str, Any]:
        """用指定归档替换当前 vault 的用户文件（自动备份恢复前状态 + 重建索引）。"""
        archive = Path(archive_path)
        if not archive.is_file():
            raise BackupError("备份文件不存在", 404)
        _manifest, members = self._verify_archive(archive)

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        token = uuid.uuid4().hex[:6]
        kwey = self.root / ".kwey"
        stage = kwey / f"restore-stage-{stamp}-{token}"
        old_dir = kwey / f"restore-old-{stamp}-{token}"
        journal = kwey / JOURNAL_NAME

        # 1) 先解压到 .kwey 内的暂存目录：CRC/路径校验在碰当前内容之前完成
        try:
            stage.mkdir(parents=True, exist_ok=False)
            _extract_members(archive, members, stage)
        except BackupError:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError) as exc:
            shutil.rmtree(stage, ignore_errors=True)
            raise BackupError(f"备份解压失败（文件可能损坏）: {exc}", 400) from exc

        # 恢复期间先暂停文件监听：换入/移出文件的 watch 事件若在重建索引后才被处理，
        # 会把刚建好的索引当作外部删除/修改再动一遍（实测恢复后搜索变空）。
        watcher = getattr(self.vault, "_watcher", None)
        was_watching = bool(watcher is not None and getattr(watcher, "running", False))
        if was_watching:
            try:
                self.vault.stop_watcher()
            except Exception:  # noqa: BLE001
                logger.exception("暂停文件监听失败，继续恢复")
                was_watching = False
        try:
            with self.lock:
                pre: Optional[Dict[str, Any]] = None
                try:
                    pre = self.create(kind="pre-restore")
                    old_dir.mkdir(parents=True, exist_ok=False)
                    existing = [child for child in self.root.iterdir() if child.name not in RESERVED_DIRS]
                    _write_journal(journal, old_dir, stage)
                    moved_old: List[str] = []
                    moved_new: List[str] = []
                    try:
                        for child in existing:
                            dest = old_dir / child.name
                            os.replace(child, dest)
                            moved_old.append(child.name)
                        for child in list(stage.iterdir()):
                            os.replace(child, self.root / child.name)
                            moved_new.append(child.name)
                    except OSError as exc:
                        rolled_back = self._rollback_swap(self.root, stage, old_dir, moved_new, moved_old)
                        if rolled_back:
                            _unlink_quiet(journal)
                            shutil.rmtree(old_dir, ignore_errors=True)
                            shutil.rmtree(stage, ignore_errors=True)
                            raise BackupError(f"恢复失败，已回退到恢复前状态: {exc}", 500) from exc
                        raise BackupError(
                            "恢复失败且自动回退未完成；下次打开知识库会再次尝试回滚（恢复日志已保留）",
                            500,
                        ) from exc
                    _unlink_quiet(journal)
                    shutil.rmtree(old_dir, ignore_errors=True)
                    shutil.rmtree(stage, ignore_errors=True)
                except BackupError:
                    shutil.rmtree(stage, ignore_errors=True)
                    if pre is None:
                        shutil.rmtree(old_dir, ignore_errors=True)
                    raise
                except OSError as exc:
                    shutil.rmtree(stage, ignore_errors=True)
                    if pre is None:
                        shutil.rmtree(old_dir, ignore_errors=True)
                    raise BackupError(f"恢复失败: {exc}", 500) from exc

                result: Dict[str, Any] = {
                    "backup": pre.get("name") if pre else None,
                    "removed_entries": len(existing),
                    "restored_files": len(members),
                    "index_rebuilt": False,
                    "note_count": None,
                }
                # 2) 内容已替换：整库重建索引并广播（索引是派生数据，可安全重建）
                try:
                    count = self.vault.indexer.full_scan()
                    self.vault.eventbus.publish(VaultEvent(EventType.INDEX_READY, path=""))
                    result["note_count"] = int(count)
                    result["index_rebuilt"] = True
                except Exception:  # noqa: BLE001 —— 内容已恢复成功，索引失败只降级不反悔
                    logger.exception("备份恢复后重建索引失败")
                return result
        finally:
            if was_watching:
                try:
                    self.vault.start_watcher()
                except Exception:  # noqa: BLE001
                    logger.exception("恢复后重启文件监听失败")

    def _rollback_swap(
        self,
        root: Path,
        stage: Path,
        old_dir: Path,
        moved_new: List[str],
        moved_old: List[str],
    ) -> bool:
        """恢复交换中途失败：把新内容挪回 stage，再把旧内容放回 vault 根。"""
        ok = True
        for name in reversed(moved_new):
            src = root / name
            try:
                if src.exists():
                    dest = stage / name
                    if dest.exists():
                        dest = stage / f"{name}.{uuid.uuid4().hex[:6]}"
                    os.replace(src, dest)
            except OSError:
                ok = False
                logger.exception("回滚：移除新换入内容失败: %s", name)
        for name in reversed(moved_old):
            src = old_dir / name
            try:
                if src.exists():
                    dest = root / name
                    if dest.exists():
                        dest = root / f"{name}.rollback-{uuid.uuid4().hex[:6]}"
                    os.replace(src, dest)
            except OSError:
                ok = False
                logger.exception("回滚：放回原内容失败（仍在 %s）: %s", old_dir, name)
        return ok

    def _verify_archive(self, path: Path) -> Tuple[Dict[str, Any], List[Tuple[zipfile.ZipInfo, str]]]:
        """校验归档结构与侧车校验和；返回 (清单, [(条目, 规范化相对路径)])。"""
        sidecar = path.with_name(path.name + ".sha256")
        if sidecar.is_file():
            expected = _read_sidecar(sidecar)
            if expected and _sha256_file(path) != expected:
                raise BackupError("备份文件校验失败（sha256 不匹配），可能已损坏或被改动")

        manifest = self._read_manifest(path)
        members: List[Tuple[zipfile.ZipInfo, str]] = []
        seen: set = set()
        count = 0
        total = 0
        try:
            with zipfile.ZipFile(path) as zf:
                for info in zf.infolist():
                    raw = info.filename
                    if raw in (MANIFEST_ENTRY, MANIFEST_ENTRY + "/"):
                        continue
                    if info.is_dir():
                        _check_member_name(raw.rstrip("/"))
                        continue
                    rel = _check_member_name(raw)
                    if rel in seen:
                        raise BackupError(f"备份包含重复条目，拒绝恢复: {rel}")
                    seen.add(rel)
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise BackupError(f"备份包含符号链接，拒绝恢复: {rel}")
                    if info.file_size > MAX_MEMBER_BYTES:
                        raise BackupError(f"备份内单文件过大，拒绝恢复: {rel}")
                    count += 1
                    total += info.file_size
                    if count > MAX_MEMBERS:
                        raise BackupError("备份条目过多，拒绝恢复")
                    if total > MAX_TOTAL_BYTES:
                        raise BackupError("备份解压体积过大，拒绝恢复")
                    members.append((info, rel))
        except BackupError:
            raise
        except (zipfile.BadZipFile, OSError) as exc:
            raise BackupError("备份文件无法读取或已损坏") from exc

        try:
            exp_count = int(manifest.get("file_count"))
            exp_bytes = int(manifest.get("total_bytes"))
        except (TypeError, ValueError) as exc:
            raise BackupError("备份清单缺少条目统计") from exc
        if count != exp_count or total != exp_bytes:
            raise BackupError("备份内容与清单不一致，可能已损坏")
        return manifest, members

    # ------------------------------------------------------------------ 上传恢复
    def save_upload(self, fileobj, filename: str = "") -> Path:
        """把上传的归档流保存进备份目录（保留为「导入的备份」），返回路径。"""
        base = os.path.basename(str(filename or "").replace("\\", "/"))
        if not base.lower().endswith(".zip") or len(base) > 120:
            base = "backup.zip"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        name = f"uploaded-{stamp}-{uuid.uuid4().hex[:6]}.zip"
        target = self.dir / name
        tmp = self.dir / (name + ".tmp-" + uuid.uuid4().hex[:6])
        total = 0
        try:
            with open(tmp, "wb") as dst:
                while True:
                    chunk = fileobj.read(_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_TOTAL_BYTES:
                        raise BackupError("上传的备份文件过大", 413)
                    dst.write(chunk)
            os.replace(tmp, target)
        except BackupError:
            _unlink_quiet(tmp)
            raise
        except OSError as exc:
            _unlink_quiet(tmp)
            raise BackupError(f"保存上传文件失败: {exc}", 500) from exc
        return target
