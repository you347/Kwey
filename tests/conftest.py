"""pytest fixtures：临时 vault（中文文件名/嵌套目录/frontmatter 样例）+ TestClient。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.api import deps  # noqa: E402
from app.server import create_app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _isolate_vault_history():
    """把最近知识库历史指向临时文件，避免测试写入用户 %LOCALAPPDATA%\\Kwey\\vaults.json。"""
    fd, path = tempfile.mkstemp(prefix="kwey-vaults-", suffix=".json")
    os.close(fd)
    os.unlink(path)  # 交给 registry 自行创建
    prev = os.environ.get("KWEY_VAULTS_FILE")
    os.environ["KWEY_VAULTS_FILE"] = path
    try:
        yield path
    finally:
        if prev is None:
            os.environ.pop("KWEY_VAULTS_FILE", None)
        else:
            os.environ["KWEY_VAULTS_FILE"] = prev
        try:
            os.unlink(path)
        except OSError:
            pass


@pytest.fixture(scope="session", autouse=True)
def _isolate_backups_dir(tmp_path_factory):
    """整库备份默认写在用户数据目录：测试统一重定向到临时目录，绝不碰真实用户备份。"""
    prev = os.environ.get("KWEY_BACKUPS_DIR")
    path = tmp_path_factory.mktemp("kwey-backups")
    os.environ["KWEY_BACKUPS_DIR"] = str(path)
    try:
        yield path
    finally:
        if prev is None:
            os.environ.pop("KWEY_BACKUPS_DIR", None)
        else:
            os.environ["KWEY_BACKUPS_DIR"] = prev

WELCOME = """---
title: 欢迎
tags: [入门/指南]
created: 2026-11-12T10:00:00+08:00
自定义: 保留我
---

# 欢迎

这是 #入门/首页 笔记。
链接到 [[2026计划]]，也链接 [[2026计划|新年计划]]。
嵌入 ![[欢迎]] 自身用于测试。
"""

PLAN = """---
tags: [读书/2026]
---

# 2026 计划

见 [[欢迎]] 与 [[欢迎|入口]]。
嵌入 ![[欢迎]] 与图片 ![[pic.png]]。
"""

MEETING = """# 会议记录

今天讨论了 2026计划 但没有建链。
行内标签 #工作/周会
"""


# fast 套件由 tools/run_tests.py 设置该变量：启用「预建索引模板」加速路径。
# 全量 pytest / CI full 不设置，保持原来的逐用例新建空目录行为，零回归。
FAST_DB_TEMPLATE = os.environ.get("KWEY_FAST_FIXTURES") == "1"


def _write_vault_files(root: Path) -> None:
    """结构化样例：模板与常规 fixture 共用同一份写盘逻辑。"""
    (root / "notes" / "读书").mkdir(parents=True)
    (root / "notes" / "工作").mkdir(parents=True)
    (root / "attachments").mkdir()
    (root / "欢迎.md").write_text(WELCOME, encoding="utf-8")
    (root / "notes" / "读书" / "2026计划.md").write_text(PLAN, encoding="utf-8")
    (root / "notes" / "工作" / "会议记录.md").write_text(MEETING, encoding="utf-8")
    (root / "attachments" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")


@pytest.fixture(scope="session")
def _vault_template(tmp_path_factory) -> Path:
    """预建一份含完整索引的 vault 模板（只建一次，session 级）。

    ``VaultService.open_vault()`` 在 ``index_ready_at`` 存在时只做
    ``restore_graph``，不重扫附件 / OCR；因此复制这份模板可省掉每个用例的
    SQLite 建表与 full_scan。每个用例仍复制到自己独立的 tmp_path 目录，
    磁盘隔离与逐用例新建完全一致。
    """
    root = tmp_path_factory.mktemp("kwey-vault-template") / "我的知识库"
    _write_vault_files(root)
    deps.init_services(root, open_now=True)
    deps.reset_services()  # 关闭连接，让 WAL 合并回主库文件
    return root


@pytest.fixture
def vault_dir(tmp_path: Path, request) -> Path:
    """结构化临时 vault（每个用例独立目录）。

    - 欢迎.md（frontmatter：title/tags/created/自定义字段；行内标签；双链；嵌入）
    - notes/读书/2026计划.md（嵌套目录；引用 欢迎；嵌入附件）
    - notes/工作/会议记录.md（未链接提及「2026计划」）
    - attachments/pic.png
    """
    root = tmp_path / "我的知识库"
    if FAST_DB_TEMPLATE:
        template = request.getfixturevalue("_vault_template")
        # 笔记文件直接写（比 Windows 上的整目录 copytree 快约 20ms），
        # 只复制两个已建好表的 SQLite 主库；运行期状态文件不跨用例传递，
        # WAL/SHM 也不复制（模板关闭连接后主库已完整）。
        _write_vault_files(root)
        kwey = root / ".kwey"
        kwey.mkdir(parents=True, exist_ok=True)
        for name in ("index.db", "duty.db"):
            src = template / ".kwey" / name
            if src.is_file():
                shutil.copy2(src, kwey / name)
        return root
    _write_vault_files(root)
    return root


@pytest.fixture
def services(vault_dir: Path):
    """初始化服务族单例（不做 watcher 线程），测试结束清理。"""
    deps.reset_services()
    deps.init_services(vault_dir, open_now=True)
    yield deps
    deps.reset_services()


def install_auth_overrides(app):
    """测试环境跳过「笔记/文件端点」的令牌校验层。

    只覆盖 ``require_read_token / require_write_token`` 两个依赖，Agent Link
    端点仍走真实鉴权（401/403 契约测试不受影响）。鉴权本身由
    ``test_note_files_auth.py`` 用**未覆盖**的 app 单独验证。
    """
    from app.api.guard import require_read_token, require_write_token

    fake = {"role": "admin", "name": "pytest", "created": ""}
    app.dependency_overrides[require_read_token] = lambda: dict(fake)
    app.dependency_overrides[require_write_token] = lambda: dict(fake)
    return app


@pytest.fixture(scope="session")
def _fast_app():
    """快速模式复用同一个 app：避免每个用例重新注册 40+ 路由与中间件。"""
    return install_auth_overrides(create_app())


@pytest.fixture(scope="session")
def _fast_client(_fast_app):
    """复用 HTTP 客户端；请求经 app 读取当前全局 deps，不缓存服务实例。"""
    c = TestClient(_fast_app)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def auth_overrides():
    """``install_auth_overrides`` 本身，供自建 app 的测试夹具请求。

    不要在测试文件里 ``from conftest import install_auth_overrides``：全量收集时
    ``tests/e2e/conftest.py`` 也叫 ``conftest``，按名字导入会拿到错误的那个。
    """
    return install_auth_overrides


@pytest.fixture
def client(services, request):
    """FastAPI TestClient。

    常规模式走完整 lifespan（WS hub 绑定 EventBus、启停 autopush/duty）。
    快速模式复用 session 级 app 并只做请求：``hub.setup()`` 需要运行中的
    事件循环，而 fast 白名单不含任何 WS / 生命周期断言用例。
    """
    if FAST_DB_TEMPLATE:
        app = request.getfixturevalue("_fast_app")
        app.state.lifecycle = "running"
        c = request.getfixturevalue("_fast_client")
        c.cookies.clear()  # 清除跨用例残留，保持请求级隔离
        yield c
        return
    app = install_auth_overrides(create_app())
    with TestClient(app) as c:
        yield c


@pytest.fixture
def vault(services):
    return deps.require_vault()


# ---------------------------------------------------------------- 假时钟 / 假 Provider
class FakeClock:
    """可推进的假时钟；实例本身可调用，直接作为 duty 的 ``clock`` 注入。"""

    def __init__(self, ts: float = 0.0) -> None:
        self.ts = float(ts)

    def __call__(self) -> float:
        return self.ts

    def set(self, ts: float) -> float:
        self.ts = float(ts)
        return self.ts

    def advance(self, seconds: float) -> float:
        self.ts += float(seconds)
        return self.ts


class FakeProvider:
    """OpenAI 协议 Provider 的脚本化替身：按序返回 payload，不联网、不花钱。"""

    def __init__(self, payloads=None, *, configured: bool = True) -> None:
        self.configured = configured
        self.config = {
            "endpoint": "http://stub.local/v1",
            "api_key": "SECRET-KEY",
            "model": "test-model",
            "protocol": "openai",
            "timeout": 30.0,
            "max_context_chars": 12000,
        }
        self.payloads = list(payloads or [])
        self.calls = []

    def chat(self, messages, tools=None, extra_body=None, timeout=None):
        import json as _json

        self.calls.append(
            {
                "messages": messages,
                "tools": tools,
                "extra_body": extra_body,
                "timeout": timeout,
            }
        )
        payload = self.payloads.pop(0) if self.payloads else {}
        content = payload if isinstance(payload, str) else _json.dumps(payload, ensure_ascii=False)
        return {"content": content, "tool_calls": []}


@pytest.fixture
def fake_clock():
    """工厂：``clock = fake_clock(1764000000.0)``，可 ``clock.advance(60)``。"""

    def _make(ts: float = 0.0) -> FakeClock:
        return FakeClock(ts)

    return _make


@pytest.fixture
def fake_provider():
    """工厂：``provider = fake_provider({"items": [...]}, configured=True)``。"""

    def _make(*payloads, configured: bool = True) -> FakeProvider:
        return FakeProvider(payloads, configured=configured)

    return _make

