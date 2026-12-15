"""把前端静态检查纳入 pytest：每次跑全量测试都会过一遍语法、sink 基线与接口路径闸门。"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_checker():
    spec = importlib.util.spec_from_file_location("kwey_check_frontend", ROOT / "tools" / "check_frontend.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_frontend_static_check():
    proc = subprocess.run(
        [sys.executable, "tools/check_frontend.py"],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")
    assert "检查通过" in proc.stdout


def test_api_route_extractor_matches_app():
    """静态提取的路由表必须与真实应用一致，否则接口路径检查会漏报或误报。"""
    from app.server import create_app

    extracted = _load_checker().api_routes()
    # 新版 FastAPI 延迟展开 include_router，app.routes 里只有占位项；openapi() 会强制展开
    real = {
        path.rstrip("/")
        for path in create_app().openapi()["paths"]
        if path.startswith("/api/")
    }
    assert extracted == real


def test_unknown_api_path_is_reported():
    check = _load_checker().unknown_api_paths
    routes = {"/api/graph/tags", "/api/duty/{id}/run", "/api/session/drafts"}
    # 曾经的真实缺陷：前端请求了不存在的 /api/tags
    assert check([("static/js/editor.js", 163, "/api/tags")], routes) == [
        "static/js/editor.js:163 /api/tags"
    ]
    assert check([("a.js", 1, "/api/graph/tags")], routes) == []
    # 基础路径后拼接、模板字面量、带查询串的写法都按前缀匹配
    assert check([("a.js", 2, "/api/session")], routes) == []
    assert check([("a.js", 3, "/api/duty/${id}/run")], routes) == []
    assert check([("a.js", 4, "/api/session/drafts/")], routes) == []
    assert check([("a.js", 5, "/api/graph/tags?path=x")], routes) == []
    assert check([("a.js", 6, "/api/tag")], routes) == ["a.js:6 /api/tag"]


def test_style_ratchet_counts_only_literals():
    counts = _load_checker().css_counts(
        "/* font-size: 9px；color: #fff —— 注释里的不算 */\n"
        ".a { font-size: 9px; font: 600 10.5px/1.4 var(--font-sans); }\n"
        ".b { font-size: var(--fs-2xs); font-size: calc(var(--font-ui) + 11px); font-size: 12px; }\n"
        ".c { transition: all .18s var(--ease-out); animation: toast-out 0.2s ease forwards;\n"
        "      transition: none; animation-duration: 0s; transition: all var(--dur-2); }\n"
        ".d { color: #abc; background: rgba(0, 0, 0, 0.4); box-shadow: var(--shadow); }\n"
    )
    assert counts == {"tiny_font": 2, "duration": 2, "color": 2}


def test_style_ratchet_blocks_growth():
    regressions = _load_checker().css_regressions
    base = {"static/css/a.css": {"tiny_font": 1, "duration": 2, "color": 3}}
    same = {"static/css/a.css": {"tiny_font": 1, "duration": 2, "color": 3}}
    assert regressions(same, base) == []
    lower = {"static/css/a.css": {"tiny_font": 0, "duration": 0, "color": 1}}
    assert regressions(lower, base) == []
    grown = {"static/css/a.css": {"tiny_font": 2, "duration": 2, "color": 4}}
    errors = regressions(grown, base)
    assert len(errors) == 2 and all("a.css" in e for e in errors)
    # 基线里没有的样式表（新文件）三项都必须为 0
    fresh = {"static/css/new.css": {"tiny_font": 0, "duration": 1, "color": 0}}
    assert regressions(fresh, base) == ["写死的动画时长增长 static/css/new.css（duration）: 0 → 1"]
