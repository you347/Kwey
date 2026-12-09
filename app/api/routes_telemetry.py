"""前端错误上报端点：把浏览器侧未捕获异常写进同一份结构化日志。

只写日志、不改 vault；仍按 Phase 1 约定要求 read 级 token（前端 api.js 自动
注入并支持 401 续签，本地 UI 用户无感）。上报字段经 telemetry._clip 裁剪，
避免异常堆栈把日志文件撑爆。
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.guard import require_token
from app.telemetry import log_event

router = APIRouter(prefix="/api/telemetry", tags=["telemetry"])


class ClientErrorBody(BaseModel):
    kind: str = "error"
    message: str = ""
    source: str = ""
    lineno: int = 0
    colno: int = 0
    stack: str = ""
    url: str = ""


@router.post("/client-error")
async def client_error(request: Request, body: ClientErrorBody):
    require_token(request, "read")
    log_event(
        "client",
        (body.kind or "error")[:32],
        message=body.message,
        source=body.source,
        line=body.lineno,
        col=body.colno,
        stack=body.stack,
        url=body.url,
    )
    return {"code": 0, "data": None, "message": "ok"}
