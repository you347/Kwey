"""Kwey 能力契约注册表（卡A / P1-22）：内置智能体与外部 Agent 的唯一能力真源。

设计要点
--------
- 契约 v1：工具元数据（name/description/input_schema/permission/side_effect/
  journal_action）+ 边界 schema 校验 + 统一 invoke。v1 内只增不改（additive-only）。
- 传输层改薄：MCP（mcp_server.py）与 REST（routes_agent.py）都只做鉴权/ framing，
  能力语义一律经 ``invoke``，内置智能体（卡B）将来作为进程内客户端走同一入口。
- 错误模型：``ContractError(400)`` 参数校验失败 / ``ContractError(404)`` 未知工具；
  业务异常沿用 VaultService 的 HTTPException（404/409/400），由传输层各自映射
  （MCP → isError + code；REST → 统一异常包装）。
- journal 收口（W2）：invoke(actor={"role","name"}) 成功执行后按 journal_action
  留痕；actor=None 不留痕（进程内纯调用）。传输层负责传入 actor：REST 取 token
  记录，MCP stdio 为 admin 等效本地父进程。journal 失败绝不阻断写路径。
- 副作用分级：read（无落盘）/ reversible（回收站或自动快照可恢复）/
  irreversible（真实抹除，admin + confirm）。
- 危险操作 confirm 闸门：dir.delete 非空 / history.rollback / trash.purge /
  organize.apply 必须显式 confirm=true，否则 400/409。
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


class ContractError(Exception):
    """契约层错误：code 取 HTTP 语义（400 校验 / 404 未知工具），传输层负责映射。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- 参数校验（schema 边界）
_TYPE_CHECKS: Dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _validate(schema: Dict[str, Any], args: Dict[str, Any]) -> None:
    """required presence + 类型 / enum / 数值范围 / 数组元素类型。

    可选参数传 None 视同缺省（沿用 MCP 旧行为）；未知键放行（JSON Schema
    additionalProperties 默认 true）。非空字符串等业务约束留在 handler 内。
    """
    for key in schema.get("required", []):
        if key not in args or args[key] is None:
            raise ContractError(400, f"缺少必填参数 {key}")
    props = schema.get("properties", {})
    for key, value in args.items():
        spec = props.get(key)
        if spec is None or value is None:
            continue
        types = spec.get("type")
        type_list = types if isinstance(types, list) else [types]
        if not any(_TYPE_CHECKS[t](value) for t in type_list if t in _TYPE_CHECKS):
            raise ContractError(400, f"{key} 类型不合法（期望 {'/'.join(type_list)}）")
        if isinstance(value, list):
            items = spec.get("items") or {}
            item_type = items.get("type")
            if item_type in _TYPE_CHECKS and not all(_TYPE_CHECKS[item_type](v) for v in value):
                raise ContractError(400, f"{key} 的元素必须是 {item_type}")
        if "enum" in spec and value not in spec["enum"]:
            allowed = "/".join(str(v) for v in spec["enum"])
            raise ContractError(400, f"{key} 必须是 {allowed} 之一")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                raise ContractError(400, f"{key} 不能小于 {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ContractError(400, f"{key} 不能大于 {spec['maximum']}")


def _req_str(a: Dict[str, Any], key: str) -> str:
    value = a.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ContractError(400, f"{key} 必须是非空字符串")
    return value


def _opt_int(a: Dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    """可选整数参数：拒绝 bool 与字符串，越界报 400（schema 之外再兜一层）。"""
    value = a.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(400, f"{key} 必须是整数")
    if value < lo or value > hi:
        raise ContractError(400, f"{key} 超出范围 {lo}-{hi}")
    return value


def _as_dict(value: Any, key: str) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ContractError(400, f"{key} 必须是对象")
    return value


def _as_str_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(v) for v in value]
    raise ContractError(400, "add/remove 必须是字符串数组")


# ---------------------------------------------------------------- 工具实现（9 个，canonical 语义）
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


def _register(
    name: str,
    description: str,
    input_schema: Dict[str, Any],
    permission: str,
    side_effect: str,
    journal_action: Optional[str],
    handler: Callable[[VaultService, Dict[str, Any]], Any],
) -> None:
    _TOOLS[name] = {
        "name": name,
        "description": description,
        "input_schema": input_schema,
        "permission": permission,
        "side_effect": side_effect,
        "journal_action": journal_action,
        "handler": handler,
    }


_register(
    "kwey.search",
    "搜索笔记：mode=fts 用 FTS5 BM25；mode=hybrid 用 FTS+向量+链接图 RRF 融合（向量不可用时降级 FTS）。支持 path:/tag:/file: 操作符，返回 hits；默认对未生效/过期/被替代的事实降权并附可选 freshness 元数据。",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索词，可含 path:/tag:/file: 操作符；空串为纯过滤浏览"},
            "limit": {"type": "integer", "description": "返回条数上限（1-200，默认 50）", "minimum": 1, "maximum": 200},
            "mode": {"type": "string", "description": "fts（默认 BM25）；hybrid = FTS+向量+链接图 RRF 融合，向量不可用时降级纯 FTS", "enum": ["fts", "hybrid"]},
            "as_of": {"type": "string", "description": "按该时点评估有效期（ISO 日期/时间，如 2025-06-01 或 2025-06-01T12:00:00+08:00）；缺省为当前。历史查询不会被今天的状态压低"},
        },
        "required": ["query"],
    },
    "read", "read", None, _search,
)
_register(
    "kwey.open",
    "在界面中打开笔记或文件夹：笔记在中心编辑区打开，文件夹在左侧文件树定位。用户说「打开/看看/展示/定位」某个路径时用它，不要用 kwey.read 复述正文。",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "vault 相对路径（笔记或目录）"}},
        "required": ["path"],
    },
    "read", "read", None, _open,
)
_register(
    "kwey.read",
    "读取笔记正文（默认最多 8000 字符）。长笔记用 offset 续读，按 truncated / total_chars 判断是否还有剩余。有生命周期声明时附带可选 freshness 元数据。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径"},
            "offset": {
                "type": "integer",
                "description": "从第几个字符开始读（默认 0）",
                "minimum": 0,
                "maximum": 1000000,
                "default": 0,
            },
            "max_chars": {
                "type": "integer",
                "description": "本次最多返回多少字符（默认 8000，上限 40000）",
                "minimum": 1,
                "maximum": 40000,
                "default": 8000,
            },
            "as_of": {"type": "string", "description": "按该时点评估有效期（ISO 日期/时间）；缺省为当前"},
        },
        "required": ["path"],
    },
    "read", "read", None, _read,
)
_register(
    "kwey.create",
    "新建笔记（已存在则 409 冲突），走 VaultService 统一写路径。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径（缺省自动补 .md）"},
            "content": {"type": "string", "description": "正文，缺省生成标题行"},
            "frontmatter": {"type": "object", "description": "frontmatter 字段字典（可选）"},
        },
        "required": ["path"],
    },
    "write", "reversible", "create", _create,
)
_register(
    "kwey.write",
    "覆盖写入笔记正文；可带 frontmatter 与 base_mtime 乐观锁（冲突 409）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径"},
            "content": {"type": "string", "description": "新正文（允许空串清空）"},
            "frontmatter": {"type": "object", "description": "不传则保留磁盘现有 frontmatter"},
            "base_mtime": {"type": "number", "description": "乐观锁：与磁盘 mtime 不符抛 409"},
        },
        "required": ["path", "content"],
    },
    "write", "reversible", "update", _write,
)
_register(
    "kwey.delete",
    "删除笔记（移入 .trash/ 回收站，不直接抹除）。",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "vault 相对路径"}},
        "required": ["path"],
    },
    "write", "reversible", "delete", _delete,
)
_register(
    "kwey.link",
    "在 from 笔记末尾追加 [[to]] 双链，走 write_note 统一写路径。",
    {
        "type": "object",
        "properties": {
            "from": {"type": "string", "description": "源笔记 vault 相对路径"},
            "to": {"type": "string", "description": "目标（wikilink 文本，如 2026计划 或 notes/x.md）"},
        },
        "required": ["from", "to"],
    },
    "write", "reversible", "link", _link,
)
_register(
    "kwey.tags",
    "增/删 frontmatter 的 tags（保序去重），走 write_note 统一写路径。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径"},
            "add": {"type": ["array", "string"], "items": {"type": "string"}, "description": "要新增的标签（也兼容单个字符串）"},
            "remove": {"type": ["array", "string"], "items": {"type": "string"}, "description": "要移除的标签（也兼容单个字符串）"},
        },
        "required": ["path"],
    },
    "write", "reversible", "tags", _tags,
)
_register(
    "kwey.graph.query",
    "查询笔记的链接邻域（基于内存 LinkGraph 的 in/out，BFS 到指定 depth）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径"},
            "depth": {"type": "integer", "description": "邻域层数（1-5，默认 1）", "minimum": 1, "maximum": 5},
        },
        "required": ["path"],
    },
    "read", "read", None, _graph_query,
)
_register(
    "kwey.organize",
    "按自然语言指令整理笔记（预览，不落盘）；需配置 Provider 后可用。",
    {
        "type": "object",
        "properties": {
            "instruction": {"type": "string", "description": "整理指令（自然语言）"},
            "paths": {"type": "array", "items": {"type": "string"}, "description": "限定整理的笔记路径（可选）"},
        },
        "required": ["instruction"],
    },
    "read", "read", None, _organize,
)
_register(
    "kwey.tree",
    "嵌套文件树（隐藏 .kwey/.trash/.git；目录在前，名称不区分大小写排序）。",
    {"type": "object", "properties": {}},
    "read", "read", None, _tree,
)
_register(
    "kwey.trash.list",
    "列出回收站顶层条目（文件/目录，mtime 倒序），含 trash_path/original_path/is_dir。",
    {"type": "object", "properties": {}},
    "read", "read", None, _trash_list,
)
_register(
    "kwey.history.log",
    "git 快照时间线（需开启快照）；path 缺省为全库，返回 entries。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "限定笔记路径（可选，缺省全库）"},
            "limit": {"type": "integer", "description": "返回条数上限（1-200，默认 50）", "minimum": 1, "maximum": 200},
        },
    },
    "read", "read", None, _history_log,
)
_register(
    "kwey.audit",
    "写入归因查询：按 actor(token 名字)/role/action/path/since 过滤 agent 写入日志，倒序返回 entries。",
    {
        "type": "object",
        "properties": {
            "actor": {"type": "string", "description": "调用方名字（token 的 name，如 verbot）；空为全部"},
            "role": {"type": "string", "description": "角色过滤：read / write / admin", "enum": ["read", "write", "admin"]},
            "action": {"type": "string", "description": "动作过滤，如 create / write / delete / move"},
            "path": {"type": "string", "description": "路径子串过滤，如 'projects/'"},
            "since": {"type": "number", "description": "起始 Unix 时间戳（秒）；0 为不限"},
            "limit": {"type": "integer", "description": "返回条数上限（1-500，默认 50）", "minimum": 1, "maximum": 500},
        },
    },
    "read", "read", None, _audit,
)
_register(
    "kwey.history.rollback",
    "回滚笔记到指定快照（自动留存回滚前 commit，可再恢复）；必须 confirm=true。",
    {
        "type": "object",
        "properties": {
            "hash": {"type": "string", "description": "目标快照 hash（短 hash 亦可）"},
            "path": {"type": "string", "description": "vault 相对路径"},
            "confirm": {"type": "boolean", "description": "必须显式 true 才执行"},
        },
        "required": ["hash", "path"],
    },
    "write", "reversible", "rollback", _history_rollback,
)
_register(
    "kwey.append",
    "在笔记正文末尾追加文本（原有内容一字不改，独立成行），走 write_note 统一写路径。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对路径"},
            "text": {"type": "string", "description": "要追加的文本"},
        },
        "required": ["path", "text"],
    },
    "write", "reversible", "append", _append,
)
_register(
    "kwey.move",
    "移动笔记到目标目录（basename 不变，全库链接自动重写）；target 空串 = 根目录。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "源笔记 vault 相对路径"},
            "target": {"type": "string", "description": "目标目录（空串 = 根目录）"},
        },
        "required": ["path", "target"],
    },
    "write", "reversible", "move", _move,
)
_register(
    "kwey.rename",
    "重命名笔记（同目录内，自动补 .md，全库链接自动重写）。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "源笔记 vault 相对路径"},
            "name": {"type": "string", "description": "新文件名（缺省自动补 .md）"},
        },
        "required": ["path", "name"],
    },
    "write", "reversible", "rename", _rename,
)
_register(
    "kwey.dir.create",
    "新建目录（含父级；已存在则 409 冲突）。",
    {
        "type": "object",
        "properties": {"path": {"type": "string", "description": "vault 相对目录路径"}},
        "required": ["path"],
    },
    "write", "reversible", "mkdir", _dir_create,
)
_register(
    "kwey.dir.delete",
    "删除目录（整目录移入 .trash/）；非空目录必须 confirm=true，否则 409。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "vault 相对目录路径"},
            "confirm": {"type": "boolean", "description": "非空目录必须显式 true"},
        },
        "required": ["path"],
    },
    "write", "reversible", "rmdir", _dir_delete,
)
_register(
    "kwey.trash.restore",
    "从回收站恢复笔记/目录（目标已存在自动去重不覆盖；目录逐文件恢复重索引）。",
    {
        "type": "object",
        "properties": {
            "trash_path": {"type": "string", "description": ".trash/ 内相对路径"},
            "target_path": {"type": "string", "description": "恢复目标路径（可选，缺省回原路径）"},
        },
        "required": ["trash_path"],
    },
    "write", "reversible", "restore", _trash_restore,
)
_register(
    "kwey.trash.purge",
    "永久删除回收站条目（真实抹除，不可恢复）；trash_path 缺省清空全部；必须 confirm=true。",
    {
        "type": "object",
        "properties": {
            "trash_path": {"type": "string", "description": ".trash/ 内相对路径（可选，缺省清空全部）"},
            "confirm": {"type": "boolean", "description": "必须显式 true 才执行"},
        },
    },
    "admin", "irreversible", "purge", _trash_purge,
)
_register(
    "kwey.organize.apply",
    "应用结构化 ops（create/append/tag/link/move/delete，走 VaultService）；必须 confirm=true。",
    {
        "type": "object",
        "properties": {
            "ops": {"type": "array", "items": {"type": "object"}, "description": "结构化操作数组（见 ops.OP_TYPES）"},
            "confirm": {"type": "boolean", "description": "必须显式 true（先经 kwey.organize 预演）"},
        },
        "required": ["ops"],
    },
    "write", "reversible", "organize", _organize_apply,
)
_register(
    "kwey.views.list",
    "列出结构化视图（Bases）：slug / 名字 / 模式 / 筛选条件 / 完整定义。想知道库里有哪些现成视图时先调它。",
    {"type": "object", "properties": {}},
    "read", "read", None, _views_list,
)
_register(
    "kwey.views.query",
    "按视图定义查笔记（表格行）：传 slug 复用已存视图，或传 definition 临时查。返回 rows/total/columns/aggregates，每行含 path 与各属性值。适合「按状态分组列项目」「按截止日期排任务」这类结构化问题，比全库 search 更准。",
    {
        "type": "object",
        "properties": {
            "slug": {"type": "string", "description": "已存视图标识（kwey.views.list 里拿）"},
            "definition": {"type": "object", "description": "临时视图定义（folder/tags/where/columns/sort/group_by/limit）"},
            "offset": {"type": "integer", "description": "分页偏移（默认 0）", "minimum": 0, "maximum": 100000},
            "limit": {"type": "integer", "description": "本次返回条数（覆盖定义里的 limit）", "minimum": 1, "maximum": 2000},
        },
    },
    "read", "read", None, _views_query,
)
_register(
    "kwey.views.save",
    "创建或更新结构化视图定义（写入 views/<slug>.base，随 vault 同步）。只写视图，不改笔记。",
    {
        "type": "object",
        "properties": {
            "definition": {"type": "object", "description": "视图定义，至少含 name；可选 folder/tags/where/columns/sort/group_by/limit/mode"},
            "slug": {"type": "string", "description": "更新已有视图时传 slug；缺省按名字新建"},
        },
        "required": ["definition"],
    },
    "write", "reversible", "create", _views_save,
)
_register(
    "kwey.diagnose",
    "知识体检：孤立笔记 / 断链 / 近重复 / 空笔记 / 陈旧 / 无标签六类问题 + 0~100 健康分。只读；修复由用户在界面确认。",
    {
        "type": "object",
        "properties": {
            "deep": {"type": "boolean", "description": "是否读正文做近重复检测（默认 true，大库可关掉更快）"},
            "stale_days": {"type": "integer", "description": "多少天没改算陈旧（默认取设置值 90）", "minimum": 1, "maximum": 3650},
            "max_items": {"type": "integer", "description": "每类最多返回多少条样例（1-200）", "minimum": 1, "maximum": 200},
        },
    },
    "read", "read", None, _diagnose,
)
_register(
    "kwey.capture",
    "快速捕获：把一段想法/待办/摘录原样存进收件箱（inbox/），自动补时间戳与来源标记，不需要标题和目录。整理留到之后再走收件箱流程。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "内容（上限 50000 字）"},
            "title": {"type": "string", "description": "标题（可选，缺省取首行）"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "顺手的标签（可选，最多 10 个）"},
        },
        "required": ["text"],
    },
    "write", "reversible", "create", _capture,
)


# ---------------------------------------------------------------- 工具实现（C 会话蒸馏）
def _session_distill(vault: VaultService, a: Dict[str, Any]) -> Dict[str, Any]:
    """标准会话输入 → 六类槽位待审草案（只写 .kwey 控制文件，不写普通笔记）。"""
    from app.agent.session_distill import DistillError, create_draft

    payload = a["payload"]  # schema 保证 object
    try:
        return create_draft(Path(vault.paths.root), payload)
    except DistillError as exc:
        raise ContractError(400, f"会话输入校验失败: {exc}") from None


_register(
    "kwey.session.distill",
    "把跨 Agent 标准会话输入蒸馏成待审草案：校验 schema_version/source/events，计算来源 hash，提取决策/约束/证伪/未完成/稳定知识候选/遗漏。每条事实带 source_event_ids，无依据不保存。只返回待审 draft_id（幂等），不写普通笔记、不自动批准；同源重复提交返回既有草案。",
    {
        "type": "object",
        "properties": {
            "payload": {
                "type": "object",
                "description": "标准会话导出对象：schema_version=1、source{agent,session_id,export_hash?}、goal?、events[{id,kind,text,ts?}]、retention=selected_evidence",
            },
        },
        "required": ["payload"],
    },
    "write", "reversible", "create", _session_distill,
)


# ---------------------------------------------------------------- 公共 API
def contract() -> Dict[str, Any]:
    """契约快照（不含 handler）：version + 全量工具元数据，供 /contract 与文档生成。"""
    return {
        "version": CONTRACT_VERSION,
        "tools": [
            {k: v for k, v in tool.items() if k != "handler"}
            for tool in _TOOLS.values()
        ],
    }


def get_tool(name: str) -> Dict[str, Any]:
    """按名取工具元数据（不含 handler）；未知工具抛 ContractError(404)。"""
    tool = _TOOLS.get(name)
    if tool is None:
        raise ContractError(404, f"未知工具: {name}")
    return {k: v for k, v in tool.items() if k != "handler"}


def _journal_paths(name: str, args: Dict[str, Any], data: Any) -> List[str]:
    """一次调用对应的 journal 路径列表；organize.apply 按实际应用路径逐条记录。"""
    if name == "kwey.organize.apply" and isinstance(data, dict):
        return [str(p) for p in (data.get("paths") or [])] or [""]
    if name in ("kwey.capture", "kwey.views.save") and isinstance(data, dict):
        # 这两个工具的落盘路径由 handler 生成（args 里没有 path）
        return [str(data.get("path") or "")]
    if name == "kwey.session.distill" and isinstance(data, dict):
        # 蒸馏只落 .kwey/session 控制文件；留痕记录草案路径便于审计
        return [str(data.get("draft_path") or "")]
    path = args.get("path") or args.get("from") or args.get("trash_path") or ""
    return [str(path)]


def _actor_context(actor: Any) -> Optional[ActorContext]:
    """传输层 actor（dict / ActorContext）→ 可信宿主身份。

    dict 来自 REST token 记录、MCP 启动配置或进程内固定身份；客户端自填的
    ``kind=human`` 不被采信——只有 agent / system 可显式声明，其余按 agent。
    """
    if actor is None:
        return None
    if isinstance(actor, ActorContext):
        return actor
    if not isinstance(actor, dict):
        return None
    kind = str(actor.get("kind") or "").strip().lower()
    if kind not in ("agent", "system"):
        kind = "agent"
    return ActorContext(
        kind=kind,
        name=actor.get("name") or "",
        origin=actor.get("origin") or "",
        run_id=actor.get("run_id"),
        role=actor.get("role") or "",
    )


def invoke(
    name: str,
    arguments: Optional[Dict[str, Any]],
    vault: Optional[VaultService] = None,
    actor: Optional[Any] = None,
    *,
    run_id: Optional[str] = None,
) -> Any:
    """唯一能力入口：schema 校验 → handler（绑定 actor ContextVar）→ journal。

    vault=None 取 deps 单例（未打开 vault 抛 400）；进程内测试/内置智能体可注入。
    actor={"role","name",...} 由传输层注入（MCP=mcp-stdio/admin，REST=token 记录）；
    actor=None 时不绑定 ContextVar、不写 journal（内部纯调用保持纯净）。
    handler 调用期设置 ContextVar，try/finally 严格恢复，异常路径也不串身份。
    ContractError 由传输层映射；HTTPException / 其它异常原样上抛由传输层兜底。
    """
    tool = _TOOLS.get(name)
    if tool is None:
        raise ContractError(404, f"未知工具: {name}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ContractError(400, "arguments 必须是对象")
    _validate(tool["input_schema"], arguments)
    service = vault if vault is not None else deps.require_vault()

    ctx = _actor_context(actor)
    if ctx is not None and run_id:
        ctx = replace(ctx, run_id=run_id)
    with use_actor(ctx) if ctx is not None else nullcontext():
        data = tool["handler"](service, arguments)

    action = tool["journal_action"]
    if action and ctx is not None:
        root = service.paths.ensure_root()
        for path in _journal_paths(name, arguments, data):
            journal.append(
                root,
                {
                    "role": ctx.role,
                    "name": ctx.name,
                    "action": action,
                    "path": path,
                },
            )
    return data