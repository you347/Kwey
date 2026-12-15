"""FastAPI 应用工厂：路由注册、统一响应包装、静态托管、CORS、生命周期。"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api import deps
from app.api.guard import guard_read_routes, guard_write_routes
from app.api.ws import hub
from app.paths import PathError
from app.runtime import resource_root
from app.runtime_context import RUNTIME
from app.telemetry import log_event

logger = logging.getLogger("kwey.server")

# 冻结包内 static/ 随包解压到 _MEIPASS，源码运行即项目根；两种形态统一由 runtime 解析。
STATIC_DIR = resource_root() / "static"

PROJECT_ROOT = resource_root()


def _ok(code: int, data=None, message: str = "ok") -> JSONResponse:
    return JSONResponse({"code": code, "data": data, "message": message})


def _forbidden(message: str) -> JSONResponse:
    """跨源写入拒绝：标准信封 {code:403,data:null,message}，HTTP 403。"""
    return JSONResponse({"code": 403, "data": None, "message": message}, status_code=403)


# ---------------------------------------------------------------- 跨源写入防护
# 会改变状态的 HTTP 方法；GET/HEAD/OPTIONS 不在此列（只读，不产生写入）。
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# 本机回环主机名：浏览器通过 127.0.0.1 / localhost / [::1] 访问 Kwey 均视为同源。
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _header_host(value: Optional[str]) -> str:
    """从 Host / Origin / Referer 中提取小写主机名（去端口、去 userinfo、拆 IPv6）。

    - ``127.0.0.1:17630`` → ``127.0.0.1``
    - ``http://localhost:17630`` → ``localhost``
    - ``http://[::1]:17630`` → ``::1``
    - 非法 / 空值 → ``""``（随后被白名单拒绝）
    """
    if not value:
        return ""
    raw = value.strip()
    if "://" in raw:
        raw = urlsplit(raw).netloc or ""
    raw = raw.rsplit("@", 1)[-1]  # 防御 userinfo@host 形式
    if raw.startswith("["):  # IPv6：保留方括号内内容
        end = raw.find("]")
        return raw[1:end].lower() if end != -1 else raw[1:].lower()
    if raw.count(":") == 1:  # host:port（裸 IPv6 含多个冒号，不在此拆分）
        raw = raw.split(":", 1)[0]
    return raw.lower()


def _trusted_hosts(request: Request) -> set:
    """可信主机集合 = 回环名 + 当前 ASGI 实际绑定主机（TestClient 的 testserver 亦在此）。"""
    hosts = set(_LOOPBACK_HOSTS)
    server = request.scope.get("server") or ()
    if server and server[0]:
        hosts.add(_header_host(str(server[0])))
    return hosts


def create_app(
    initial_vault: Optional[str] = None,
    start_watcher: bool = False,
    desktop: bool = False,
    resume_last: bool = False,
) -> FastAPI:
    """创建 FastAPI 应用。

    Args:
        initial_vault: 启动即打开的 vault 绝对路径（--vault 参数）。
        start_watcher: 是否随 vault 打开启动文件监听（桌面/server 正常运行 True）。
        desktop: 是否桌面原生窗口模式。桌面模式额外提供 pywebview 原生确认桥
            （快速路径）；浏览器模式走决策端点的两步确认。两条路径共用同一
            一次性 grant 与 VaultService 写入链路。
        resume_last: 未显式指定 initial_vault 时，是否自动恢复最近一条可用 vault。
            仅真实启动（main.py）开启；测试/嵌入调用默认 False，避免触碰开发者
            本机真实历史。
    """

    deps.set_runtime_mode("desktop" if desktop else "server")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # 供 /api/health 暴露服务生命周期：复用判定必须拒绝“已关闭但端口仍被占用”的实例
        _app.state.lifecycle = "running"
        # WS 出口订阅 EventBus（EventBus 实例随 vault 创建/重建，故在 init 后订阅）
        hub.setup()
        # 决策顺序：显式 initial_vault → resume_last 恢复最近一条 → 保持未打开
        root: Optional[Path] = None
        if initial_vault:
            candidate = Path(initial_vault).resolve()
            if candidate.is_dir():
                root = candidate
            else:
                logger.warning("指定的 vault 不存在: %s", candidate)
        if root is None and resume_last:
            from app.vault.registry import VaultRegistry

            try:
                last = VaultRegistry().last_path()
            except Exception:  # noqa: BLE001 —— 历史读取失败视为无历史
                last = None
            if last:
                candidate = Path(last).resolve()
                if candidate.is_dir():
                    root = candidate
                else:
                    logger.warning("上次的 vault 不存在，跳过自动恢复: %s", candidate)

        if root is not None:
            try:
                deps.init_services(root, open_now=True)
                hub.bind_eventbus()
                if start_watcher:
                    deps.get_vault().start_watcher()
                # A0 值班：Timer / worker / EventBus 订阅（启动补跑在首轮 tick）
                deps.start_duty()
                # F2：启动补推 + 排定定时器（内部 daemon 线程，非阻塞）
                start_autopush()
                # 打开成功即记入最近历史
                from app.vault.registry import VaultRegistry
                VaultRegistry().record(str(root))
            except Exception:  # noqa: BLE001 —— 打开失败降级为“首次使用”，不阻断启动
                logger.exception("自动打开 vault 失败，继续以未打开状态启动: %s", root)
                try:
                    hub.bind_eventbus()
                except Exception:  # noqa: BLE001
                    pass
        else:
            hub.bind_eventbus()
        yield
        _app.state.lifecycle = "closing"
        stop_autopush()   # F2：停掉自动推送定时器，避免退出后残留线程
        deps.stop_duty()  # 停 worker、解绑旧 bus、bump generation
        deps.reset_services()

    app = FastAPI(title="Kwey", version=__version__, lifespan=lifespan)
    app.state.lifecycle = "starting"
    # Phase 3：运行时上下文代理（属性访问永远落到当前 context，不缓存旧 vault 实例）
    app.state.runtime = RUNTIME

    # ---------------------------------------------------------- 统一响应包装
    @app.exception_handler(StarletteHTTPException)
    async def http_exc_handler(_request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            {"code": exc.status_code, "data": None, "message": str(exc.detail)},
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            {"code": 400, "data": None, "message": f"参数错误: {exc.errors()[:3]}"},
            status_code=400,
        )

    @app.exception_handler(PathError)
    async def path_error_handler(_request: Request, exc: PathError):
        return JSONResponse({"code": 400, "data": None, "message": str(exc)}, status_code=400)

    @app.exception_handler(Exception)
    async def generic_handler(_request: Request, exc: Exception):
        logger.exception("未处理异常")
        # 不把内部异常细节（路径/堆栈/SQL）回给客户端，详情只落服务端日志
        return JSONResponse(
            {"code": 500, "data": None, "message": "内部错误，详情见服务端日志"},
            status_code=500,
        )

    # ---------------------------------------------------------- 跨源写入防护
    @app.middleware("http")
    async def _origin_guard(request: Request, call_next):
        """阻断浏览器跨源写入：仅校验会改状态的方法，curl / CLI / MCP 无 Origin 时放行。

        规则（Host 与 Origin/Referer 的主机名都必须属于本机可信集合）：
        - Host 非回环 / 非实际绑定主机 → 403；
        - 有 Origin 且其 host 不可信 → 403；
        - 无 Origin 但有 Referer 且其 host 不可信 → 403；
        - 两者都没有 → 放行（非浏览器客户端；跨源写入风险只存在于浏览器）。
        """
        if request.method in _MUTATING_METHODS and request.url.path.startswith("/api/"):
            allowed = _trusted_hosts(request)
            host = _header_host(request.headers.get("host"))
            if host not in allowed:
                return _forbidden(f"拒绝写入：Host 不受信任（{host or '空'}）")
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            if origin:
                origin_host = _header_host(origin)
                if origin_host not in allowed:
                    return _forbidden(f"拒绝跨源写入：Origin 不受信任（{origin_host or '空'}）")
            elif referer:
                referer_host = _header_host(referer)
                if referer_host not in allowed:
                    return _forbidden(f"拒绝跨源写入：Referer 不受信任（{referer_host or '空'}）")
        return await call_next(request)

    # ---------------------------------------------------------- 结构化请求日志
    @app.middleware("http")
    async def _telemetry_middleware(request: Request, call_next):
        """按模块记录 /api/* 的耗时与状态；慢请求单独留痕，便于定位卡顿。

        健康检查与静态资源不采样（前者高频、后者无诊断价值）；日志写入异常
        由 log_event 内部吞掉，绝不影响响应。
        """
        path = request.url.path
        if not path.startswith("/api/") or path == "/api/health":
            return await call_next(request)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            parts = path.split("/")
            caller = parts[2] if len(parts) > 2 else "misc"
            log_event("http", "request", caller=caller, method=request.method,
                      path=path, status=status, ok=status < 400, duration_ms=elapsed)
            if elapsed >= 1000:
                log_event("http", "slow_request", caller=caller, method=request.method,
                          path=path, duration_ms=elapsed)

    # ---------------------------------------------------------- 路由注册
    from app.api.routes_system import router as system_router
    from app.api.routes_system import static_router
    from app.api.routes_vaults import router as vaults_router
    from app.api.routes_notes import router as notes_router
    from app.api.routes_files import router as files_router
    from app.api.routes_search import router as search_router
    from app.api.routes_graph import router as graph_router
    from app.api.routes_trash import router as trash_router
    from app.api.routes_templates import router as templates_router
    from app.api.routes_export import router as export_router
    from app.api.routes_preview import router as preview_router
    from app.api.routes_plain import router as plain_router
    from app.api.routes_docx import router as docx_router
    from app.api.routes_image import router as image_router
    from app.api.ws import router as ws_router
    # ---- M2 Agent Link（四卡并行产出，统一在此注册） ----
    from app.api.routes_agent import router as agent_router
    from app.api.routes_mcp import router as mcp_router
    from app.api.routes_organize import router as organize_router
    from app.api.routes_history import router as history_router
    from app.api.routes_provider import router as provider_router
    from app.api.routes_pulse import router as pulse_router
    from app.api.routes_chat import router as chat_router
    # ---- Wave A 并行卡（A4-A8）：编译 / 记忆 / 上下文 ----
    from app.api.routes_compile import router as compile_router
    from app.api.routes_memory import router as memory_router
    from app.api.routes_context import router as context_router
    from app.api.routes_autopush import router as autopush_router
    from app.api.routes_autopush import start_autopush, stop_autopush
    # ---- Wave A 第二批（C1-C6）：Canvas / 周期 / 插件 / 主题 / RAG / 复习 / 剪藏 ----
    from app.api.routes_canvas import router as canvas_router
    from app.api.routes_periodic import router as periodic_router
    from app.api.routes_plugins import router as plugins_router
    from app.api.routes_theme import router as theme_router
    from app.api.routes_rag import router as rag_router
    from app.api.routes_review import router as review_router
    from app.api.routes_clip import router as clip_router
    from app.api.routes_import import router as import_router
    from app.api.routes_views import router as views_router
    from app.api.routes_vector import router as vector_router
    from app.api.routes_update import router as update_router
    from app.api.routes_health import router as health_router
    from app.api.routes_inbox import router as inbox_router
    from app.api.routes_provenance import router as provenance_router
    from app.api.routes_freshness import router as freshness_router
    from app.api.routes_duty import router as duty_router
    from app.api.routes_session import router as session_router
    from app.api.routes_telemetry import router as telemetry_router
    from app.api.routes_extensions import router as extensions_router
    from app.api.routes_backup import router as backup_router
    from app.api.routes_usage import router as usage_router

    # 写接口统一令牌校验：这些模块的写路由原本没有校验，在装配处统一挂上 write 级
    # 令牌依赖；在函数体内自行校验的模块不必列入，保持开放的路由及理由见
    # guard.WRITE_ROUTES_WITHOUT_TOKEN；用 POST 传参的只读接口改挂只读令牌
    # （guard.READ_ROUTES_VIA_POST）。
    guard_write_routes(
        canvas_router, docx_router, graph_router, health_router, history_router,
        image_router, plain_router, plugins_router, provenance_router, review_router,
        search_router, system_router, templates_router, trash_router, vaults_router,
        vector_router, views_router, backup_router, usage_router,
    )
    # 读接口统一令牌校验：全部 /api/* GET 默认要求 read 级及以上令牌；打开知识库
    # 之前必须可用的 /api/health、/api/vaults/recent 保持开放（见 guard.READ_ROUTES_WITHOUT_TOKEN）。
    guard_read_routes(
        system_router, vaults_router, notes_router, files_router, search_router,
        graph_router, trash_router, templates_router, export_router, preview_router,
        plain_router, docx_router, image_router, agent_router, mcp_router,
        organize_router, history_router, provider_router, pulse_router, chat_router,
        compile_router, memory_router, context_router, autopush_router, canvas_router,
        periodic_router, plugins_router, theme_router, rag_router, review_router,
        clip_router, import_router, views_router, vector_router, update_router,
        health_router, inbox_router, provenance_router, freshness_router, duty_router,
        session_router, telemetry_router, extensions_router, backup_router,
        usage_router,
    )

    app.include_router(system_router)
    app.include_router(vaults_router)   # 最近知识库（/api/vaults/recent、/forget）
    app.include_router(static_router)
    app.include_router(notes_router)
    app.include_router(files_router)
    app.include_router(search_router)
    app.include_router(graph_router)
    app.include_router(trash_router)
    app.include_router(templates_router)
    app.include_router(export_router)
    app.include_router(preview_router)
    app.include_router(plain_router)   # txt/csv 纯文本写回
    app.include_router(docx_router)    # docx 富文本编辑写回（自动备份）
    app.include_router(image_router)   # 图片基础编辑 + 本地 OCR
    app.include_router(ws_router)
    app.include_router(agent_router)
    app.include_router(mcp_router)   # MCP Streamable HTTP（POST /api/agent/mcp）
    app.include_router(organize_router)
    app.include_router(history_router)
    app.include_router(provider_router)
    app.include_router(pulse_router)
    app.include_router(chat_router)
    app.include_router(compile_router)
    app.include_router(memory_router)
    app.include_router(context_router)
    app.include_router(autopush_router)   # F2 每日自动推送
    app.include_router(canvas_router)
    app.include_router(periodic_router)
    app.include_router(plugins_router)
    app.include_router(theme_router)
    app.include_router(rag_router)
    app.include_router(review_router)
    app.include_router(clip_router)
    app.include_router(import_router)   # P0 库导入（Obsidian / Markdown）
    app.include_router(views_router)    # Bases 式结构化视图
    app.include_router(vector_router)   # 语义检索（模型下载/重建/试查）
    app.include_router(update_router)   # 版本检查（告知式更新）
    app.include_router(health_router)   # 知识体检
    app.include_router(inbox_router)    # 快速捕获 + AI 收件箱
    app.include_router(provenance_router)  # 写入溯源（读 / 人工审阅）
    app.include_router(freshness_router)   # P2-D 知识保鲜（只读状态 / 替代路径）
    app.include_router(duty_router)        # A0 值班（职责 / 提案 / 审批 / 暂停）
    app.include_router(session_router)     # C 会话蒸馏草案（预览 / 确认落地）
    app.include_router(telemetry_router)   # 前端错误上报 → 结构化日志
    app.include_router(extensions_router)  # 核心/扩展边界清单与开关
    app.include_router(backup_router)      # 整库备份 / 恢复（zip + 校验和）
    app.include_router(usage_router)       # 本地使用指标（事件 + 汇总，不上传）

    # ---------------------------------------------------------- 静态托管
    @app.middleware("http")
    async def _no_cache_static(request: Request, call_next):
        """本地软件随版本更新 JS/CSS：静态资源禁强缓存，避免浏览器显示旧界面。"""
        response = await call_next(request)
        if request.url.path.startswith("/static/") or request.url.path == "/":
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(str(STATIC_DIR / "index.html"), media_type="text/html; charset=utf-8")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        """浏览器默认会请求 /favicon.ico：复用桌面窗口图标，避免 404 噪声。"""
        icon = STATIC_DIR / "icons" / "kwey.ico"
        if not icon.is_file():
            return Response(status_code=204)
        return FileResponse(str(icon), media_type="image/x-icon")

    return app
