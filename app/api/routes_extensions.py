"""扩展边界 API：清单下发与开关持久化。

- ``GET  /api/extensions``：read 级 token，返回后端唯一真源的清单 + 当前开关。
- ``PUT  /api/extensions``：write 级 token，局部更新 core_only / disabled，
  原子写 ``<vault>/.kwey/extensions.json``。

前端命令面板按清单过滤入口；后端这里只管状态，不拦截既有业务路由——
这样既划清了边界，又不会让已安装的扩展在关闭开关后突然报 403。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api import deps
from app.api.guard import require_token
from app.extensions import ExtensionStore

router = APIRouter(prefix="/api/extensions", tags=["extensions"])


class UpdateBody(BaseModel):
    core_only: Optional[bool] = None
    disabled: Optional[List[str]] = None


def _store() -> ExtensionStore:
    vault = deps.require_vault()
    return ExtensionStore(Path(vault.paths.root))


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "data": data, "message": "ok"}


@router.get("")
async def get_extensions(request: Request):
    require_token(request, "read")
    return _ok(_store().catalog())


@router.put("")
async def put_extensions(request: Request, body: UpdateBody):
    require_token(request, "write")
    patch = body.model_dump(exclude_none=True)
    return _ok(_store().save(patch))
