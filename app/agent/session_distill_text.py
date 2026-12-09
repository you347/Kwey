"""跨 Agent 会话蒸馏（C 第一批）：标准输入校验 → 六类槽位提取 → 待审草案。

边界（与 docs/INNOVATION-PLAN.md §6 对齐）
----------------------------------------
- **草案与落地分离**：``create_draft`` 只写 ``.kwey/session/drafts/`` 控制文件，
  不写普通笔记、不进索引、不自动批准；``approve_draft`` 只在人工确认后经
  VaultService 统一写路径创建最小证据笔记与蒸馏笔记。
- **来源锚点**：每条候选事实必须带 ``source_event_ids``（会话内 event id），
  无依据的候选直接丢弃；草案同时保存最小引用段（selected_evidence），
  不复制完整原始日志。批准时校验引用段与事件切片一致，证据段不由模型补写。
- **服务端计算 hash**：不采信客户端声明的 export_hash（LLM/适配器输出不是校验值）。
  幂等键 = ``agent + session_id + export_hash + 解析版本``，其中 export_hash 由
  服务端按规范化输入实际计算（输出字段仍叫 ``export_hash``，客户端声明值只记在
  ``client_export_hash`` 备查）。``build_hash`` 额外记录模板/解析器/模型配置版本。
- **状态机幂等**：``pending_review → approved / rejected / expired``；重复确认不
  重复建笔记，已拒绝不能批准，过期草案清理引用段后不可恢复。
- **离线预览**：``preview()`` 纯计算，不落盘、不产生 draft_id，供 CLI 使用。

提取器是确定性的规则实现（离线、无模型调用）：它保证「无证据不保存」与
可审计，但不承诺语义完备；正则重合不能替代人工正确性评估。

**未实测项**：本批只实现标准 JSON 输入；没有真实 Claude Code 日志样本，因此
未内置 ``transcript_path`` / 原始 JSONL 适配器，也未安装任何 hook、未改外部
Agent 配置。原始日志格式适配留待拿到样本后再做。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 1
PARSER_VERSION = 1
TEMPLATE_VERSION = 1

MAX_EVENTS = 2000
MAX_EVENT_CHARS = 20000
MAX_TOTAL_CHARS = 400000
MAX_GOAL_CHARS = 2000
MAX_CLIENT_HASH_CHARS = 200
MAX_CANDIDATES_PER_SLOT = 200
MAX_QUOTE_CHARS = 500
DRAFT_TTL_DAYS = 30

EVENT_KINDS = ("user", "assistant", "tool_call", "tool_result", "system")
RETENTIONS = ("selected_evidence",)
SLOT_KEYS = (
    "decisions",
    "constraints",
    "refutations",
    "open_items",
    "knowledge_candidates",
)

DRAFT_DIR = Path(".kwey") / "session" / "drafts"

STATUS_PENDING = "pending_review"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_EXPIRED = "expired"
DRAFT_STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED)

DISTILL_DIR = "notes/蒸馏"
EVIDENCE_DIR = "notes/蒸馏/证据"

_DRAFT_ID_RE = re.compile(r"^draft_[0-9a-f]{16}$")

_LOCK = threading.RLock()

# 六类槽位的规则（确定性；kind 白名单防止模型自述被提升为授权/决策）。
_RULES: Dict[str, Tuple[re.Pattern[str], Tuple[str, ...]]] = {
    "decisions": (
        re.compile(r"决定|结论|采用|选择|定为|最终|统一用|不再|改成|改为|就用"),
        ("user", "assistant"),
    ),
    "constraints": (
        re.compile(r"不要|不准|不能|必须|只能|仅限|禁止|不得|不许|别动|不碰|只改|不许推送"),
        ("user",),
    ),
    "refutations": (
        re.compile(r"失败|不行|报错|无法|证伪|行不通|不成立|没解决|仍然失败|error|failed"),
        ("user", "assistant", "tool_result"),
    ),
    "open_items": (
        re.compile(r"TODO|待办|待定|未完成|还没|尚未|下一步|还需|剩余|剩下|接下来"),
        ("user", "assistant"),
    ),
    "knowledge_candidates": (
        re.compile(r"发现|经验|原来|规律|事实是|结论是|注意|记住|稳定"),
        ("user", "assistant"),
    ),
}

# 这些说法属于「环境限制 / 达到轮次上限」，不能算方案被证伪（§6.3）。
_ENV_LIMIT = re.compile(
    r"轮次上限|上下文上限|token 上限|环境不可用|环境问题|网络不可用|权限不足|超时|系统限制"
)
_PREFERENCE = re.compile(r"偏好|喜欢|倾向|习惯|更喜欢")
_DONE_CLAIM = re.compile(r"已完成|已经完成|完成了|已解决|done|finished")
_UNVERIFIED = re.compile(r"未实测|未验证|没验证|未测试|待核验")


class DistillError(ValueError):
    """标准输入校验失败（传输层映射为 400，CLI 映射为退出码 1）。"""


class DraftNotFound(DistillError):
    """草案不存在（传输层映射为 404）。"""


class DraftStateError(DistillError):
    """草案状态不允许该操作（默认 409；过期用 410）。"""

    def __init__(self, message: str, *, code: int = 409) -> None:
        super().__init__(message)
        self.code = int(code)


# --------------------------------------------------------------------- 规范化
def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _require_str(value: Any, label: str, *, max_chars: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DistillError(f"{label} 必须是非空字符串")
    if len(value) > max_chars:
        raise DistillError(f"{label} 超长（上限 {max_chars} 字符）")
    return value.strip()


def validate_payload(payload: Any) -> Dict[str, Any]:
    """校验标准 JSON 输入并返回规范化文档（含服务端 hash）。

    硬限制：schema_version 必须是 1；source.agent / source.session_id 必填；
    events 为 1..MAX_EVENTS 的数组，event id 会话内唯一，kind 枚举，
    单条 text ≤ MAX_EVENT_CHARS、整体 ≤ MAX_TOTAL_CHARS。
    """
    if not isinstance(payload, dict):
        raise DistillError("payload 必须是 JSON 对象")

    version = payload.get("schema_version")
    if version != SCHEMA_VERSION or isinstance(version, bool):
        raise DistillError(
            f"schema_version 必须为 {SCHEMA_VERSION}（收到 {version!r}）"
        )

    source = payload.get("source")
    if not isinstance(source, dict):
        raise DistillError("source 必须是对象（含 agent / session_id）")
    agent = _require_str(source.get("agent"), "source.agent", max_chars=100)
    session_id = _require_str(source.get("session_id"), "source.session_id", max_chars=200)
    raw_hash = source.get("export_hash")
    client_export_hash: Optional[str] = None
    if raw_hash is not None:
        if not isinstance(raw_hash, str):
            raise DistillError("source.export_hash 必须是字符串")
        client_export_hash = raw_hash.strip()[:MAX_CLIENT_HASH_CHARS] or None

    goal = payload.get("goal")
    if goal is not None and not isinstance(goal, str):
        raise DistillError("goal 必须是字符串")
    goal = (goal or "").strip()
    if len(goal) > MAX_GOAL_CHARS:
        raise DistillError(f"goal 超长（上限 {MAX_GOAL_CHARS} 字符）")

    retention = payload.get("retention", "selected_evidence")
    if retention not in RETENTIONS:
        raise DistillError(
            f"retention 仅支持 {'/'.join(RETENTIONS)}（首版不复制完整原始日志）"
        )

    events_raw = payload.get("events")
    if not isinstance(events_raw, list) or not events_raw:
        raise DistillError("events 必须是非空数组")
    if len(events_raw) > MAX_EVENTS:
        raise DistillError(f"events 超限：{len(events_raw)} > {MAX_EVENTS}")

    events: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    total_chars = 0
    for i, event in enumerate(events_raw):
        where = f"events[{i}]"
        if not isinstance(event, dict):
            raise DistillError(f"{where} 必须是对象")
        eid = _require_str(event.get("id"), f"{where}.id", max_chars=100)
        if eid in seen_ids:
            raise DistillError(f"{where}.id 重复: {eid}")
        seen_ids.add(eid)
        kind = event.get("kind")
        if kind not in EVENT_KINDS:
            raise DistillError(
                f"{where}.kind 必须是 {'/'.join(EVENT_KINDS)} 之一（收到 {kind!r}）"
            )
        text = event.get("text")
        if not isinstance(text, str):
            raise DistillError(f"{where}.text 必须是字符串")
        if len(text) > MAX_EVENT_CHARS:
            raise DistillError(f"{where}.text 超长（上限 {MAX_EVENT_CHARS} 字符）")
        total_chars += len(text)
        ts = event.get("ts")
        if ts is not None and not isinstance(ts, str):
            raise DistillError(f"{where}.ts 必须是字符串")
        events.append(
            {
                "id": eid,
                "kind": kind,
                "text": text,
                "ts": (ts or "").strip()[:100] or None,
            }
        )

    if total_chars > MAX_TOTAL_CHARS:
        raise DistillError(f"输入正文超限：{total_chars} > {MAX_TOTAL_CHARS} 字符")

    canonical_input = {
        "schema_version": SCHEMA_VERSION,
        "source": {"agent": agent, "session_id": session_id},
        "goal": goal,
        "events": events,
        "retention": retention,
    }
    export_hash = _sha256(_canonical(canonical_input))
    return {
        **canonical_input,
        "export_hash": export_hash,
        "client_export_hash": client_export_hash,
        "parser_version": PARSER_VERSION,
        "stats": {
            "events": len(events),
            "chars": total_chars,
            "empty_text_events": sum(1 for e in events if not e["text"].strip()),
        },
    }


# --------------------------------------------------------------------- 提取
# 切句规则（规则版，宁少断不错断）：
# - 换行、中文句读（。！？；）直接断句；
# - ASCII 标点（.!?;）后跟空白即断句；紧随另一个 ASCII 标点时视为连写（"..." / "?!"），
#   在连写结束处再判；
# - 无空格直接接下一段（"First.Second"）默认断句，但下列「同一 token」写法不断：
#   路径/文件名（".kwey"、"config.yml"）、版本号/小数（"v1.2"、"3.14"）、
#   邮箱/域名（"a@b.com"）、点分首字母缩写（"U.S.A"、"e.g"、"a.k.a"）、
#   称谓（"Mr."）、编号/图表/章节前缀（"No."、"Fig."）。
# 保护表集中在下面五组常量里：新增写法只改表，不改判定逻辑。
_CJK_TERMINALS = "。！？；"
_ASCII_TERMINALS = ".!?;"
_CLOSERS = "\"')]”’」』"
_TOKEN_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-."
)

# 1) 常用拉丁/英文缩写（小写比较，句中不结束句子）
LATIN_ABBREVIATIONS = frozenset({
    "e.g", "i.e", "etc", "vs", "cf", "al", "approx", "ibid", "inc", "ltd",
})
# 2) 称谓（小写比较）：仅在其后紧跟大写词时保护，避免 "the last. Then" 误并
TITLES = frozenset({
    "mr", "mrs", "ms", "messrs", "dr", "prof", "sr", "jr", "st", "rev",
    "hon", "gen", "col", "lt", "sgt", "capt", "gov", "sen", "rep", "pres",
})
# 3) 编号 / 图表 / 章节 / 页码前缀（小写比较）：仅在其后紧跟数字/罗马数字时保护
NUMBER_PREFIXES = frozenset({
    "no", "nos", "fig", "figs", "vol", "vols", "ch", "chs", "sec", "secs",
    "art", "arts", "para", "pp", "p", "eq", "eqs", "ref", "refs", "item",
    "ver", "ed", "tab",
})
_ROMAN_NUMERALS = frozenset({
    "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x",
})
# 4) 正则覆盖不到的多字母点分缩写（小写比较；单字母链走 _INITIALISM_RE）
DOTTED_ABBREVIATIONS = frozenset({
    "ph.d", "m.sc", "b.sc", "m.d", "b.a", "m.a",
})
# 5) 文件扩展名 / 常见顶级域：点后命中则视为同一 token
_FILE_TAILS = frozenset({
    "md", "markdown", "txt", "py", "js", "ts", "tsx", "jsx", "json", "yaml",
    "yml", "toml", "ini", "cfg", "conf", "ico", "png", "jpg", "jpeg", "gif",
    "svg", "pdf", "html", "htm", "css", "csv", "db", "log", "sh", "ps1", "exe",
    "zip", "com", "org", "net", "io", "cn", "dev", "ai", "app",
})

# 点分首字母缩写：单字母 + 点重复（U.S.A / e.g / a.k.a / i.e / p.m）
_INITIALISM_RE = re.compile(r"[A-Za-z](?:\.[A-Za-z])+")
_VERSION_RE = re.compile(r"[vV]?\d+(?:\.\d+)*")


def _scan_token_back(text: str, index: int) -> str:
    start = index
    while start > 0 and text[start - 1] in _TOKEN_CHARS:
        start -= 1
    return text[start:index]


def _scan_token_forward(text: str, index: int) -> str:
    end = index + 1
    while end < len(text) and text[end] in _TOKEN_CHARS:
        end += 1
    return text[index + 1:end]


def _is_protected_token(token: str) -> bool:
    """token 是否属于「点号不算句末」的缩写/首字母缩写（无需看后文）。"""
    if not token:
        return False
    core = token.rstrip(".").lower()
    if core in LATIN_ABBREVIATIONS or core in DOTTED_ABBREVIATIONS:
        return True
    return bool(_INITIALISM_RE.fullmatch(token.rstrip(".")))


def _is_protected_boundary(prev_token: str, next_token: str) -> bool:
    """结合后一个词判断：称谓看大写词、编号前缀看数字/罗马数字。"""
    if _is_protected_token(prev_token):
        return True
    core = prev_token.rstrip(".").lower()
    if core in TITLES:
        return bool(next_token[:1].isupper())
    if core in NUMBER_PREFIXES:
        head = next_token[:1]
        if head.isdigit():
            return True
        return next_token.rstrip(".").lower() in _ROMAN_NUMERALS
    return False


def _next_word(text: str, index: int) -> str:
    """index 之后跳过空白后的下一个 token（用于「点号 + 空格」分支）。"""
    j = index + 1
    while j < len(text) and text[j] in " \t":
        j += 1
    end = j
    while end < len(text) and text[end] in _TOKEN_CHARS:
        end += 1
    return text[j:end]


def _keeps_token(text: str, index: int) -> bool:
    """点号是否属于同一 token（路径/版本/域名/缩写），是则不在此处断句。"""
    prev_token = _scan_token_back(text, index)
    next_token = _scan_token_forward(text, index)
    if not prev_token:
        # ".kwey"：点号位于 token 起始，按路径片段处理
        return True
    if "@" in prev_token or "@" in next_token:
        return True
    if _VERSION_RE.fullmatch(prev_token):
        return True
    if prev_token.isdigit() and next_token[:1].isdigit():
        return True
    if next_token.lower() in _FILE_TAILS or prev_token.lower() in _FILE_TAILS:
        return True
    if _is_protected_boundary(prev_token, next_token):
        return True
    # 跨点拼接后再判：U.S.A / Ph.D 这类单点看不出全貌
    if _is_protected_token(prev_token + "." + next_token):
        return True
    return False


def _is_sentence_end(text: str, index: int) -> bool:
    nxt = text[index + 1] if index + 1 < len(text) else ""
    if nxt and nxt in _ASCII_TERMINALS:
        return False  # "..." / "?!": 由连写末尾统一判定
    prev_token = _scan_token_back(text, index)
    if not nxt or nxt.isspace() or nxt in _CLOSERS:
        return not _is_protected_boundary(prev_token, _next_word(text, index))
    if nxt.isalnum() or nxt in "_-":
        return not _keeps_token(text, index)
    return True


def _split_sentences(text: str) -> List[str]:
    out: List[str] = []
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\r\n":
            out.append(text[start:i])
            i += 1
            start = i
            continue
        if ch in _CJK_TERMINALS:
            j = i + 1
            while j < n and (text[j] in _CJK_TERMINALS or text[j] in _ASCII_TERMINALS):
                j += 1
            while j < n and text[j] in _CLOSERS:
                j += 1
            out.append(text[start:j])
            i = j
            start = j
            continue
        if ch in _ASCII_TERMINALS and _is_sentence_end(text, i):
            j = i + 1
            while j < n and text[j] in _CLOSERS:
                j += 1
            out.append(text[start:j])
            while j < n and text[j] in " \t":
                j += 1
            i = j
            start = j
            continue
        i += 1
    out.append(text[start:])
    return out


def _sentences(text: str) -> List[str]:
    """按行与中英文句读切分；保留原顺序，过滤过短片段。"""
    out: List[str] = []
    for part in _split_sentences(text):
        clean = re.sub(r"\s+", " ", part).strip()
        if len(clean) < 4:
            continue
        out.append(clean[:1000])
    return out


def _add_candidate(
    bucket: Dict[str, List[Dict[str, Any]]],
    seen: Dict[Tuple[str, str], Dict[str, Any]],
    slot: str,
    text: str,
    event: Dict[str, Any],
    quote: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    if len(bucket[slot]) >= MAX_CANDIDATES_PER_SLOT:
        return
    key = (slot, re.sub(r"\s+", "", text))
    existing = seen.get(key)
    if existing is not None:
        if event["id"] not in existing["source_event_ids"]:
            existing["source_event_ids"].append(event["id"])
        return
    item: Dict[str, Any] = {
        "slot": slot,
        "text": text,
        "source_event_ids": [event["id"]],
        "quote": quote,
    }
    if extra:
        item.update(extra)
    seen[key] = item
    bucket[slot].append(item)


def extract(doc: Dict[str, Any]) -> Dict[str, Any]:
    """从规范化文档提取六类槽位；每条候选都带 source_event_ids。

    ``omissions`` 记录：空文本事件、被截断的引用段、因环境/轮次限制而
    「未实测」的输入（不当作证伪），以及超出单槽上限被丢弃的候选计数。
    """
    candidates: Dict[str, List[Dict[str, Any]]] = {slot: [] for slot in SLOT_KEYS}
    seen: Dict[Tuple[str, str], Dict[str, Any]] = {}
    omissions: List[Dict[str, Any]] = []
    event_meta: Dict[str, Dict[str, Any]] = {e["id"]: e for e in doc["events"]}
    quote_by_event: Dict[str, str] = {}
    slot_drop = 0
    quote_truncated = 0

    for event in doc["events"]:
        eid, kind, text = event["id"], event["kind"], event["text"]
        if not text.strip():
            omissions.append(
                {
                    "event_id": eid,
                    "reason": "empty_text",
                    "detail": "事件正文为空，未参与提取；原文仍在来源会话中",
                    "accessible": True,
                }
            )
            continue

        for sentence in _sentences(text):
            quote = sentence[:MAX_QUOTE_CHARS]
            if len(sentence) > MAX_QUOTE_CHARS:
                quote_truncated += 1
                omissions.append(
                    {
                        "event_id": eid,
                        "reason": "quote_truncated",
                        "detail": f"引用段超过 {MAX_QUOTE_CHARS} 字符，已截断；完整原文在来源会话",
                        "accessible": True,
                    }
                )

            for slot, (pattern, allowed_kinds) in _RULES.items():
                if kind not in allowed_kinds or not pattern.search(sentence):
                    continue

                if slot == "refutations" and _ENV_LIMIT.search(sentence):
                    # 环境限制 / 轮次上限不是方案失败，如实标为未实测。
                    omissions.append(
                        {
                            "event_id": eid,
                            "reason": "environment_or_round_limit_not_refutation",
                            "detail": quote,
                            "accessible": True,
                            "note": "未实测，不作为证伪证据",
                        }
                    )
                    break

                extra: Dict[str, Any] = {}
                if slot == "constraints":
                    extra["scope"] = "user_explicit"
                    extra["authorization"] = True
                elif slot == "refutations":
                    extra["evidence_kind"] = kind
                    extra["not_tested"] = bool(_UNVERIFIED.search(sentence))
                elif slot == "open_items":
                    extra["status"] = (
                        "done_claimed"
                        if _DONE_CLAIM.search(sentence)
                        else "open"
                    )
                    extra["evidence"] = (
                        "tool_result" if kind == "tool_result" else kind
                    )
                elif slot == "knowledge_candidates":
                    extra["confidence_type"] = "rule_candidate"
                    extra["requires_user_confirmation"] = bool(
                        _PREFERENCE.search(sentence)
                    )

                if len(candidates[slot]) >= MAX_CANDIDATES_PER_SLOT:
                    slot_drop += 1
                    continue
                _add_candidate(
                    candidates, seen, slot, sentence, event, quote, extra
                )
                quote_by_event.setdefault(eid, quote)

    # 兜底：无来源锚点的候选一律不入库（防御性；正常路径不会触发）。
    dropped_no_evidence = 0
    for slot in SLOT_KEYS:
        kept = [c for c in candidates[slot] if c.get("source_event_ids")]
        dropped_no_evidence += len(candidates[slot]) - len(kept)
        candidates[slot] = kept

    # sources 只收录被候选实际引用的来源事件（锚点 → 最小引用段）。
    referenced: List[str] = []
    for slot in SLOT_KEYS:
        for item in candidates[slot]:
            for eid in item["source_event_ids"]:
                if eid not in referenced:
                    referenced.append(eid)
    sources = {
        eid: {
            "kind": event_meta[eid]["kind"],
            "ts": event_meta[eid]["ts"],
            "quote": quote_by_event.get(eid, ""),
        }
        for eid in referenced
    }

    if slot_drop:
        omissions.append(
            {
                "event_id": None,
                "reason": "slot_cap",
                "detail": f"单槽最多 {MAX_CANDIDATES_PER_SLOT} 条，{slot_drop} 条候选未进入草案",
                "accessible": True,
            }
        )

    stats = {
        "events": len(doc["events"]),
        "chars": doc["stats"]["chars"],
        "candidates": {slot: len(candidates[slot]) for slot in SLOT_KEYS},
        "total_candidates": sum(len(candidates[slot]) for slot in SLOT_KEYS),
        "omissions": len(omissions),
        "dropped_no_evidence": dropped_no_evidence,
        "quote_truncated": quote_truncated,
    }
    return {
        "candidates": candidates,
        "sources": sources,
        "omissions": omissions,
        "stats": stats,
    }


def build_hash(
    doc: Dict[str, Any],
    candidates: Dict[str, List[Dict[str, Any]]],
    omissions: List[Dict[str, Any]],
) -> str:
    """服务端构建 hash：输入 + 解析器/模板版本，不采信模型或客户端声明。"""
    return _sha256(
        _canonical(
            {
                "schema_version": doc.get("schema_version", SCHEMA_VERSION),
                "export_hash": doc["export_hash"],
                "parser_version": doc["parser_version"],
                "template_version": TEMPLATE_VERSION,
                "model": "rule-based",
                "source": {
                    "agent": doc["source"]["agent"],
                    "session_id": doc["source"]["session_id"],
                },
                "goal": doc.get("goal", ""),
                "candidates": candidates,
                "omissions": omissions,
            }
        )
    )


def evidence_hash(sources: Dict[str, Dict[str, Any]]) -> str:
    """引用段指纹：批准前校验证据段未被改写；值来自实际输入切片。"""
    return _sha256(_canonical(sources))


def _result(doc: Dict[str, Any], extracted: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "parser_version": PARSER_VERSION,
        "source": doc["source"],
        "goal": doc["goal"],
        "retention": doc["retention"],
        "export_hash": doc["export_hash"],
        "client_export_hash": doc["client_export_hash"],
        "idempotency_key": idempotency_key(doc),
        "build_hash": build_hash(
            doc, extracted["candidates"], extracted["omissions"]
        ),
        "evidence_hash": evidence_hash(extracted["sources"]),
        **extracted,
    }


def idempotency_key(doc: Dict[str, Any]) -> str:
    """agent + session_id + 服务端 export_hash + 解析版本（§6.5）。"""
    return "|".join(
        (
            doc["source"]["agent"],
            doc["source"]["session_id"],
            doc["export_hash"],
            str(doc["parser_version"]),
        )
    )


def preview(payload: Any) -> Dict[str, Any]:
    """离线预览：只返回候选 / 来源 / 遗漏 / preview_hash，不落盘、不产生 draft_id。"""
    doc = validate_payload(payload)
    extracted = extract(doc)
    result = _result(doc, extracted)
    preview_hash = _sha256(
        _canonical(
            {
                "export_hash": doc["export_hash"],
                "parser_version": doc["parser_version"],
                "candidates": result["candidates"],
                "omissions": result["omissions"],
            }
        )
    )
    return {
        **result,
        "preview_hash": preview_hash,
        "persisted": False,
        "note": (
            "离线预览：未创建草案 / 普通笔记，未入队；需要持久待审草案请用 "
            "kwey.session.distill。同输入 hash 可相同，但重复生成结果不承诺确定一致。"
        ),
    }


