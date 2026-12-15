"""Phase 2-A：真实浏览器冒烟测试的运行骨架。

设计取舍：
- 起**真实** ``python main.py --server --no-browser --vault <tmp>`` 子进程，
  而不是 TestClient —— 前端资源、WebSocket、静态缓存头都按生产路径走。
- 浏览器用 Playwright 自带的 chromium（缺失时回退系统 Chrome）；
  context 设 ``reduced_motion="reduce"`` 跳过开屏拉链交互，不改动产品代码。
- E2E 属于慢测试：默认全量 pytest 直接 skip，只有 ``KWAY_E2E=1`` 才启动。
  单独跑：``KWAY_E2E=1 python -m pytest tests/e2e -q``。
- 笔记数据经 ``POST /api/note``（VaultService 统一写路径）创建，索引同步增量更新；
  不绕过写路径直接落盘。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENABLED = os.environ.get("KWAY_E2E") == "1"

# 全部放 vault 根目录：文件树默认展开，避免用例先和目录折叠状态耦合。
NOTES = {
    "欢迎.md": "# 欢迎\n\n这是 Kwey 浏览器冒烟测试的起点。\n\n#入门 #kwey/冒烟\n",
    "目标.md": "# 目标\n\n被双链指向的目标笔记。\n",
    "引用.md": "# 引用\n\n链接到 [[目标]] 与 [[不存在的笔记]]，另有标签 #读书/2026。\n",
    "中文 文件名.md": "# 中文文件名\n\n中文、空格都要在树、标签与状态栏里正常显示。\n",
    "改名源.md": "# 改名源\n\n只服务于改名回归用例。\n",
    "改名引用.md": "# 改名引用\n\n这里引用 [[改名源]]。\n",
    "脚本注入.md": (
        "# 脚本注入\n\n"
        "<script>window.__kwey_xss__ = 1; alert(1)</script>\n\n"
        '<img src=x onerror="alert(1)">\n\n'
        "[危险链接](javascript:alert(1))\n"
    ),
}


def pytest_collection_modifyitems(config, items):
    if ENABLED:
        return
    marker = pytest.mark.skip(reason="真实浏览器 E2E：设置 KWAY_E2E=1 后运行")
    for item in items:
        if "e2e" in str(item.fspath):
            item.add_marker(marker)


def http_json(method: str, url: str, body=None, timeout: float = 5, headers=None):
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=payload, method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def unwrap(resp):
    data = resp.get("data")
    return data if isinstance(data, dict) else resp


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def vault_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("kwey-e2e-vault")


@pytest.fixture(scope="session")
def server(vault_dir):
    if not ENABLED:
        pytest.skip("KWAY_E2E=1 未设置")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "main.py", "--server", "--no-browser",
         "--vault", str(vault_dir), "--port", str(port)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 40
    ready = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            if unwrap(http_json("GET", base + "/api/health", timeout=2)).get("vault"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.25)
    if not ready:
        proc.terminate()
        pytest.fail(f"Kwey 服务未在 40s 内就绪 (port={port}, rc={proc.poll()})")

    # 笔记/文件端点已收口到 write 级令牌：E2E 用 bootstrap 的 admin 令牌准备数据，
    # 浏览器侧则由 api.js 自动注入（app.js 启动时会 bootstrap 并写入 localStorage）。
    boot = http_json("POST", base + "/api/agent/bootstrap", {}, timeout=10)
    auth = {"X-Kwey-Token": boot["data"]["token"]}
    for path, content in NOTES.items():
        resp = http_json(
            "POST", base + "/api/note", {"path": path, "content": content},
            timeout=10, headers=auth,
        )
        assert resp.get("code") == 0, (path, resp)
    # 新库默认是精简预设（仅核心 + 视图）；E2E 覆盖面板/命令等完整功能，显式切回「全部开启」。
    # 精简默认本身由单测 test_extensions 与浏览器实测覆盖。
    preset = http_json(
        "POST", base + "/api/extensions/preset", {"preset": "full"},
        timeout=10, headers=auth,
    )
    assert preset.get("code") == 0 and preset["data"]["disabled"] == []

    yield base

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    try:
        br = pw.chromium.launch(headless=True, args=["--no-sandbox"])
    except Exception:
        br = pw.chromium.launch(headless=True, channel="chrome", args=["--no-sandbox"])
    yield br
    br.close()
    pw.stop()


@pytest.fixture
def dialogs():
    """收集浏览器原生弹窗（XSS 回归用：出现即代表脚本执行了）。"""
    return []


@pytest.fixture
def page(browser, server, dialogs):
    ctx = browser.new_context(
        reduced_motion="reduce",
        viewport={"width": 1440, "height": 900},
    )
    p = ctx.new_page()

    def _on_dialog(d):
        dialogs.append(d.message)
        d.dismiss()

    p.on("dialog", _on_dialog)
    p.goto(server, wait_until="domcontentloaded", timeout=30000)
    p.wait_for_selector("#filetree .tree-row", timeout=20000)
    yield p
    ctx.close()
