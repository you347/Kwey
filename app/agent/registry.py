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
from app.agent.tools.handlers import (
    _search,
    _read,
    _open,
    _create,
    _write,
    _delete,
    _link,
    _tags,
    _graph_query,
    _organize,
    _tree,
    _trash_list,
    _history_log,
    _audit,
    _history_rollback,
    _append,
    _move,
    _rename,
    _dir_create,
    _dir_delete,
    _trash_restore,
    _trash_purge,
    _organize_apply,
    _views_dir,
    _views_store,
    _views_list,
    _views_query,
    _views_save,
    _diagnose,
    _capture,
)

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