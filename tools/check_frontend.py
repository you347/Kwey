"""前端静态检查：JS 语法 + 危险 DOM sink 分类 + 基线防膨胀（零第三方依赖）。

无构建链的原生 JS 最容易出现的两类问题：语法错误只到浏览器里才暴露、
innerHTML 越加越多且新加的插值忘了转义。本脚本把两者变成可重复的闸门。

用法：
    python tools/check_frontend.py                  # 常规检查（pytest 也调用）
    python tools/check_frontend.py --report         # 额外打印分类明细
    python tools/check_frontend.py --update-baseline
    python tools/check_frontend.py --e2e            # 顺带跑真实浏览器冒烟集

判定：
1. 自有 ES module（排除 vendored leibox/）全部经 ``node --input-type=module
   --check``；node 缺失时明确报出，不静默放过。
2. ``innerHTML / outerHTML / insertAdjacentHTML / document.write`` 逐处分类：
   cleared（清空）/ static（静态字面量）/ escaped（插值带转义或已消毒来源）/
   dynamic（变量右值，来源需后端保证）/ review（含插值且看不到转义函数）。
3. 与 ``tools/frontend-baseline.json`` 对比：每文件 sink 数不得增长、不得出现
   新的 review 项（数量下降视为收口成功）；``document.write`` 一律禁止。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "static" / "js"
BASELINE = Path(__file__).with_name("frontend-baseline.json")
VENDOR_PARTS = {"leibox"}

ASSIGN_RE = re.compile(r"\.(innerHTML|outerHTML)\s*=\s*")
OTHER_SINK_RE = re.compile(r"insertAdjacentHTML\s*\(|document\.write\s*\(")
ESCAPERS = ("escapeHtml", "escapeText", "escapeAttr", "sanitize", "bleach", "icon(", "data.html", "res.html")


def js_files():
    return sorted(
        p for p in JS_DIR.rglob("*.js")
        if not (set(p.relative_to(JS_DIR).parts) & VENDOR_PARTS)
    )


def rhs_of(src: str, start: int) -> str:
    """从赋值号后取到右值结束（分号或语句换行），忽略字符串内的分号。"""
    i = start
    quote = None
    depth = 0
    while i < len(src):
        c = src[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(0, depth - 1)
        elif c == ";" and depth == 0:
            break
        elif c == "\n" and depth == 0:
            break
        i += 1
    return src[start:i]


def classify(rhs: str) -> str:
    text = rhs.strip()
    if text.startswith(("''", '""')) and len(text) <= 3:
        return "cleared"
    if "${" not in text:
        return "static" if text.startswith(("'", '"', "`")) else "dynamic"
    if any(fn in text for fn in ESCAPERS):
        return "escaped"
    return "review"


def fingerprint(kind: str, text: str) -> str:
    """内容指纹：不受「文件上方插入一行」造成的行号漂移影响。"""
    normalized = re.sub(r"\s+", "", text)
    return hashlib.sha1((kind + "|" + normalized).encode("utf-8")).hexdigest()[:10]


def scan_file(path: Path):
    src = path.read_text(encoding="utf-8", errors="replace")
    rel = path.relative_to(ROOT).as_posix()
    sinks = []
    for m in ASSIGN_RE.finditer(src):
        rhs = rhs_of(src, m.end())
        line = src.count("\n", 0, m.start()) + 1
        sinks.append({
            "file": rel, "line": line, "prop": m.group(1), "kind": classify(rhs),
            "fingerprint": fingerprint(m.group(1), rhs),
        })
    for m in OTHER_SINK_RE.finditer(src):
        line = src.count("\n", 0, m.start()) + 1
        prop = m.group(0).rstrip("(").strip()
        sinks.append({
            "file": rel, "line": line, "prop": prop, "kind": "review",
            "fingerprint": fingerprint(prop, m.group(0)),
        })
    return src, sinks


def check_syntax(path: Path, src: str):
    proc = subprocess.run(
        ["node", "--input-type=module", "--check"],
        input=src, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, (proc.stderr or "").strip()


def build_state(files):
    syntax_errors = []
    sinks = []
    node_missing = False
    pairs = []
    for path in files:
        src, found = scan_file(path)
        sinks.extend(found)
        pairs.append((path, src))

    def _check(pair):
        path, src = pair
        try:
            code, err = check_syntax(path, src)
            return path, code, err, False
        except FileNotFoundError:
            return path, 0, "", True

    # 每个文件启动一个 node 进程；73 个模块串行约 5.8s，并发后约 1s。
    # pool.map 保持输入顺序，错误清单顺序稳定，便于与基线比对。
    workers = min(12, os.cpu_count() or 4)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for path, code, err, missing in pool.map(_check, pairs):
            if missing:
                node_missing = True
            elif code:
                syntax_errors.append((path.relative_to(ROOT).as_posix(), err.splitlines()[:3]))
    per_file = {}
    for s in sinks:
        per_file[s["file"]] = per_file.get(s["file"], 0) + 1
    review_keys = sorted(
        f'{s["file"]}:{s["fingerprint"]}' for s in sinks if s["kind"] == "review"
    )
    forbidden = [s for s in sinks if s["prop"] == "document.write"]
    return {
        "total_sinks": len(sinks),
        "per_file": per_file,
        "review_keys": review_keys,
        "syntax_files": len(files),
    }, syntax_errors, node_missing, sinks, forbidden


def main() -> int:
    ap = argparse.ArgumentParser(description="Kwey 前端静态检查")
    ap.add_argument("--report", action="store_true", help="打印分类明细")
    ap.add_argument("--update-baseline", action="store_true", help="重写基线快照")
    ap.add_argument("--e2e", action="store_true", help="额外跑真实浏览器冒烟集")
    args = ap.parse_args()

    files = js_files()
    state, syntax_errors, node_missing, sinks, forbidden = build_state(files)
    if args.update_baseline:
        BASELINE.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"基线已更新：{BASELINE.relative_to(ROOT)}（{state['total_sinks']} 处 sink / {len(files)} 个模块）")
        return 0

    errors = []
    if node_missing:
        errors.append("未找到 node，无法执行 ES module 语法检查（请安装 Node.js）")
    for rel, lines in syntax_errors:
        errors.append(f"JS 语法错误 {rel}: {' | '.join(lines)}")
    if forbidden:
        errors.append(f"禁用 document.write：{forbidden}")

    if not BASELINE.is_file():
        errors.append("缺少 tools/frontend-baseline.json，请先跑 --update-baseline")
    else:
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        old_files = baseline.get("per_file", {})
        for rel, count in state["per_file"].items():
            if count > old_files.get(rel, 0):
                errors.append(f"危险 DOM sink 增长 {rel}: {old_files.get(rel, 0)} → {count}")
        new_reviews = sorted(set(state["review_keys"]) - set(baseline.get("review_keys", [])))
        if new_reviews:
            loc = {
                f'{s["file"]}:{s["fingerprint"]}': f'{s["file"]}:{s["line"]}'
                for s in sinks
            }
            errors.append("新增未确认的插值 sink：" + ", ".join(loc.get(k, k) for k in new_reviews[:12]))

    kinds = {}
    for s in sinks:
        kinds[s["kind"]] = kinds.get(s["kind"], 0) + 1
    print(
        f"前端静态检查：{len(files)} 个 ES module，{state['total_sinks']} 处 DOM sink "
        f"（{', '.join(f'{k}={v}' for k, v in sorted(kinds.items()))}）"
    )
    if args.report:
        for s in sinks:
            if s["kind"] in {"review", "dynamic"}:
                print(f"  [{s['kind']}] {s['file']}:{s['line']} {s['prop']}")
    if errors:
        print("检查未通过：", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 1
    print("检查通过：语法无误、sink 未增长、无新增未确认插值")
    rc = 0
    if args.e2e:
        sys.stdout.flush()  # 子进程直接继承 stdout，先冲掉缓冲保证输出顺序
        env = {**os.environ, "KWAY_E2E": "1"}
        rc = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/e2e", "-q"], cwd=str(ROOT), env=env
        ).returncode
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
