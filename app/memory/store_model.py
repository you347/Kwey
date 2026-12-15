"""F3 记忆存储的数据模型与纯函数（从 store.py 抽出）。

包含 MemoryEntry、时间/归一化/去重工具、条目解析与序列化（bullet ↔ entry）、
评分函数。只依赖入参，不持有 vault 状态；store.py 只保留读写编排与锁。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------- 常量
_DEFAULT_CATEGORY: Dict[str, str] = {
    "projects": "project",
    "profile": "preference",
    "lessons": "practice",
}

# projects 衰减最快（项目会结束），profile 最稳定，lessons 按复用频率缓慢衰减
HALF_LIFE_DAYS: Dict[str, float] = {
    "projects": 7.0,
    "profile": 180.0,
    "lessons": 30.0,
}

MIN_WEIGHT = 0.05   # 权重下限（再低没有注入价值）
MAX_WEIGHT = 5.0    # 权重上限（防止单条记忆霸占配额）
MAX_CONTENT = 2000  # 单条内容字符上限

# 列表条目：- 内容 / * 内容 / 1. 内容
_BULLET_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+(?P<body>.+?)\s*$")
# 行尾元数据注释
_META_RE = re.compile(r"\s*<!--\s*(?P<meta>.+?)\s*-->\s*$")
_META_SPLIT_RE = re.compile(r"\s*[·;；｜|]\s*")
_META_PAIR_RE = re.compile(r"^(?P<key>[A-Za-z_]+)\s*[:=]\s*(?P<value>.*)$")


# ---------------------------------------------------------------------- 工具
def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(dt: datetime) -> str:
    """datetime → ISO 8601（本地时区、秒级）。"""
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone().isoformat(timespec="seconds")


def _parse_ts(value: Any) -> Optional[datetime]:
    """宽松解析时间：ISO 字符串 / 日期 / 时间戳 / datetime（含 YAML 的 date）；失败返回 None。"""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):  # YAML ``last_used: 2026-11-10`` 会被解析成 date
        dt = datetime(value.year, value.month, value.day)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            dt = datetime.fromtimestamp(float(value))
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.strptime(text[:10], "%Y-%m-%d")
            except ValueError:
                return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()  # 无时区按本地时间处理
    return dt


def _norm(text: str) -> str:
    """去重归一化：大小写 / 空白 / 常见标点不计差异。"""
    lowered = str(text or "").lower()
    return re.sub(r"[\s，。！？、,.!?;；:：\"'“”‘’（）()\[\]【】<>《》·…—-]+", "", lowered)


def _similar(a: str, b: str) -> float:
    """相似度（0~1）：归一化相等 → 1；一方是另一方的「精简版」→ 1；其余 → 0。

    刻意不用 difflib 的编辑距离：中文里一字之差（「低价值」/「高价值」）相似度就有
    0.9，按阈值合并会把不同记忆吞掉。这里只认「完全同义」与「包含关系」，
    保证去重可预期、不丢信息。
    """
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) < 8:
        return 0.0
    if short in long and len(short) / len(long) >= 0.85:
        return 1.0
    return 0.0


def _clip_weight(value: Any, default: float = 1.0) -> float:
    try:
        weight = float(value)
    except (TypeError, ValueError):
        return default
    return round(max(MIN_WEIGHT, min(MAX_WEIGHT, weight)), 3)


def _title_of(path: Any) -> str:
    """vault 相对路径 → 笔记标题（去目录与扩展名）。"""
    text = str(path or "").replace("\\", "/").strip()
    name = text.rsplit("/", 1)[-1]
    return re.sub(r"\.(md|markdown)$", "", name, flags=re.IGNORECASE) or text or "未命名"


def _norm_path(path: Any) -> str:
    text = str(path or "").replace("\\", "/").strip().lstrip("./")
    return re.sub(r"\.(md|markdown)$", "", text, flags=re.IGNORECASE)


def _make_id(section: str, content: str) -> str:
    digest = hashlib.sha1(f"{section}\x00{_norm(content)}".encode("utf-8")).hexdigest()
    return f"m-{digest[:8]}"


# ---------------------------------------------------------------------- 条目
@dataclass
class MemoryEntry:
    """单条记忆。``section`` 只在内存里标注来源分区，不写入文件。"""

    id: str
    category: str
    content: str
    weight: float = 1.0
    last_used: str = ""
    source: str = "manual"
    section: str = field(default="", compare=False)

    def to_dict(self, score: Optional[float] = None) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "content": self.content,
            "weight": self.weight,
            "last_used": self.last_used,
            "source": self.source,
            "section": self.section,
        }
        if score is not None:
            data["score"] = score
        return data


# ---------------------------------------------------------------------- 解析 / 序列化
def parse_meta(raw: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for chunk in _META_SPLIT_RE.split(raw or ""):
        pair = _META_PAIR_RE.match(chunk.strip())
        if pair:
            result[pair.group("key").strip().lower()] = pair.group("value").strip()
    return result


def clean_content(content: Any, max_content: int = MAX_CONTENT) -> str:
    """单条内容规范化：去首尾空白、压成单行（列表条目不允许换行）。"""
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    if not text:
        raise ValueError("记忆内容不能为空")
    if len(text) > max_content:
        raise ValueError(f"单条记忆过长（上限 {max_content} 字）")
    return text


def build_entry(
    section: str,
    content: str,
    *,
    id_value: Any = None,
    category: Any = None,
    weight: Any = None,
    last_used: Any = None,
    source: Any = None,
    fallback: Optional[datetime] = None,
) -> MemoryEntry:
    entry_id = str(id_value or "").strip()[:40] or _make_id(section, content)
    cat = str(category or "").strip()[:32] or _DEFAULT_CATEGORY[section]
    src = str(source or "").strip()[:32] or "manual"
    ts = _parse_ts(last_used) or fallback or _now()
    return MemoryEntry(
        id=entry_id,
        category=cat,
        content=content,
        weight=_clip_weight(weight),
        last_used=_iso(ts),
        source=src,
        section=section,
    )


def entry_from_mapping(
    item: Any, section: str, fallback: datetime, max_content: int = MAX_CONTENT
) -> Optional[MemoryEntry]:
    if isinstance(item, str):
        content, meta = item, {}
    elif isinstance(item, dict):
        content, meta = item.get("content"), item
    else:
        return None
    try:
        text = clean_content(content, max_content)
    except ValueError:
        return None
    return build_entry(
        section,
        text,
        id_value=meta.get("id"),
        category=meta.get("category"),
        weight=meta.get("weight"),
        last_used=meta.get("last_used"),
        source=meta.get("source"),
        fallback=fallback,
    )


def entry_from_line(
    line: str, section: str, fallback: datetime, max_content: int = MAX_CONTENT
) -> Optional[MemoryEntry]:
    stripped = line.strip()
    if not stripped or stripped.startswith(("#", ">", "```")):
        return None
    match = _BULLET_RE.match(stripped)
    if not match:
        return None
    body = match.group("body")
    meta: Dict[str, str] = {}
    meta_match = _META_RE.search(body)
    if meta_match:
        body = body[: meta_match.start()].strip()
        meta = parse_meta(meta_match.group("meta"))
    try:
        text = clean_content(body, max_content)
    except ValueError:
        return None
    return build_entry(
        section,
        text,
        id_value=meta.get("id"),
        category=meta.get("category"),
        weight=meta.get("weight"),
        last_used=meta.get("last_used"),
        source=meta.get("source"),
        fallback=fallback,
    )


def split_surrounding(body: str) -> Tuple[List[str], List[str]]:
    """把正文切成「条目块之前 / 之后」两段，用于保留用户手写的散文与备注。"""
    lines = body.splitlines()
    bullet_idx = [i for i, line in enumerate(lines) if _BULLET_RE.match(line.strip())]
    if not bullet_idx:
        return lines, []
    return lines[: bullet_idx[0]], lines[bullet_idx[-1] + 1:]


def trim_blank_edges(lines: List[str]) -> List[str]:
    result = list(lines)
    while result and not result[0].strip():
        result.pop(0)
    while result and not result[-1].strip():
        result.pop()
    return result


def escape_content(content: str) -> str:
    """避免正文里的 ``-->`` 提前闭合元数据注释。"""
    return content.replace("-->", "—>")


def meta_comment(entry: MemoryEntry) -> str:
    return (
        "<!-- "
        f"id: {entry.id} · category: {entry.category} · weight: {entry.weight:g}"
        f" · last_used: {entry.last_used} · source: {entry.source}"
        " -->"
    )


def score_entry(entry: MemoryEntry, section: str, now: Optional[datetime] = None) -> float:
    """排序分 = weight × 时间衰减（按分区半衰期做指数衰减）。"""
    now = now or _now()
    ts = _parse_ts(entry.last_used) or now
    age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
    half_life = HALF_LIFE_DAYS.get(section, 30.0)
    return round(entry.weight * (0.5 ** (age_days / half_life)), 4)
