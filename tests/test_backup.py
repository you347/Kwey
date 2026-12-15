"""整库备份与恢复：归档范围/校验和、恢复往返、拒绝恶意归档、上传恢复与启动自愈。"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent.auth import TokenStore
from app.api import deps
from app.server import create_app
from app.vault.backup import (
    BackupError,
    MANIFEST_ENTRY,
    VaultBackupService,
    recover_interrupted_restore,
)

CN_WELCOME = "欢迎.md"


@pytest.fixture(autouse=True)
def _backup_root(tmp_path, monkeypatch):
    """每个用例独立备份目录，绝不写真实用户数据目录。"""
    target = tmp_path / "backups"
    monkeypatch.setenv("KWEY_BACKUPS_DIR", str(target))
    return target


def _zip_names(path: Path) -> set:
    with zipfile.ZipFile(path) as zf:
        return set(zf.namelist())


def _zip_read(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as zf:
        return zf.read(name).decode("utf-8")


def _manifest(count: int, total: int) -> bytes:
    return json.dumps({
        "format": "kwey-backup",
        "format_version": 1,
        "created_at": "2026-12-15T00:00:00+08:00",
        "vault_name": "x",
        "kind": "manual",
        "file_count": count,
        "total_bytes": total,
    }).encode("utf-8")


def _craft_zip(path: Path, files: dict, count: int = None, total: int = None) -> Path:
    """构造带合法清单的测试归档；count/total 可故意写错以验证清单一致性检查。"""
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            if isinstance(data, zipfile.ZipInfo):
                raise AssertionError("用 _craft_zip_with_info")
            raw = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, raw)
        zf.writestr(MANIFEST_ENTRY, _manifest(
            len(files) if count is None else count,
            sum(len(d.encode("utf-8") if isinstance(d, str) else d) for d in files.values())
            if total is None else total,
        ))
    return path


def _user_snapshot(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and not any(part in (".kwey", ".git", ".trash") for part in p.relative_to(root).parts)
    }


# ------------------------------------------------------------------ 创建
def test_create_backup_contains_user_files_and_excludes_private_dirs(services, vault):
    root = vault.paths.root
    (root / "templates").mkdir(exist_ok=True)
    (root / "templates" / "周报.md").write_text("# 周报模板\n", encoding="utf-8")
    (root / "views").mkdir(exist_ok=True)
    (root / "views" / "读书.base").write_text("name: 读书\n", encoding="utf-8")
    (root / ".trash").mkdir(exist_ok=True)
    (root / ".trash" / "旧笔记.md").write_text("# 回收站里的旧笔记\n", encoding="utf-8")
    (root / ".git").mkdir(exist_ok=True)
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (root / ".kwey" / "provider.json").write_text('{"api_key": "sk-test"}', encoding="utf-8")
    stray = root / "notes" / "写了一半.md.kwey-tmp"
    stray.write_text("半截内容", encoding="utf-8")

    svc = VaultBackupService(vault)
    item = svc.create("manual")
    assert item["valid"] is True and item["kind"] == "manual"
    assert item["file_count"] == 6  # 欢迎 / 2026计划 / 会议记录 / pic.png / 模板 / 视图
    archive = svc.dir / item["name"]
    names = _zip_names(archive)
    assert names == {
        "欢迎.md",
        "notes/读书/2026计划.md",
        "notes/工作/会议记录.md",
        "attachments/pic.png",
        "templates/周报.md",
        "views/读书.base",
        MANIFEST_ENTRY,
    }
    assert not any(n.startswith((".git/", ".trash/", ".kwey/")) for n in names - {MANIFEST_ENTRY})
    assert not any(n.endswith(".kwey-tmp") for n in names)
    assert "provider.json" not in "".join(names)
    manifest = json.loads(_zip_read(archive, MANIFEST_ENTRY))
    assert manifest["format"] == "kwey-backup" and manifest["file_count"] == 6

    actual = hashlib.sha256(archive.read_bytes()).hexdigest()
    sidecar = archive.with_name(archive.name + ".sha256").read_text(encoding="utf-8")
    assert sidecar.split()[0] == actual == item["sha256"]

    listed = svc.list()
    assert [x["name"] for x in listed] == [item["name"]]
    assert listed[0]["valid"] is True and listed[0]["file_count"] == 6


# ------------------------------------------------------------------ 恢复
def test_restore_roundtrip_keeps_settings_and_rebuilds_index(services, vault, client):
    root = vault.paths.root
    svc = VaultBackupService(vault)
    backup = svc.create("manual")["name"]

    # 备份之后继续改动：改正文、新建、删除，并改设置（设置属于 .kwey，应保持当前值）
    vault.write_note("欢迎.md", "# 被改过的欢迎\n")
    vault.create_note("备份之后.md", content="# 备份之后新建的笔记")
    vault.delete_note("notes/工作/会议记录.md")
    client.put("/api/settings", json={"theme": "light"})
    assert (root / "备份之后.md").is_file()
    assert not (root / "notes/工作/会议记录.md").exists()

    resp = client.post("/api/backup/restore", json={"name": backup, "confirm": True})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["index_rebuilt"] is True
    assert data["restored_files"] == 4
    assert data["note_count"] == 3
    assert data["backup"] and data["backup"].startswith("kwey-pre-restore-")

    # 用户文件回到备份时刻
    assert (root / "欢迎.md").read_text(encoding="utf-8").find("这是 #入门/首页 笔记") >= 0
    assert (root / "notes/工作/会议记录.md").is_file()
    assert not (root / "备份之后.md").exists()
    # 设置保持不变（.kwey 不被备份覆盖）
    assert deps.get_config().get("theme") == "light"
    # 索引已重建：恢复的笔记可检索，恢复前新建的笔记不可检索
    hits = client.get("/api/search", params={"q": "会议记录"}).json()["data"]["hits"]
    assert any(h["path"] == "notes/工作/会议记录.md" for h in hits)
    assert client.get("/api/search", params={"q": "备份之后新建"}).json()["data"]["total"] == 0

    # 自动生成了恢复前备份，且里面保留恢复前的最新内容
    pre = svc.dir / data["backup"]
    assert pre.is_file()
    assert "被改过的欢迎" in _zip_read(pre, "欢迎.md")
    assert "备份之后.md" in _zip_names(pre)
    # 恢复后 .kwey 下没有残留的暂存/旧目录
    leftovers = [p.name for p in (root / ".kwey").iterdir() if p.name.startswith("restore-")]
    assert leftovers == []


def test_restore_pauses_watcher_during_swap_and_rebuild(services, vault, monkeypatch):
    """恢复期间必须暂停文件监听并在重建索引后恢复：否则 watch 事件会把新索引再删/改一次。"""
    svc = VaultBackupService(vault)
    name = svc.create("manual")["name"]

    class FakeWatcher:
        def __init__(self):
            self.running = True
            self.log = []

        def stop(self):
            self.log.append(("stop",))
            self.running = False

        def start(self):
            self.log.append(("start",))
            self.running = True

    fake = FakeWatcher()
    monkeypatch.setattr(vault, "_watcher", fake)
    real_full_scan = vault.indexer.full_scan
    seen = []

    def wrapped():
        seen.append(("full_scan", fake.running))
        return real_full_scan()

    monkeypatch.setattr(vault.indexer, "full_scan", wrapped)
    result = svc.restore(name)
    assert result["index_rebuilt"] is True
    assert fake.log[0] == ("stop",) and fake.log[-1] == ("start",)
    assert fake.running is True
    assert seen == [("full_scan", False)]


def test_restore_api_requires_confirm_and_valid_name(client, vault, services):
    svc = VaultBackupService(vault)
    name = svc.create("manual")["name"]

    assert client.post("/api/backup/restore", json={"name": name}).status_code == 400
    assert client.post("/api/backup/restore", json={"name": name, "confirm": False}).status_code == 400
    assert client.post("/api/backup/restore", json={"name": "不存在的.zip", "confirm": True}).status_code == 404
    for bad in ("../evil.zip", "sub/a.zip", ".hidden.zip", "a.txt"):
        resp = client.post("/api/backup/restore", json={"name": bad, "confirm": True})
        assert resp.status_code in (400, 404), bad
        if bad == "../evil.zip":
            assert resp.status_code == 400

    listing = client.get("/api/backup").json()["data"]
    assert listing["items"][0]["name"] == name
    assert "不含 .kwey" in listing["scope"] and listing["dir"]
    download = client.get("/api/backup/file", params={"name": name})
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/zip")
    assert client.get("/api/backup/file", params={"name": "../x.zip"}).status_code == 400
    assert client.get("/api/backup/file", params={"name": "missing.zip"}).status_code == 404


def test_restore_rejects_malicious_archives_without_touching_vault(services, vault, tmp_path):
    root = vault.paths.root
    svc = VaultBackupService(vault)
    before = _user_snapshot(root)

    def assert_rejected(archive: Path, fragment: str) -> None:
        with pytest.raises(BackupError) as excinfo:
            svc.restore_archive(archive)
        assert fragment in str(excinfo.value), str(excinfo.value)

    # zip-slip
    assert_rejected(_craft_zip(tmp_path / "slip.zip", {"../逃逸.md": "x"}), "拒绝恢复")
    # 绝对路径
    assert_rejected(_craft_zip(tmp_path / "abs.zip", {"/etc/evil": "x"}), "拒绝恢复")
    # 保留目录（.kwey 除清单之外的内容）
    assert_rejected(_craft_zip(tmp_path / "kwey.zip", {".kwey/settings.json": "{}"}), "保留目录")
    # 清单统计与实际不符
    assert_rejected(_craft_zip(tmp_path / "mismatch.zip", {"a.md": "x"}, count=2), "清单")
    # 非 zip / 损坏
    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not a zip at all")
    assert_rejected(corrupt, "无法读取或已损坏")
    # 带 .kwey 目录但缺清单的普通 zip
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as zf:
        zf.writestr("a.md", "x")
    assert_rejected(plain, "缺少清单")

    # 符号链接条目
    link_zip = tmp_path / "symlink.zip"
    with zipfile.ZipFile(link_zip, "w") as zf:
        info = zipfile.ZipInfo("link.md")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "x")
        zf.writestr(MANIFEST_ENTRY, _manifest(1, 1))
    assert_rejected(link_zip, "符号链接")

    # 侧车校验和不匹配
    good = svc.create("manual")
    good_path = svc.dir / good["name"]
    (svc.dir / (good["name"] + ".sha256")).write_text("0" * 64 + "  x.zip\n", encoding="utf-8")
    assert_rejected(good_path, "校验失败")
    (svc.dir / (good["name"] + ".sha256")).unlink()

    # 以上全部拒绝后，vault 内容与备份目录（除手动建的 good 外）都没被动过
    assert _user_snapshot(root) == before
    assert [x["name"] for x in svc.list()] == [good["name"]]


def test_restore_upload_api(services, vault, client):
    root = vault.paths.root
    svc = VaultBackupService(vault)
    backup_name = svc.create("manual")["name"]
    archive_bytes = (svc.dir / backup_name).read_bytes()

    # 备份后改动，再用上传方式恢复
    vault.create_note("上传后应消失.md", content="# 上传后应消失")
    bad = client.post(
        "/api/backup/restore-upload",
        files={"file": ("candidate.zip", archive_bytes, "application/zip")},
        data={"confirm": "false"},
    )
    assert bad.status_code == 400
    assert (root / "上传后应消失.md").is_file()
    assert not list(svc.dir.glob("uploaded-*.zip"))

    ok = client.post(
        "/api/backup/restore-upload",
        files={"file": ("我的备份.zip", archive_bytes, "application/zip")},
        data={"confirm": "true"},
    )
    assert ok.status_code == 200, ok.text
    data = ok.json()["data"]
    assert data["index_rebuilt"] is True and data["uploaded"].startswith("uploaded-")
    assert not (root / "上传后应消失.md").exists()
    assert (svc.dir / data["uploaded"]).is_file()
    listed = svc.list()
    uploaded = [x for x in listed if x["name"] == data["uploaded"]][0]
    assert uploaded["kind"] == "uploaded" and uploaded["valid"] is True

    # 无效归档：拒绝且不留在备份列表
    uploaded_before = set(svc.dir.glob("uploaded-*.zip"))
    garbage = client.post(
        "/api/backup/restore-upload",
        files={"file": ("bad.zip", b"garbage", "application/zip")},
        data={"confirm": "true"},
    )
    assert garbage.status_code == 400
    assert set(svc.dir.glob("uploaded-*.zip")) == uploaded_before


def test_backup_routes_enforce_tokens(services, vault_dir):
    """真实鉴权链路：无令牌 401、只读令牌不能备份/恢复。"""
    with TestClient(create_app()) as client:
        assert client.get("/api/backup").status_code == 401
        assert client.post("/api/backup").status_code == 401
        read_token = TokenStore(vault_dir).issue("read", "pytest-backup-read")["token"]
        write_token = TokenStore(vault_dir).issue("write", "pytest-backup-write")["token"]
        headers_read = {"X-Kwey-Token": read_token}
        headers_write = {"X-Kwey-Token": write_token}
        assert client.get("/api/backup", headers=headers_read).status_code == 200
        assert client.post("/api/backup", headers=headers_read).status_code == 403
        assert client.post(
            "/api/backup/restore", json={"name": "x.zip", "confirm": True}, headers=headers_read
        ).status_code == 403
        created = client.post("/api/backup", headers=headers_write)
        assert created.status_code == 200, created.text
        assert created.json()["data"]["valid"] is True


# ------------------------------------------------------------------ 启动自愈
def _fresh_vault(tmp_path: Path) -> Path:
    root = tmp_path / "自愈测试库"
    (root / "notes").mkdir(parents=True)
    (root / "notes" / "一.md").write_text("# 一\n\n内容 alpha\n", encoding="utf-8")
    (root / "notes" / "二.md").write_text("# 二\n\n内容 beta\n", encoding="utf-8")
    return root


def test_open_cleans_leftover_temp_files(tmp_path):
    root = _fresh_vault(tmp_path)
    deps.reset_services()
    try:
        deps.init_services(root, open_now=True)
        vault = deps.require_vault()
        stray = root / "notes" / "半截.md.kwey-tmp"
        stray.write_text("x", encoding="utf-8")
        nested = root / "notes" / "半截2.md.kwey-tmp"
        nested.write_text("x", encoding="utf-8")
        vault.open_vault()
        assert not stray.exists() and not nested.exists()
        assert vault.info()["maintenance"]["removed_temp_files"] == 2
        assert vault.db.count_notes() == 2
    finally:
        deps.reset_services()


def test_corrupt_index_is_quarantined_and_rebuilt(tmp_path):
    root = _fresh_vault(tmp_path)
    deps.reset_services()
    try:
        deps.init_services(root, open_now=True)
        assert deps.require_vault().db.count_notes() == 2
        deps.reset_services()
        db_path = root / ".kwey" / "index.db"
        db_path.write_bytes(b"this is not a sqlite database" * 100)
        for suffix in ("-wal", "-shm"):
            side = Path(str(db_path) + suffix)
            if side.exists():
                side.unlink()
        deps.init_services(root, open_now=True)
        vault = deps.require_vault()
        assert vault.db.repaired is True
        assert vault.db.count_notes() == 2
        assert vault.info()["maintenance"]["index_repaired"] is True
        quarantined = list((root / ".kwey").glob("index.db.corrupt-*"))
        assert quarantined, "损坏的索引文件应被改名留档"
        hits, _total = vault.db.search(["alpha*"], limit=10)
        assert [h["path"] for h in hits] == ["notes/一.md"]
    finally:
        deps.reset_services()


def test_startup_recovers_interrupted_restore(tmp_path):
    """恢复交换中途崩溃：journal 存在 → 下次打开回滚到恢复前的用户文件。"""
    root = _fresh_vault(tmp_path)
    kwey = root / ".kwey"
    kwey.mkdir(exist_ok=True)
    old_dir = kwey / "restore-old-20261215-000000-abc123"
    stage = kwey / "restore-stage-20261215-000000-abc123"
    old_dir.mkdir()
    stage.mkdir()
    # 恢复前：一.md 是旧内容；恢复中被替换成了二.md，旧文件暂存在 old_dir
    (root / "notes" / "一.md").unlink()
    (root / "notes" / "二.md").unlink()
    (root / "notes" / "换入.md").write_text("# 换入\n", encoding="utf-8")
    (old_dir / "notes").mkdir()
    (old_dir / "notes" / "一.md").write_text("# 一（旧）\n", encoding="utf-8")
    (old_dir / "notes" / "二.md").write_text("# 二（旧）\n", encoding="utf-8")
    (kwey / "restore-journal.json").write_text(json.dumps({
        "old_dir": old_dir.name, "stage": stage.name, "started_at": "2026-12-15T00:00:00+08:00",
    }), encoding="utf-8")

    assert recover_interrupted_restore(root) is True
    assert not (root / "notes" / "换入.md").exists()
    assert (root / "notes" / "一.md").read_text(encoding="utf-8") == "# 一（旧）\n"
    assert (root / "notes" / "二.md").read_text(encoding="utf-8") == "# 二（旧）\n"
    assert not (kwey / "restore-journal.json").exists()
    assert not old_dir.exists() and not stage.exists()

    # 再走一次真实打开：能正常建索引且不重复回滚
    deps.reset_services()
    try:
        deps.init_services(root, open_now=True)
        vault = deps.require_vault()
        assert vault.db.count_notes() == 2
        assert "recovered_restore" not in vault.info().get("maintenance", {})
    finally:
        deps.reset_services()
