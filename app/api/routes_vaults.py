"""最近知识库路由：最近列表 / 移除历史记录。

历史读写全部委托 ``VaultRegistry``；任何注册表异常都降级为“无历史”，
不阻断前端渲染。本模块不接触磁盘上的 vault 目录，``forget`` 只删历史记录。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api import deps
from app.vault.registry import VaultRegistry

router = APIRouter(prefix="/api/vaults", tags=["vaults"])

DEFAULT_LIMIT = 20
MAX_LIMIT = 20


class ForgetVaultRequest(BaseModel):
    path: str = Field(min_length=1)


@router.get("/recent")
async def recent_vaults(limit: int = DEFAULT_LIMIT):
    # 越界按边界截断（不做 400），缺省 20
    limit = max(1, min(MAX_LIMIT, int(limit)))

    current = None
    try:
        vault = deps.get_vault()
        if vault is not None:
            current = str(vault.paths.root)
    except Exception:  # noqa: BLE001 —— 当前库查询失败按无库处理
        current = None

    items: List[Dict[str, Any]] = []
    try:
        for item in VaultRegistry().list()[:limit]:
            entry = dict(item)
            try:
                entry["exists"] = Path(entry.get("path", "")).is_dir()
            except Exception:  # noqa: BLE001 —— 非法路径按缺失处理
                entry["exists"] = False
            items.append(entry)
    except Exception:  # noqa: BLE001 —— 注册表读取失败返回空列表
        items = []

    return {"code": 0, "data": {"current": current, "items": items}, "message": "ok"}


@router.post("/forget")
async def forget_vault(req: ForgetVaultRequest):
    removed = False
    try:
        removed = bool(VaultRegistry().forget(req.path))
    except Exception:  # noqa: BLE001 —— 写盘失败按未移除处理
        removed = False
    return {"code": 0, "data": {"removed": removed}, "message": "ok"}