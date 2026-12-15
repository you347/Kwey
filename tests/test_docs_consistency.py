"""README 关键数字口径校验：防止文档与代码漂移（见 tools/check_docs.py）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_readme_numbers_match_repo():
    proc = subprocess.run(
        [sys.executable, "tools/check_docs.py"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "文档口径校验通过" in proc.stdout
