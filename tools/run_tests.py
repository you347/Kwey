"""Phase 3：测试分层入口（fast / full / e2e / frontend）。

用法：
    python tools/run_tests.py fast       # 日常改动：核心链路白名单（秒级）
    python tools/run_tests.py full       # 发版前：全量（含性能基准、向量/PDF/OCR 集成）
    python tools/run_tests.py e2e        # 真实浏览器冒烟（自动设 KWAY_E2E=1）
    python tools/run_tests.py frontend   # 静态检查 + E2E 一条命令
    python tools/run_tests.py perf       # 仅性能基准（1000 笔记搜索 ≤200ms 等，约 45s）

fast 套件通过 ``-m`` 与 ``--ignore`` 排除重型/真实进程用例；不改动任何测试文件，
因此不会影响 ``pytest tests/`` 的全量语义。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTEST = [sys.executable, "-m", "pytest"]

# fast 用白名单而不是黑名单：本项目 1600+ 用例每个都重建 vault，
# 黑名单仍会跑满全量（实测 297s）。白名单是「核心链路秒级回归」，
# 完整覆盖由 full 负责。
CORE_FILES = [
    "tests/test_parser.py",           # Markdown 渲染与 XSS 消毒
    "tests/test_vault_service.py",    # 统一写路径
    "tests/test_api_notes.py",        # 笔记 REST
    "tests/test_note_files_auth.py",  # 笔记/文件令牌鉴权
    "tests/test_origin_guard.py",     # 跨源写入防护
    "tests/test_auth_hardening.py",   # Agent Link 鉴权契约
    "tests/test_runtime_context.py",  # 运行时上下文
    "tests/test_extensions.py",       # 核心/扩展边界
    "tests/test_telemetry.py",        # 结构化日志
    "tests/test_frontend_lint.py",    # 前端静态检查
    "tests/test_frontend_units.py",   # 前端纯函数单测（node:test）+ esbuild 打包校验
    "tests/test_docs_consistency.py", # README 数字口径校验
    "tests/test_contract.py",         # Agent 能力契约
    "tests/test_backup.py",           # 整库备份 / 恢复 / 启动自愈
    "tests/test_index_optimizations.py",  # 批量事务 / FTS rowid 映射 / 并发预读
]


def _basetemp(suite: str) -> str:
    """每次用全新的临时根目录，避免 pytest 清理上一批目录触发批量删除拦截。"""
    return str(Path(tempfile.gettempdir()) / f"kwey-pytest-{suite}-{uuid.uuid4().hex[:8]}")


def build(suite: str):
    if suite == "fast":
        cmd = PYTEST + CORE_FILES + ["-q", "-m", "not perf"]
        cmd += ["--basetemp", _basetemp(suite)]
        # conftest 用预建索引模板跳过每个用例的建表 + full_scan（隔离性不变）
        return cmd, {**os.environ, "KWEY_FAST_FIXTURES": "1"}
    if suite == "full":
        cmd = PYTEST + ["tests/", "-q", "--basetemp", _basetemp(suite)]
        return cmd, None
    if suite == "e2e":
        cmd = PYTEST + ["tests/e2e", "-q", "--basetemp", _basetemp(suite)]
        return cmd, {**os.environ, "KWAY_E2E": "1"}
    if suite == "frontend":
        return [sys.executable, "tools/check_frontend.py", "--e2e"], None
    if suite == "perf":
        cmd = PYTEST + ["tests/", "-q", "-m", "perf", "--basetemp", _basetemp(suite)]
        return cmd, None
    raise SystemExit(f"未知套件：{suite}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Kwey 分层测试入口")
    ap.add_argument("suite", choices=["fast", "full", "e2e", "frontend", "perf"])
    args = ap.parse_args()
    cmd, env = build(args.suite)
    print(f"[{args.suite}] " + " ".join(cmd))
    started = time.perf_counter()
    rc = subprocess.run(cmd, cwd=str(ROOT), env=env).returncode
    print(f"[{args.suite}] 用时 {time.perf_counter() - started:.1f}s，退出码 {rc}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
