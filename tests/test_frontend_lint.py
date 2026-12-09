"""把前端静态检查纳入 pytest：每次跑全量测试都会过一遍语法与 sink 基线闸门。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_frontend_static_check():
    proc = subprocess.run(
        [sys.executable, "tools/check_frontend.py"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "检查通过" in proc.stdout
