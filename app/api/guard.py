"""统一 token 鉴权入口（A4 权限治理）。

Agent Link 全部端点的鉴权收口到本模块：

- ``extract_token(request)``：从 ``X-Kwey-Token``（优先）或 ``Authorization: Bearer`` 提取。
- ``require_token(request, required_role="read")``：REST 端点统一鉴权，返回脱敏记录
  ``{"role","name","created"}``；无 / 无效 token → 401，权限不足 → 403，
  vault 未打开 → 400（token 库存于 vault 内，属前置条件）。
- ``require_write_token``（``guard_write_routes`` 在应用装配处把它统一挂到
  没有校验的写路由上；例外见 ``WRITE_ROUTES_WITHOUT_TOKEN``）：写端点依赖。
- ``require_read_token``（``guard_read_routes`` 在应用装配处把它统一挂到
  没有校验的 ``/api/*`` 读路由上；例外见 ``READ_ROUTES_WITHOUT_TOKEN``）：读端点依赖。
  用 POST 传参的只读接口（``READ_ROUTES_VIA_POST``）同样挂 ``require_read_token``。
- ``verify_ws_token(token, required_role="read")``：WebSocket 握手专用（浏览器无法带
  自定义 header，token 经 query 参数传入）；失败同样抛 ``HTTPException``，
  由接线方 try/except 后发错误帧并 close（集成卡补丁见 A4 报告）。

错误统一 ``fastapi.HTTPException``，由 server.py 异常处理器包装为 ``{code,data,message}``。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute

from app.agent.auth import TokenStore
from app.api import deps

_BEARER_PREFIX = "bearer "


def extract_token(request: Request) -> str:
    """从请求头提取 token；优先级 X-Kwey-Token > Authorization: Bearer <token>。"""
    token = (request.headers.get("X-Kwey-Token") or "").strip()
    if token:
        return token
    auth = (request.headers.get("Authorization") or "").strip()
    if auth[:7].lower() == _BEARER_PREFIX:
        return auth[7:].strip()
    return ""


def _store() -> TokenStore:
    """当前 vault 的 TokenStore（无内存态，每次轻量实例；共享全局锁见 auth.py）。"""
    vault = deps.require_vault()  # vault 未打开 → 400，先于鉴权（无库可查）
    return TokenStore(Path(vault.paths.root))


def require_token(request: Request, required_role: str = "read") -> Dict[str, Any]:
    """REST 端点统一鉴权：命中返回脱敏记录（role/name/created），否则抛 401/403。"""
    return _store().verify(extract_token(request), required_role)


def require_read_token(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖形式（read 级）：笔记/文件读端点统一挂载。

    单独成函数是为了让测试可以通过 ``app.dependency_overrides`` 精确替换这一层，
    而不影响 Agent Link 端点自身的 401/403 契约测试。
    """
    return require_token(request, "read")


def require_write_token(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖形式（write 级）：笔记/文件写端点统一挂载。"""
    return require_token(request, "write")


def verify_ws_token(token: str, required_role: str = "read") -> Dict[str, Any]:
    """WebSocket 握手鉴权：token 来自 query 参数（或首帧），无 Request 对象。

    vault 未打开 → 400；无 / 无效 token → 401；权限不足 → 403。
    WS 端点内应 try/except：accept 后 ``send_json({"event":"error","code":<status>})``
    再 ``close(code=4401/4403)``（补丁片段见 A4 报告，本卡不改 ws.py）。
    """
    return _store().verify((token or "").strip(), required_role)


# ------------------------------------------------------------------ 接口统一校验
#: 会改变状态的 HTTP 方法；与 server.py 跨源写入防护的口径一致。
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
#: 只读取不改变状态的方法；``/api/*`` 默认要求 read 级及以上令牌。
READ_METHODS = frozenset({"GET"})

#: 不挂写令牌校验的写路由（按方法属于写操作）：路径 → 保持开放的理由。
#: 新增条目必须写明理由；``tests/test_write_auth.py`` 逐条核对这些路由不带令牌仍可用。
#: 不挂读令牌校验的读路由：只允许「打开知识库 / 签出令牌之前」本地界面必须可用的接口。
#: 新增条目必须写明理由；``tests/test_read_auth.py`` 逐条核对这些路由不带令牌仍可用。
READ_ROUTES_WITHOUT_TOKEN: Dict[str, str] = {
    "/api/health": "启动探活与桌面壳复用判定，页面引导阶段先于令牌",
    "/api/vaults/recent": "选择知识库层在打开知识库前展示最近列表，此时签不出令牌",
}

WRITE_ROUTES_WITHOUT_TOKEN: Dict[str, str] = {
    # 令牌库保存在知识库内，打开知识库之前签不出任何令牌，下面两条必须保持开放。
    "/api/vault/open": "打开知识库本身，此前没有令牌可用",
    "/api/vault/inspect": "打开前的只读预检（文件数、是否盘根），不写任何数据",
    # 「最近知识库」列表存放在用户目录而不是知识库内，未打开知识库时也要能移除记录。
    "/api/vaults/forget": "只删除「最近知识库」里的一条历史记录，不接触知识库内容",
}

#: 用 POST 传参的只读接口：按方法属于写操作，实际只读，不改动知识库里的任何内容。
#: 按「读取 = read 级」挂只读令牌校验（只读令牌即可，写令牌同样放行）。
READ_ROUTES_VIA_POST: Dict[str, str] = {
    "/api/views/query": "只读查询视图，因为参数放请求体才用 POST",
    "/api/image/ocr": "只读识别图片文字，只写 .kwey/ocr 下的派生缓存",
}


def guard_write_routes(*routers: "APIRouter") -> None:
    """给路由里的写操作统一挂上写令牌校验，在应用装配处、``include_router`` 之前调用。

    只处理还没有令牌校验、且不在 ``WRITE_ROUTES_WITHOUT_TOKEN`` 里的写路由；
    ``READ_ROUTES_VIA_POST`` 里的路由改挂只读令牌校验。
    在函数体内自行调用 ``require_token`` 的模块不需要传入。可重复调用。
    """
    for router in routers:
        for route in router.routes:
            if not isinstance(route, APIRoute) or not (route.methods & WRITE_METHODS):
                continue
            # 新版 FastAPI 在注册路由时就已把 router.prefix 并入 path，旧版要在这里补上。
            path = route.path
            if router.prefix and not path.startswith(router.prefix):
                path = router.prefix + path
            if path in WRITE_ROUTES_WITHOUT_TOKEN:
                continue
            guarded = any(
                getattr(dep, "dependency", None) in (require_read_token, require_write_token)
                for dep in route.dependencies
            )
            if guarded:
                continue
            required = require_read_token if path in READ_ROUTES_VIA_POST else require_write_token
            route.dependencies.insert(0, Depends(required))


def guard_read_routes(*routers: "APIRouter") -> None:
    """给 ``/api/*`` 读路由（GET）统一挂上只读令牌校验，在应用装配处调用。

    只处理还没有令牌依赖、且不在 ``READ_ROUTES_WITHOUT_TOKEN`` 里的 ``/api/*`` 读路由；
    非 ``/api/`` 的静态直出（``/file/...``、``/attachments/...``）不在此列。
    在函数体内自行校验的模块也会多一层同级别依赖（更严的角色校验仍在处理函数里）。
    在函数体内自行调用 ``require_token`` 的模块不需要传入。可重复调用。
    """
    for router in routers:
        for route in router.routes:
            if not isinstance(route, APIRoute) or not (route.methods & READ_METHODS):
                continue
            path = route.path
            if router.prefix and not path.startswith(router.prefix):
                path = router.prefix + path
            if not path.startswith("/api/") or path in READ_ROUTES_WITHOUT_TOKEN:
                continue
            guarded = any(
                getattr(dep, "dependency", None) in (require_read_token, require_write_token)
                for dep in route.dependencies
            )
            if guarded:
                continue
            route.dependencies.insert(0, Depends(require_read_token))
