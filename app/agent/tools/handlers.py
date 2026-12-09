"""各领域 tool handler 实现（Phase 3 从 registry.py 原样搬移）。

按职责分区：notes / graph / views / diagnose / inbox / distill；
契约框架在 app.agent.contract，注册表与 invoke 编排在 app.agent.registry。
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from app.agent import journal
from app.api import deps
from app.api.routes_search import _hybrid_search, build_match_terms, parse_query
from app.freshness import (
    STATE_UNKNOWN,
    FreshnessIndex,
    annotate,
    downweight_enabled,
    parse_as_of_param,
    rerank,
)
from app.paths import normalize_rel
from app.vault.provenance import ActorContext, get_current_actor, use_actor
from app.vault.service import VaultService

CONTRACT_VERSION = 1


from app.agent.contract import (ContractError, _validate, _req_str, _opt_int, _as_dict, _as_str_list, CONTRACT_VERSION, _TYPE_CHECKS)

def _search(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    q = a["query"]  # schema 保证 str；空串 = 纯操作符过滤浏览（与 REST 旧语义一致）
    mode = a.get("mode", "fts")
    if mode not in ("fts", "hybrid"):
        mode = "fts"  # 非法 mode 回落 fts；hybrid 走下方 RRF 融合分支
    limit = a.get("limit", 50)
    try:
        as_of = parse_as_of_param(a.get("as_of"))
    except ValueError as exc:
        raise ContractError(400, str(exc)) from exc
    parsed = parse_query(q)
    match_terms = build_match_terms(parsed["terms"])  # type: ignore[arg-type]
    downweight = downweight_enabled(vault.config)
    need_freshness = downweight or as_of is not None
    cand_limit = min(max(int(limit) * 3, 60), 200) if need_freshness else limit
    vector_info = None
    if mode == "hybrid":
        # A2：真·混合检索（FTS + 向量 + 链接图 RRF）；向量不可用时自动降级纯 FTS
        hits, total, vector_info = _hybrid_search(vault.db, parsed, match_terms, cand_limit)
    else:
        hits, total = vault.db.search(
            terms=match_terms,
            path_prefix=parsed["path"],  # type: ignore[arg-type]
            tag=parsed["tag"],  # type: ignore[arg-type]
            file_pattern=parsed["file"],  # type: ignore[arg-type]
            limit=cand_limit,
        )
    freshness_info = None
    if need_freshness and hits:
        # P2-D：与 REST/RAG 同口径，在融合后、截断前降权并补入有效替代证据。
        hits, freshness_info = rerank(
            hits,
            vault.db,
            as_of=as_of,
            downweight=downweight,
            historical=as_of is not None,
            make_entry=lambda path, score: {
                "path": path,
                "title": (vault.db.get_note(path) or {}).get("title") or path,
                "score": score,
                "snippet": "",
                "tags": vault.db.tags_of_note(path),
            },
        )
        hits = hits[:limit]
    result = {"hits": hits, "total": total, "query": q, "mode": mode}
    if vector_info is not None:
        result["vector"] = vector_info  # 标注后端状态，便于 Agent 判断召回质量
    if freshness_info is not None:
        result["freshness"] = freshness_info
    return result


def _read(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """读笔记正文；默认最多 8000 字符，长文按 offset/max_chars 续读（结果截断即声明）。"""
    doc = vault.read_note(_req_str(a, "path"))
    content = doc["content"]
    total = len(content)
    offset = min(_opt_int(a, "offset", 0, 0, 1_000_000), total)
    limit = _opt_int(a, "max_chars", 8000, 1, 40000)
    end = min(total, offset + limit)
    doc["content"] = content[offset:end]
    doc["offset"] = offset
    doc["total_chars"] = total
    doc["truncated"] = end < total
    try:
        as_of = parse_as_of_param(a.get("as_of"))
    except ValueError as exc:
        raise ContractError(400, str(exc)) from exc
    info = FreshnessIndex(
        vault.db, as_of=as_of, historical=as_of is not None
    ).meta(doc["path"])
    if info["state"] != STATE_UNKNOWN:
        doc["freshness"] = annotate(info)
    return doc


def _open(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """校验路径存在并返回「让界面打开」的意图（正文不回流，避免智能体复述全文）。"""
    raw = _req_str(a, "path")
    rel = normalize_rel(raw)
    if not rel:
        raise ContractError(400, "path 不能为空")
    root = vault.paths.root.resolve()
    target = (root / rel).resolve()
    if target != root and not target.is_relative_to(root):
        raise ContractError(400, "path 越出 vault 根目录")
    if target.is_dir():
        return {"path": rel, "kind": "dir"}
    if not target.is_file():
        raise ContractError(404, f"路径不存在: {raw}")
    kind = "note" if target.suffix.lower() in (".md", ".markdown") else "file"
    return {"path": rel, "kind": kind}


def _create(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    content = a.get("content", "") or ""
    fm = _as_dict(a.get("frontmatter"), "frontmatter")
    return vault.create_note(path, content=content, frontmatter=fm)


def _write(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    content = a["content"]  # required + schema str；允许空串（清空正文，REST 旧语义）
    fm = _as_dict(a.get("frontmatter"), "frontmatter")
    base_mtime = a.get("base_mtime")
    if base_mtime is not None:
        base_mtime = float(base_mtime)
    return vault.write_note(path, content, frontmatter=fm, base_mtime=base_mtime)


def _delete(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    trash_rel = vault.delete_note(path)
    return {"path": path, "trash_path": trash_rel}


def _link(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    src = _req_str(a, "from")
    target = _req_str(a, "to")
    note = vault.read_note(src)
    body = note["content"]
    # 末尾追加双链；保留 frontmatter（含自定义字段），统一走 write_note。
    new_body = body.rstrip("\n") + f"\n\n[[{target}]]\n"
    res = vault.write_note(src, new_body, frontmatter=note["frontmatter"])
    return {"path": src, "link": target, **res}


def _tags(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    add = _as_str_list(a.get("add"))
    remove = _as_str_list(a.get("remove"))
    note = vault.read_note(path)
    fm = dict(note["frontmatter"])
    raw = fm.get("tags") or []
    tags: List[str] = [raw] if isinstance(raw, str) else [str(t) for t in raw]
    for tag in add:
        if tag not in tags:
            tags.append(tag)
    remove_set = set(remove)
    tags = [t for t in tags if t not in remove_set]
    fm["tags"] = tags
    res = vault.write_note(path, note["content"], frontmatter=fm, base_mtime=note["mtime"])
    return {"path": path, "tags": tags, **res}


def _graph_query(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = normalize_rel(_req_str(a, "path"))
    depth = a.get("depth", 1)
    graph = vault.indexer.linkgraph
    visited = {path}
    frontier = {path}
    nodes: Dict[str, Dict[str, List[str]]] = {}
    for _ in range(depth):
        next_frontier = set()
        for cur in sorted(frontier):
            ins = sorted(graph.backlinks(cur))
            outs = sorted(graph.out_links_of(cur))
            nodes[cur] = {"in": ins, "out": outs}
            for nb in ins + outs:
                if nb not in visited:
                    visited.add(nb)
                    next_frontier.add(nb)
        frontier = next_frontier
        if not frontier:
            break
    return {"path": path, "depth": depth, "nodes": nodes, "reachable": sorted(visited)}


def _organize(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    instruction = _req_str(a, "instruction")
    paths = a.get("paths")
    from app.agent.ops import preview_ops
    from app.agent.provider import AgentProvider

    # Provider 生成结构化 ops → diff 预演（不落盘，落盘须用户确认）
    provider = AgentProvider(Path(vault.paths.root))
    if not provider.configured:
        return {
            "status": "provider_not_configured",
            "hint": "配置 .kwey/provider.json 后可用",
        }
    try:
        ops = provider.run(instruction, paths, vault=vault)
        preview = preview_ops(ops, vault)
    except Exception as exc:  # noqa: BLE001 —— 外部 LLM/HTTP 失败以数据形式返回
        return {"status": "provider_error", "message": str(exc)}
    return {"status": "ok", "preview": preview}


# ---------------------------------------------------------------- 工具实现（W2 新增 12 个）
def _tree(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    return {"tree": vault.tree()}


def _trash_list(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    return {"items": vault.list_trash()}


def _history_log(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    snap = deps.require_snapshots()
    path = a.get("path")
    return {"entries": snap.log(rel=path or None, limit=a.get("limit", 50))}


def _audit(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """写入归因查询：谁（actor）在什么时候改了什么路径。"""
    root = vault.paths.ensure_root()
    entries = journal.query(
        root,
        limit=int(a.get("limit", 50)),
        actor=str(a.get("actor") or ""),
        role=str(a.get("role") or ""),
        action=str(a.get("action") or ""),
        path=str(a.get("path") or ""),
        since=float(a.get("since") or 0),
    )
    return {"entries": entries, "count": len(entries)}


def _history_rollback(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    if not a.get("confirm", False):
        raise ContractError(400, "回滚需要 confirm=true 显式确认")
    hash_ = _req_str(a, "hash")
    path = _req_str(a, "path")
    snap = deps.require_snapshots()
    return snap.rollback(hash_, path, vault=vault)


def _append(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    text = _req_str(a, "text")
    note = vault.read_note(path)
    body = note["content"]
    # 与 ops._append_text 同语义：原有内容一字不改，追加内容独立成行
    sep = "" if (body == "" or body.endswith("\n")) else "\n"
    suffix = "" if text.endswith("\n") else "\n"
    res = vault.write_note(
        path, body + sep + text + suffix,
        frontmatter=note["frontmatter"], base_mtime=note["mtime"],
    )
    return {"path": path, **res}


def _move(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    target = a["target"]  # schema str；空串 = 移动到根目录
    result = vault.move_note(path, normalize_rel(target))
    return {"path": path, **result}


def _rename(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    name = _req_str(a, "name")
    result = vault.rename_note(path, name)
    return {"path": path, **result}


def _dir_create(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    return {"path": vault.create_dir(_req_str(a, "path"))}


def _dir_delete(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    path = _req_str(a, "path")
    trash_rel = vault.delete_dir(path, confirm=bool(a.get("confirm", False)))
    return {"path": path, "trash_path": trash_rel}


def _trash_restore(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    trash_path = _req_str(a, "trash_path")
    result = vault.restore_from_trash(trash_path, a.get("target_path"))
    return {"trash_path": trash_path, **result}


def _trash_purge(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    if not a.get("confirm", False):
        raise ContractError(400, "永久删除需要 confirm=true 显式确认")
    trash_path = a.get("trash_path")
    if trash_path is not None:
        trash_path = _req_str(a, "trash_path")
        return {"purged": vault.purge_trash_path(trash_path), "trash_path": trash_path}
    return {"purged": vault.purge_trash_all()}


def _organize_apply(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    if not a.get("confirm", False):
        raise ContractError(
            400, "需要用户确认：请先预演（kwey.organize）并把 confirm 设为 true 后再应用"
        )
    from app.agent.ops import apply_ops, validate_ops

    ops = a["ops"]
    validate_ops(ops)
    return apply_ops(ops, vault, actor=get_current_actor())


# ---------------------------------------------------------------- 工具实现（W4 新增 5 个）
def _views_dir(vault: VaultService) -> str:
    raw = vault.config.get("views") if getattr(vault, "config", None) else None
    data = raw if isinstance(raw, dict) else {}
    return str(data.get("dir") or "views").strip("/") or "views"


def _views_store(vault: VaultService):
    from app.views import ViewStore

    return ViewStore(vault.paths.root, _views_dir(vault))


def _views_list(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """列出视图定义（含完整 definition，智能体可直接据此判断该查哪个）。"""
    items = []
    for item in _views_store(vault).list():
        defn = item["definition"]
        items.append({
            "slug": item["slug"],
            "name": defn.get("name"),
            "mode": defn.get("mode"),
            "folder": defn.get("folder"),
            "tags": defn.get("tags") or [],
            "definition": defn,
        })
    return {"items": items, "total": len(items), "dir": _views_dir(vault)}


def _views_query(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """执行视图：slug 读已存定义，definition 走临时定义（都不写盘）。"""
    from app.views import normalize_definition, run_query
    from app.views.query import cached_snapshot

    definition = None
    slug = a.get("slug")
    if isinstance(slug, str) and slug.strip():
        definition = _views_store(vault).read(slug.strip())
        if definition is None:
            raise ContractError(404, f"视图不存在: {slug}")
    inline = _as_dict(a.get("definition"), "definition")
    if inline:
        definition = normalize_definition(inline)
    if definition is None:
        raise ContractError(400, "缺少 slug 或 definition，至少给一个")

    result = run_query(
        cached_snapshot(vault.db),
        definition,
        offset=_opt_int(a, "offset", 0, 0, 100000),
        limit_override=a.get("limit"),
    )
    result["definition"] = definition
    return result


def _views_save(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """落盘视图定义到 ``views/*.base``；slug 缺省按名字生成。"""
    defn = _as_dict(a.get("definition"), "definition") or {}
    if not str(defn.get("name") or "").strip():
        raise ContractError(400, "视图需要名字（definition.name）")
    slug = a.get("slug")
    slug = slug.strip() if isinstance(slug, str) and slug.strip() else None
    if slug and not _views_store(vault).exists(slug):
        raise ContractError(404, f"视图不存在: {slug}")
    try:
        return _views_store(vault).save(defn, slug=slug)
    except ValueError as exc:
        raise ContractError(400, str(exc)) from None


def _diagnose(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """知识体检：六类问题 + 0~100 分；只读，不修。"""
    from app.diagnose import scan

    raw = vault.config.get("diagnose") if getattr(vault, "config", None) else None
    cfg: Dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}
    for key in ("stale_days", "max_items", "duplicate_ratio"):
        if a.get(key) is not None:
            cfg[key] = a[key]
    return scan(vault.paths.root, vault.db, cfg, deep=bool(a.get("deep", True)))


def _capture(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """快速捕获：一句话进收件箱，不要求标题/目录（整理延后到 kwey.inbox.*）。"""
    from app.api.routes_inbox import _clean_title, _first_line_title

    text = _req_str(a, "text")
    if len(text) > 50000:
        raise ContractError(400, "内容过长（上限 50000 字）")
    raw = vault.config.get("inbox") if getattr(vault, "config", None) else None
    folder = str((raw if isinstance(raw, dict) else {}).get("dir") or "inbox").strip("/") or "inbox"
    title = _clean_title(a["title"]) if str(a.get("title") or "").strip() else _first_line_title(text)

    from datetime import datetime

    stamp = datetime.now().strftime("%Y-%m-%d %H%M")
    rel = f"{folder}/{stamp} {title}.md"
    tags = [str(t).strip().lstrip("#") for t in _as_str_list(a.get("tags")) if str(t).strip()][:10]
    frontmatter: Dict[str, Any] = {
        "captured": True,
        "source": "agent",
        "captured_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if tags:
        frontmatter["tags"] = tags

    meta = vault.create_note(
        rel,
        content=text if text.endswith("\n") else text + "\n",
        frontmatter=frontmatter,
        dedup=True,
    )
    return {"path": meta["path"], "title": meta.get("title") or title}


# ---------------------------------------------------------------- 工具注册（契约 v1）
_TOOLS: Dict[str, Dict[str, Any]] = {}


