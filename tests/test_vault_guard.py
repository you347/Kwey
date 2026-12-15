"""打开 vault 前的规模预检 + 黑窗修复（windowed 子进程隐藏）测试。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.vault.inspector import inspect_candidate


def test_inspect_small_directory(tmp_path: Path):
    (tmp_path / "a.md").write_text("# a", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("b", encoding="utf-8")
    info = inspect_candidate(tmp_path)
    assert info["file_count"] == 2
    assert info["has_kwey"] is False
    assert info["is_root"] is False
    assert info["truncated"] is False


def test_inspect_detects_existing_vault(tmp_path: Path):
    (tmp_path / ".kwey").mkdir()
    assert inspect_candidate(tmp_path)["has_kwey"] is True


def test_inspect_skips_reserved_dirs(tmp_path: Path):
    for reserved in (".git", ".kwey", ".trash"):
        (tmp_path / reserved).mkdir()
        (tmp_path / reserved / "x.bin").write_bytes(b"x")
    (tmp_path / "a.md").write_text("a", encoding="utf-8")
    assert inspect_candidate(tmp_path)["file_count"] == 1


def test_inspect_truncates_at_limit(tmp_path: Path):
    for i in range(10):
        (tmp_path / f"{i}.md").write_text("x", encoding="utf-8")
    info = inspect_candidate(tmp_path, limit=5)
    assert info["truncated"] is True
    assert info["file_count"] == 6  # 数到 limit+1 立即停止


def test_vault_inspect_api(client, vault_dir: Path):
    res = client.post("/api/vault/inspect", json={"path": str(vault_dir)})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["file_count"] >= 3
    # client fixture 初始化索引时会创建 .kwey，故这里应为 True
    assert data["has_kwey"] is True


def test_vault_open_rejects_drive_root(client):
    root = Path("C:/") if sys.platform == "win32" else Path("/")
    res = client.post("/api/vault/open", json={"path": str(root)})
    assert res.status_code == 400


def test_vault_open_large_dir_requires_force(client, tmp_path: Path, monkeypatch):
    import app.vault.inspector as inspector

    big = tmp_path / "big"
    big.mkdir()
    for i in range(8):
        (big / f"{i}.md").write_text("# x", encoding="utf-8")
    monkeypatch.setattr(inspector, "DEFAULT_FILE_LIMIT", 5)
    res = client.post("/api/vault/open", json={"path": str(big)})
    assert res.status_code == 409, res.text
    assert "force" in res.json()["message"] or "超过" in res.json()["message"]

    res = client.post("/api/vault/open", json={"path": str(big), "force": True})
    assert res.status_code == 200, res.text


def test_hide_subprocess_windows_patch(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("仅 Windows 需要隐藏控制台窗口")
    import main

    monkeypatch.setattr(main, "is_frozen", lambda: True)
    original_init = subprocess.Popen.__init__
    had_flag = hasattr(subprocess.Popen, "_kwey_no_window")
    original_flag = getattr(subprocess.Popen, "_kwey_no_window", None)
    try:
        main._hide_subprocess_windows()
        assert getattr(subprocess.Popen, "_kwey_no_window", False) is True
        assert subprocess.Popen.__init__ is not original_init
        # 重复调用幂等，不会再套一层
        wrapped = subprocess.Popen.__init__
        main._hide_subprocess_windows()
        assert subprocess.Popen.__init__ is wrapped
    finally:
        subprocess.Popen.__init__ = original_init
        if had_flag:
            subprocess.Popen._kwey_no_window = original_flag
        else:
            delattr(subprocess.Popen, "_kwey_no_window")


def test_hide_subprocess_windows_patch_in_no_console_process(monkeypatch):
    """非冻结包但进程本身没有控制台（pythonw / 桌面快捷方式）：同样隐藏子进程黑窗。"""
    if sys.platform != "win32":
        pytest.skip("仅 Windows 需要隐藏控制台窗口")
    import main

    monkeypatch.setattr(main, "is_frozen", lambda: False)
    monkeypatch.setattr(main, "_has_console", lambda: False)
    original_init = subprocess.Popen.__init__
    had_flag = hasattr(subprocess.Popen, "_kwey_no_window")
    original_flag = getattr(subprocess.Popen, "_kwey_no_window", None)
    try:
        main._hide_subprocess_windows()
        assert getattr(subprocess.Popen, "_kwey_no_window", False) is True
        assert subprocess.Popen.__init__ is not original_init
    finally:
        subprocess.Popen.__init__ = original_init
        if had_flag:
            subprocess.Popen._kwey_no_window = original_flag
        else:
            delattr(subprocess.Popen, "_kwey_no_window")


def test_hide_subprocess_windows_not_patched_in_console_process(monkeypatch):
    """源码模式 python.exe 自带控制台：子进程共享窗口，不额外 patch。"""
    if sys.platform != "win32":
        pytest.skip("仅 Windows 需要隐藏控制台窗口")
    import main

    monkeypatch.setattr(main, "is_frozen", lambda: False)
    monkeypatch.setattr(main, "_has_console", lambda: True)
    original_init = subprocess.Popen.__init__
    had_flag = hasattr(subprocess.Popen, "_kwey_no_window")
    original_flag = getattr(subprocess.Popen, "_kwey_no_window", None)
    try:
        if had_flag:
            delattr(subprocess.Popen, "_kwey_no_window")
        main._hide_subprocess_windows()
        assert getattr(subprocess.Popen, "_kwey_no_window", False) is False
        assert subprocess.Popen.__init__ is original_init
    finally:
        subprocess.Popen.__init__ = original_init
        if had_flag:
            subprocess.Popen._kwey_no_window = original_flag
