"""Provider 协议层纯函数（从 provider.py 抽出）：SSE 解析、tool_calls 累积、
关键词候选、ProviderError 与 JSON 提取 / chat_json。

零第三方依赖、不持有任何 vault 状态；provider.py 会原样 re-export 这些名字，
外部 ``from app.agent.provider import ...`` 保持不变。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterator, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from app.agent.provider import AgentProvider


# 自然语言指令 → 检索关键词：只用于「整句检索零命中」时二次召回。
# FTS5 的多个 term 是 AND 语义，中文长句直接当 query 通常命中不了；
# 这里剥掉常见指令动词 / 代词 / 量词，再按词窗取候选，不改变首轮查询。
_INSTRUCTION_STOPWORDS = {
    "帮我", "帮忙", "请", "把", "将", "给", "对", "将以下", "这些", "那些",
    "这个", "那个", "所有", "全部", "相关", "有关", "关于", "按照", "根据",
    "按照以下", "一下", "一些", "然后", "并且", "以及", "还有", "需要",
    "整理", "归纳", "总结", "分类", "归类", "归档", "合并", "拆分",
    "调整", "优化", "重命名", "移动", "复制", "删除", "清理", "标记",
    "笔记", "文档", "文件", "内容", "主题", "条目", "记录",
    "the", "a", "an", "and", "or", "to", "of", "for", "with", "please",
    "organize", "organise", "notes", "note", "files", "file", "all", "these",
    "的", "了", "和", "与", "及", "按", "在", "是", "有", "为", "并",
}
_STOPWORD_RE = re.compile(
    "|".join(
        re.escape(w) for w in sorted(_INSTRUCTION_STOPWORDS, key=len, reverse=True)
        if re.search(r"[\u4e00-\u9fff]", w)
    )
)
_ASCII_STOPWORD_RE = re.compile(
    r"\b(?:"
    + "|".join(
        re.escape(w) for w in sorted(_INSTRUCTION_STOPWORDS, key=len, reverse=True)
        if not re.search(r"[\u4e00-\u9fff]", w)
    )
    + r")\b",
    re.IGNORECASE,
)
_KEYWORD_SPAN_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_]{2,}")


def _keyword_candidates(text: str, limit: int = 24) -> List[str]:
    """从自然语言指令提取检索关键词候选（去停用词 + 中文 2–4 字词窗）。"""
    cleaned = _STOPWORD_RE.sub(" ", text or "")
    cleaned = _ASCII_STOPWORD_RE.sub(" ", cleaned)
    out: List[str] = []
    seen = set()

    def add(word: str) -> None:
        word = word.strip()
        if len(word) < 2 or word.lower() in seen:
            return
        seen.add(word.lower())
        out.append(word)

    for match in _KEYWORD_SPAN_RE.finditer(cleaned):
        token = match.group(0)
        if not re.search(r"[\u4e00-\u9fff]", token):
            add(token)  # ASCII 词整体作为一个候选
            continue
        n = len(token)
        if n <= 6:
            add(token)
        else:
            # 长中文串没有分词器：优先 4/3/2 字滑动窗口（长窗口更具体，先试）
            for size in (4, 3, 2):
                for i in range(0, n - size + 1):
                    add(token[i: i + size])
        if len(out) >= limit:
            break
    return out[:limit]


# 代码围栏：```json ... ``` / ``` ... ```
_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE
)


class ProviderError(Exception):
    """Provider 未配置或调用失败（消息清晰，不暴露 api_key）。"""


def _strip_fence(text: str) -> str:
    """剥离 ```json ... ``` 代码围栏；无围栏时原样去空白返回。"""
    stripped = text.strip()
    match = _FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _iter_sse_data(resp: Any) -> Iterator[str]:
    """迭代 SSE 响应的 ``data:`` 负载（多行 data 以换行拼接，空行派发）。

    - 忽略注释行（``:`` 开头的心跳）与 ``event:`` / ``id:`` / ``retry:`` 字段；
    - 容忍 CRLF 与 EOF 前未补空行的最后一帧（厂商实现差异）。
    """
    data_lines: List[str] = []
    for raw in resp:
        if isinstance(raw, bytes):
            line = raw.decode("utf-8", errors="replace")
        else:
            line = str(raw)
        line = line.rstrip("\r\n")
        if line == "":
            if data_lines:
                yield "\n".join(data_lines)
                data_lines = []
            continue
        if line.startswith(":"):
            continue  # SSE 注释 / 心跳
        if line.startswith("data:"):
            value = line[5:]
            if value.startswith(" "):
                value = value[1:]
            data_lines.append(value)
    if data_lines:
        yield "\n".join(data_lines)


def _content_text(piece: Any) -> str:
    """delta.content → 文本：兼容字符串与多模态 parts 数组。"""
    if isinstance(piece, str):
        return piece
    if isinstance(piece, list):
        parts: List[str] = []
        for item in piece:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _accumulate_tool_calls(
    calls: Dict[int, Dict[str, Any]], chunks: Any
) -> None:
    """把流式 tool_calls 增量按 index 拼装成完整调用（name/arguments 分片到达）。"""
    if not isinstance(chunks, list):
        return
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        index = chunk.get("index")
        if not isinstance(index, int) or isinstance(index, bool):
            # 少数兼容网关流式 tool_calls 不带 index：带新 id 视为新调用，
            # 否则续写最近一个调用（避免把同一次调用的参数分片拆成多个残废调用）。
            if chunk.get("id") or not calls:
                index = len(calls)
            else:
                index = max(calls)
        entry = calls.setdefault(
            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if chunk.get("id"):
            entry["id"] = str(chunk["id"])
        fn = chunk.get("function")
        if isinstance(fn, dict):
            name = fn.get("name")
            if isinstance(name, str) and name:
                entry["function"]["name"] = name
            args = fn.get("arguments")
            if isinstance(args, str) and args:
                entry["function"]["arguments"] += args
            elif isinstance(args, dict):
                entry["function"]["arguments"] = json.dumps(args, ensure_ascii=False)


# --------------------------------------------------------------------- 共用辅助
def thinking_off_body(provider: "AgentProvider") -> Dict[str, Any]:
    """DashScope（qwen3 系）默认开思考，一次结构化生成会先产数万字推理。

    只在阿里云官方兼容端点关闭思考；其它网关不附加未知字段，免得被 400 拒绝。
    """
    from urllib.parse import urlparse

    host = (urlparse(str(provider.config.get("endpoint") or "")).hostname or "").lower()
    return {"enable_thinking": False} if host.endswith("aliyuncs.com") else {}


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出里抠出第一个 JSON 对象（容忍 ``` 围栏与前后废话）。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0]
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start: end + 1])
        except (ValueError, TypeError):
            return None
    return data if isinstance(data, dict) else None


def chat_json(
    provider: "AgentProvider",
    messages: List[Dict[str, Any]],
    *,
    timeout: float = 90.0,
) -> Dict[str, Any]:
    """chat + 关闭思考 + 400/422 自动去扩展字段重试 + 解析 JSON 对象。

    失败抛 ProviderError（消息可直接展示给用户）。
    """
    extra = thinking_off_body(provider)
    try:
        result = provider.chat(messages, extra_body=extra, timeout=timeout)
    except ProviderError as exc:
        if extra and ("HTTP 400" in str(exc) or "HTTP 422" in str(exc)):
            result = provider.chat(messages, timeout=timeout)
        else:
            raise
    data = extract_json_object(str(result.get("content") or ""))
    if data is None:
        raise ProviderError("模型返回的不是合法 JSON，请换个说法再试")
    return data
