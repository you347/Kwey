"""文档口径校验：README 中的关键数字必须与仓库实际一致。

校验项（均为可机械计算的量）：
- 前端自有 ES module 数（复用 tools/check_frontend.py 的 js_files 口径）
- MCP 工具数（app/agent/registry.py 中 kwey.* 标识去重）
- fast 套件白名单文件数（tools/run_tests.py 的 CORE_FILES）
- 真实浏览器 E2E 用例数（tests/e2e/ 下 def test_ 数量）

用法：
    python tools/check_docs.py
退出码：0 全部一致；1 存在不一致（逐条打印期望与实际）。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def actual_counts() -> dict:
    checker = _load("tools/check_frontend.py", "kwey_check_frontend")
    runner = _load("tools/run_tests.py", "kwey_run_tests")

    registry_src = (ROOT / "app" / "agent" / "registry.py").read_text(encoding="utf-8")
    tools = set(re.findall(r'"(kwey\.[a-z_.]+)"', registry_src))

    e2e = 0
    for p in sorted((ROOT / "tests" / "e2e").glob("*.py")):
        e2e += len(re.findall(r"^\s*def test_", p.read_text(encoding="utf-8"), re.M))

    return {
        "modules": len(checker.js_files()),
        "tools": len(tools),
        "core_files": len(runner.CORE_FILES),
        "e2e": e2e,
    }


def expected_phrases(counts: dict) -> list[tuple[str, str]]:
    m, t, c, e = counts["modules"], counts["tools"], counts["core_files"], counts["e2e"]
    return [
        (f"{m} 个自有 ES Module", "目录说明 js/ 模块数"),
        (f"检查 {m} 个自有 ES module", "前端静态检查模块数"),
        (f"{m} 个模块语法检查", "fast 提速段落模块数"),
        (f"，{t} 个工具；", "MCP 工具数"),
        (f"{t} 个工具实现", "Phase 3 工具实现数"),
        (f"{c} 个核心测试文件白名单", "fast 白名单文件数"),
        (f"（{e} 个用例", "E2E 用例数"),
    ]


def check() -> list[str]:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    counts = actual_counts()
    return [
        f"README 缺少或过期：{label} —— 实际应包含 {phrase!r}"
        for phrase, label in expected_phrases(counts)
        if phrase not in readme
    ]


def main() -> int:
    problems = check()
    if problems:
        print("文档口径校验失败：")
        for p in problems:
            print(" -", p)
        return 1
    counts = actual_counts()
    print(
        "文档口径校验通过："
        f"ES module {counts['modules']} / 工具 {counts['tools']} / "
        f"fast 白名单 {counts['core_files']} / E2E {counts['e2e']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
