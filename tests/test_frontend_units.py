"""前端纯函数单测入口：用 Node 内置 node:test 跑 tests/js/*.test.mjs。

不引入 vitest/jest；模块为浏览器原生 ESM，Node 借助根 package.json 的
"type": "module" 直接 import。纳入 fast 白名单，任何纯函数回归都会挡住提交。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_frontend_js_units():
    node = shutil.which("node")
    if not node:
        pytest.skip("未安装 Node.js，跳过前端纯函数单测")
    proc = subprocess.run(
        [node, "tools/run-js-tests.mjs"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "# fail 0" in (proc.stdout or "") or "fail 0" in (proc.stdout or "")


def test_frontend_bundle_check():
    """esbuild 打包校验（CI 会先 npm install；本地未装时跳过）。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("未安装 Node.js")
    if not (ROOT / "node_modules" / "esbuild").exists():
        pytest.skip("未执行 npm install（无 esbuild），跳过打包校验")
    proc = subprocess.run(
        [node, "tools/frontend-build.mjs", "--check"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "前端打包校验通过" in proc.stdout
