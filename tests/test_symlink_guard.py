"""to_abs 符号链接/junction 逃逸防护：解析真实路径后越出 vault 一律拒绝。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.paths import AppPaths, PathError


@pytest.fixture
def linked_vault(tmp_path: Path):
    """vault 内放置一个指向外部目录的链接（junction 或 symlink）。"""
    root = tmp_path / "vault"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("机密", encoding="utf-8")
    link = root / "link"
    if sys.platform == "win32":
        # 目录 junction 不需要管理员权限
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            pytest.skip("无法创建 junction")
    else:
        try:
            os.symlink(outside, link)
        except OSError:
            pytest.skip("无符号链接权限")
    return root, outside


def test_symlink_escape_rejected(linked_vault):
    root, _outside = linked_vault
    paths = AppPaths(root)
    with pytest.raises(PathError):
        paths.to_abs("link/secret.txt")


def test_normal_path_still_allowed(linked_vault):
    root, _outside = linked_vault
    paths = AppPaths(root)
    (root / "notes").mkdir()
    (root / "notes" / "a.md").write_text("# a", encoding="utf-8")
    abs_path = paths.to_abs("notes/a.md")
    assert abs_path.is_file()
    # 尚不存在的新文件路径同样允许（写路径依赖）
    assert paths.to_abs("notes/new.md").name == "new.md"


def test_symlink_inside_vault_allowed(linked_vault):
    """指向 vault 内部的真实链接不应被误伤。"""
    root, _outside = linked_vault
    paths = AppPaths(root)
    (root / "notes").mkdir(exist_ok=True)
    (root / "notes" / "real.md").write_text("# real", encoding="utf-8")
    inner = root / "inner.md"
    try:
        os.symlink(root / "notes" / "real.md", inner)
    except OSError:
        pytest.skip("无文件符号链接权限")
    assert paths.to_abs("inner.md").name == "inner.md"