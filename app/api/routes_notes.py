"""笔记路由：读取/创建/保存/删除、wikilink 解析、渲染、嵌入。

鉴权（Phase 1 可选补强 / 本轮收口）：全部端点经 ``guard`` 的 read/write 级
令牌依赖。读端点（含纯渲染，不落盘）用 read，写端点用 write。浏览器 UI 由
``api.js`` 自动注入令牌并在 401 时续签，CLI / MCP stdio 不走 REST 不受影响。
"""

from __future__ import annotations

import mimetypes
from html import escape
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from app.api import deps
from app.api.guard import require_read_token, require_write_token
from app.models import NoteCreateRequest, NoteUpdateRequest, RenderRequest
from app.parser.outline import extract_outline
from app.parser.renderer import render_markdown
from app.paths import normalize_rel
from app.vault.provenance import LOCAL_UI_ACTOR

router = APIRouter(prefix="/api", tags=["notes"])

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".avif"}

#: 嵌入最大嵌套层级；服务端与前端（static/js/preview.js）保持一致。
MAX_EMBED_DEPTH = 3


@router.get("/note")
async def get_note(path: str, _auth=Depends(require_read_token)):
    vault = deps.require_vault()
    return {"code": 0, "data": vault.read_note(path), "message": "ok"}


@router.post("/note")
async def create_note(req: NoteCreateRequest, _auth=Depends(require_write_token)):
    vault = deps.require_vault()
    meta = vault.create_note(
        req.path, content=req.content, frontmatter=req.frontmatter, actor=LOCAL_UI_ACTOR
    )
    return {"code": 0, "data": meta, "message": "ok"}


@router.put("/note")
async def update_note(req: NoteUpdateRequest, _auth=Depends(require_write_token)):
    vault = deps.require_vault()
    result = vault.write_note(
        req.path,
        content=req.content,
        frontmatter=req.frontmatter,
        base_mtime=req.base_mtime,
        actor=LOCAL_UI_ACTOR,
    )
    return {"code": 0, "data": result, "message": "ok"}


@router.delete("/note")
async def delete_note(path: str, _auth=Depends(require_write_token)):
    vault = deps.require_vault()
    trash_path = vault.delete_note(path, actor=LOCAL_UI_ACTOR)
    return {"code": 0, "data": {"trash_path": trash_path}, "message": "ok"}


@router.get("/note/resolve")
async def resolve_note(target: str, source: Optional[str] = None, _auth=Depends(require_read_token)):
    """wikilink 目标解析；不存在时 exists=false（前端提示创建）。

    ``source`` 为发起解析的笔记路径：提供后按「精确路径 → 同目录 → 全库唯一名」
    解析（AGENTS.md §2）；缺省保持旧的全局解析行为。
    """
    linkgraph = deps.require_linkgraph()
    db = deps.require_db()
    resolved = linkgraph.resolve(target, source)
    if resolved is None:
        return {"code": 0, "data": {"exists": False, "path": None, "title": target}, "message": "ok"}
    note = db.get_note(resolved)
    title = note["title"] if note else resolved.rsplit("/", 1)[-1]
    return {
        "code": 0,
        "data": {"exists": True, "path": resolved, "title": title},
        "message": "ok",
    }


def _resolver():
    """wikilink 解析回调：把 source（源笔记路径）原样交给 LinkGraph。"""
    linkgraph = deps.require_linkgraph()
    return lambda target, src=None: linkgraph.resolve(target, src)


@router.get("/note/render")
async def render_note(path: str, source: Optional[str] = None, _auth=Depends(require_read_token)):
    """服务端 markdown-it 渲染（预览兜底）：wikilink/嵌入/标签/图片路径已处理。"""
    vault = deps.require_vault()
    doc = vault.read_note(path)
    html = render_markdown(
        doc["content"], resolve=_resolver(), source=source or doc["path"]
    )
    return {"code": 0, "data": {"html": html, "path": doc["path"], "title": doc["title"]}, "message": "ok"}


@router.post("/note/render")
async def render_note_content(req: RenderRequest, source: Optional[str] = None,
                              _auth=Depends(require_read_token)):
    """实时预览：渲染编辑器当前正文（未落盘），不改动磁盘内容。"""
    vault = deps.require_vault()
    doc = vault.read_note(req.path)
    content = doc["content"] if req.content is None else req.content
    html = render_markdown(content, resolve=_resolver(), source=source or doc["path"])
    return {"code": 0, "data": {"html": html, "path": doc["path"], "title": doc["title"]}, "message": "ok"}


@router.get("/note/embed")
async def embed_note(path: str, depth: int = 0, source: Optional[str] = None,
                     _auth=Depends(require_read_token)):
    """![[嵌入]] 内容块：md 渲染正文；图片直出 <img>；其他文件给链接。

    ``depth`` 为当前嵌入层级（根笔记 0）；超过 ``MAX_EMBED_DEPTH`` 直接返回
    非递归占位，防止客户端构造无限嵌套请求。
    """
    vault = deps.require_vault()
    rel = normalize_rel(path)
    if depth > MAX_EMBED_DEPTH:
        html = '<div class="kwey-embed kwey-embed--missing">… 嵌套层级过深</div>'
        return {"code": 0, "data": {"html": html, "exists": True}, "message": "ok"}

    abs_path = vault.paths.to_abs(rel)
    if not abs_path.is_file():
        html = (
            '<div class="kwey-embed kwey-embed--missing">'
            f"未找到嵌入目标: {escape(rel)}</div>"
        )
        return {"code": 0, "data": {"html": html, "exists": False}, "message": "ok"}

    suffix = abs_path.suffix.lower()
    if suffix in IMAGE_EXTS:
        html = (
            f'<img class="kwey-embed-image" src="/file/{escape(rel, quote=True)}"'
            f' alt="{escape(rel, quote=True)}"/>'
        )
    elif suffix in {".md", ".markdown"}:
        doc = vault.read_note(rel)
        html = render_markdown(
            doc["content"], resolve=_resolver(), source=source or rel
        )
    else:
        media = mimetypes.guess_type(abs_path.name)[0] or "application/octet-stream"
        html = (
            f'<a class="kwey-embed-file" href="/file/{escape(rel, quote=True)}"'
            f' data-type="{media}">{escape(rel)}</a>'
        )
    return {"code": 0, "data": {"html": html, "exists": True}, "message": "ok"}


@router.get("/note/outline")
async def note_outline(path: str, _auth=Depends(require_read_token)):
    """大纲：ATX 标题层级/文本/行号（跳过围栏代码块与行内代码）。"""
    vault = deps.require_vault()
    doc = vault.read_note(path)
    return {
        "code": 0,
        "data": {"headings": extract_outline(doc["content"])},
        "message": "ok",
    }
