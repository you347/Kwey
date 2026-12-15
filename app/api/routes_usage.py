"""本地使用指标路由（``/api/usage``）：事件写入 + 汇总（默认不上传）。

- ``POST /api/usage/event``：前端上报白名单事件（事件名 + 数值 meta；拒绝未知事件，
  meta 字段服务端白名单过滤，不含笔记内容/路径/查询词）。
- ``GET  /api/usage/summary?weeks=4``：返回活跃 / 留存 / 搜索→打开 / RAG 引用 /
  值班采纳与审阅耗时等本地指标（含口径定义）。

鉴权：写路由由 ``guard_write_routes`` 挂 write 级、读路由由 ``guard_read_routes`` 挂
read 级；前端 ``api.js`` 自动带本地令牌。文件只写 ``<vault>/.kwey/usage-events.jsonl``。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.api import deps
from app.vault.usage_stats import UsageStats

router = APIRouter(prefix="/api/usage", tags=["usage"])


class UsageEventRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    meta: Optional[Dict[str, Any]] = None


def _stats() -> UsageStats:
    vault = deps.require_vault()
    return UsageStats(vault.paths.root)


@router.post("/event")
def record_usage_event(req: UsageEventRequest):
    try:
        event = _stats().record(req.name, req.meta or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 0, "data": event, "message": "ok"}


@router.get("/summary")
def usage_summary(weeks: int = Query(default=4, ge=1, le=52)):
    return {"code": 0, "data": _stats().summary(weeks=weeks), "message": "ok"}
