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
4. 自有模块里每个以 ``/api/`` 开头的字符串（含模板字面量的静态前缀）都必须对应
   后端的一条路由。路由表由 ``app/`` 下的 ``APIRouter(prefix=...)`` 与装饰器静态
   提取，不导入应用；提取是否完整由 tests/test_frontend_lint.py 与真实应用比对。
5. 样式令牌棘轮：``static/css/themes.css`` 之外，每个样式表的「小于 12px 的写死字号
   / 写死的动画时长 / 写死的色值」三项计数不得高于基线（下降视为收口成功）；
   基线里没有的样式表（新文件）三项都必须为 0。只做计数，不改写样式。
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

API_DIR = ROOT / "app"
ROUTER_DEF_RE = re.compile(r"\b(\w+)\s*=\s*APIRouter\(([^)]*)\)", re.S)
ROUTER_PREFIX_RE = re.compile(r"""prefix\s*=\s*["']([^"']*)["']""")
JS_API_RE = re.compile(r"""(["'`])(/api/[^"'`\s]*)\1""")
CSS_DIR = ROOT / "static" / "css"
CSS_TOKEN_FILE = "themes.css"
CSS_DECL_RE = re.compile(r"(?:^|[;{])\s*(font|font-size|transition|animation|[\w-]*-(?:transition|animation)(?:-duration|-delay)?)\s*:\s*([^;}]+)")
CSS_PX_RE = re.compile(r"^(\d*\.?\d+)px(?:/|$)")
CSS_TIME_RE = re.compile(r"(?<![\w.])(\d*\.?\d+)(ms|s)\b")
CSS_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla)\(\s*[\d.]+")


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


def css_strip_comments(src: str) -> str:
    return re.sub(r"/\*.*?\*/", "", src, flags=re.S)


def css_counts(src: str) -> dict:
    """一张样式表里三类写死值的计数：小于 12px 的字号、动画时长、色值。"""
    counts = {"tiny_font": 0, "duration": 0, "color": 0}
    text = css_strip_comments(src)
    for m in CSS_DECL_RE.finditer(text):
        prop, value = m.group(1), m.group(2)
        if prop in ("font", "font-size"):
            # 只认「纯字面量」：calc()、clamp()、var() 里的 px 不算写死字号
            tokens = value.split() if prop == "font" else [value.strip()]
            for token in tokens:
                px = CSS_PX_RE.match(token)
                if px and float(px.group(1)) < 12:
                    counts["tiny_font"] += 1
        else:
            counts["duration"] += sum(1 for t in CSS_TIME_RE.finditer(value) if float(t.group(1)) > 0)
    counts["color"] = len(CSS_COLOR_RE.findall(text))
    return counts


def css_state():
    """各样式表的三类计数；令牌文件本身除外。"""
    return {
        path.relative_to(ROOT).as_posix(): css_counts(path.read_text(encoding="utf-8", errors="replace"))
        for path in sorted(CSS_DIR.rglob("*.css"))
        if path.name != CSS_TOKEN_FILE
    }


def css_regressions(state: dict, baseline: dict) -> list:
    errors = []
    labels = {"tiny_font": "小于 12px 的写死字号", "duration": "写死的动画时长", "color": "写死的色值"}
    for rel, counts in state.items():
        old = baseline.get(rel, {})
        for key, label in labels.items():
            before = old.get(key, 0)
            if counts[key] > before:
                errors.append(f"{label}增长 {rel}（{key}）: {before} → {counts[key]}")
    return errors


def api_routes():
    """后端 /api 路由集合：按文件把 ``APIRouter(prefix=...)`` 与同名装饰器拼起来。"""
    routes = set()
    for path in sorted(API_DIR.rglob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for router in ROUTER_DEF_RE.finditer(text):
            name, body = router.group(1), router.group(2)
            prefix = ROUTER_PREFIX_RE.search(body)
            base = (prefix.group(1) if prefix else "").rstrip("/")
            decorator = re.compile(r"@" + re.escape(name) + r"\.(?:get|post|put|delete|patch)\(\s*[\"']([^\"']*)[\"']")
            for route in decorator.finditer(text):
                full = (base + route.group(1)).rstrip("/")
                if full.startswith("/api/"):
                    routes.add(full)
    return routes


def api_literals(files):
    """自有模块里以 /api/ 开头的字符串：``(文件, 行号, 原文)``。"""
    found = []
    for path in files:
        src = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT).as_posix()
        for m in JS_API_RE.finditer(src):
            found.append((rel, src.count("\n", 0, m.start()) + 1, m.group(2)))
    return found


def unknown_api_paths(literals, routes):
    """返回界面上引用、但后端没有声明的接口路径。

    完整字面量按整条路径匹配（路由里的 ``{参数}`` 匹配任意一段）；没有整条匹配时，
    只要存在以它为前缀的路由也接受（对应「基础路径 + 拼接」的写法）。带 ``${}``、
    查询串或以 ``/`` 结尾的只取静态前缀，按前缀匹配。
    """
    patterns = [
        re.compile("^" + "/".join("[^/]+" if seg.startswith("{") else re.escape(seg) for seg in r.split("/")) + "$")
        for r in routes
    ]
    unknown = []
    for rel, line, raw in literals:
        text = raw.split("${", 1)[0].split("?", 1)[0].split("#", 1)[0].rstrip("/")
        ok = any(p.match(text) for p in patterns) or any(r.startswith(text + "/") for r in routes)
        if not ok:
            unknown.append(f"{rel}:{line} {raw}")
    return unknown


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
        "css": css_state(),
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

    literals = api_literals(files)
    unknown_paths = unknown_api_paths(literals, api_routes())
    for item in unknown_paths:
        errors.append(f"界面引用了不存在的接口 {item}")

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
        errors.extend(css_regressions(state["css"], baseline.get("css", {})))

    kinds = {}
    for s in sinks:
        kinds[s["kind"]] = kinds.get(s["kind"], 0) + 1
    css_total = {
        key: sum(counts[key] for counts in state["css"].values())
        for key in ("tiny_font", "duration", "color")
    }
    print(
        f"前端静态检查：{len(files)} 个 ES module，{state['total_sinks']} 处 DOM sink "
        f"（{', '.join(f'{k}={v}' for k, v in sorted(kinds.items()))}），"
        f"{len(literals)} 处接口路径；样式表 {len(state['css'])} 张，"
        f"写死的小字号 {css_total['tiny_font']}、动画时长 {css_total['duration']}、色值 {css_total['color']}"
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
    print("检查通过：语法无误、sink 未增长、无新增未确认插值、接口路径均有对应路由")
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
