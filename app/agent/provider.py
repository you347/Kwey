"""Agent Provider 适配器：读取 ``<vault>/.kwey/provider.json``，调用外部 LLM 生成结构化 ops。

零新第三方依赖：HTTP 走标准库 ``urllib.request``。
- ``openai`` 协议：POST ``<endpoint>/chat/completions``（OpenAI Chat Completions 兼容格式）。
- ``http`` 协议：POST ``<endpoint>``，直接发 ``{instruction, context}``。

返回的 ops 为 ``list[dict]``，交给 :mod:`app.agent.ops` 做校验 / 预演 / 应用。

安全：``ProviderError`` 消息绝不回显 ``api_key``；配置损坏时静默回退默认值。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.parser import frontmatter as fm_mod
from app.paths import PathError, is_ignored, normalize_rel, validate_relative
from app.telemetry import timed

# 缺省配置（字段均可选，缺省给合理默认）
DEFAULTS: Dict[str, Any] = {
    "endpoint": "",              # 空表示未配置任何 Provider
    "api_key": "",
    "model": "gpt-4o-mini",
    "protocol": "openai",        # openai | http
    "timeout": 30.0,
    "max_context_chars": 12000,
    # 模型单价（元 / 百万 token，可选）：用于估算值班每轮费用并与金额预算比较；
    # 保持 0 表示未配置单价，只记录 token 不估算金额。
    "price_input_per_million": 0.0,
    "price_output_per_million": 0.0,
}

# OpenAI 协议要求的 system 提示：约束模型只输出 JSON
SYSTEM_PROMPT = '只返回 JSON: {"ops":[...]}'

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
            index = len(calls)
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


class AgentProvider:
    """vault 级 Provider 门面。``root`` 为 vault 绝对路径。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.config: Dict[str, Any] = self._load_config()
        # 最近一次 chat() 的 usage（OpenAI 兼容响应含 usage 时才有值）；供值班核算金额预算。
        self.last_usage: Optional[Dict[str, int]] = None

    # ------------------------------------------------------------------ config
    def _load_config(self) -> Dict[str, Any]:
        """读 ``.kwey/provider.json``，字段可选，缺失 / 损坏均回退默认值。"""
        cfg = dict(DEFAULTS)
        path = self.root / ".kwey" / "provider.json"
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for key in DEFAULTS:
                        if key in raw and raw[key] is not None:
                            cfg[key] = raw[key]
            except (json.JSONDecodeError, OSError, ValueError):
                # 损坏配置回退默认值，不把文件内容 / 密钥写进异常
                pass
        # 协议收敛到合法枚举
        if cfg.get("protocol") not in ("openai", "http"):
            cfg["protocol"] = "openai"
        # 数值字段做类型收敛，避免配置里写字符串导致 urlopen 报错
        try:
            cfg["timeout"] = float(cfg["timeout"])
        except (TypeError, ValueError):
            cfg["timeout"] = DEFAULTS["timeout"]
        try:
            cfg["max_context_chars"] = int(cfg["max_context_chars"])
        except (TypeError, ValueError):
            cfg["max_context_chars"] = DEFAULTS["max_context_chars"]
        for key in ("price_input_per_million", "price_output_per_million"):
            try:
                value = float(cfg.get(key, 0) or 0)
            except (TypeError, ValueError):
                value = 0.0
            cfg[key] = value if value >= 0 else 0.0
        return cfg

    @property
    def configured(self) -> bool:
        """是否已配置可用 endpoint。"""
        return bool(str(self.config.get("endpoint") or "").strip())

    # ------------------------------------------------------------------ context
    def build_context(
        self,
        vault: Any = None,
        paths: Optional[List[str]] = None,
        max_chars: int = 12000,
    ) -> str:
        """构建上下文字符串：读笔记标题 + 正文，按字符数预算截断。

        这是**无索引时的兜底**：正常整理 / 编译走 :meth:`build_agent_context`
        （索引相关性召回）。本方法仅在未显式给 paths 且索引不可用时按字母序取前 50 篇。

        Args:
            vault: 可选。传入带 ``paths.root`` 的对象（如 VaultService）时以其为根，
                便于与 ``deps.require_vault()`` 对接；为 None 时用 ``self.root``。
            paths: 指定笔记的 vault 相对路径列表（非法路径跳过）；
                缺省扫描当前库前若干篇 md（排除系统保留目录）。
            max_chars: 上下文最大字符数（token 预算的字符数近似）。
        """
        root = self._resolve_root(vault)
        if paths:
            safe: List[str] = []
            for p in paths:
                try:
                    safe.append(validate_relative(p))
                except PathError:
                    continue  # 拒绝目录穿越 / 保留目录，避免读到 vault 外文件
            rels = safe
        else:
            rels = self._list_notes(root)

        budget = max(0, int(max_chars))
        chunks: List[str] = []
        used = 0
        for rel in rels:
            if not rel or used >= budget:
                break
            doc = self._read_doc(root, rel)
            if doc is None:
                continue
            title, body = doc
            block = f"# {title} ({rel})\n{body}\n"
            remaining = budget - used
            if len(block) > remaining:
                block = block[:remaining]
            chunks.append(block)
            used += len(block)
        return "".join(chunks)

    def _resolve_root(self, vault: Any) -> Path:
        if vault is None:
            return self.root
        # VaultService / 任何带 paths.root 的对象
        vp = getattr(getattr(vault, "paths", None), "root", None)
        if vp:
            return Path(vp)
        if isinstance(vault, (str, Path)):
            return Path(vault)
        return self.root

    @staticmethod
    def _list_notes(root: Path) -> List[str]:
        """扫描 vault 内前若干篇 md（排除系统保留目录），稳定排序。"""
        if not root.is_dir():
            return []
        rels: List[str] = []
        for p in sorted(root.rglob("*"), key=lambda x: x.as_posix().lower()):
            if not p.is_file() or p.suffix.lower() not in (".md", ".markdown"):
                continue
            try:
                rel = normalize_rel(p.relative_to(root).as_posix())
            except ValueError:
                continue
            if is_ignored(rel):
                continue
            rels.append(rel)
            if len(rels) >= 50:  # 「前若干篇」上限，避免超大库扫描过久
                break
        return rels

    @staticmethod
    def _read_doc(root: Path, rel: str) -> Optional[Tuple[str, str]]:
        """读单篇 → ``(title, body)``；不存在 / 坏文件返回 None。"""
        try:
            abs_path = root.joinpath(*rel.split("/"))
            if not abs_path.is_file():
                return None
            raw = abs_path.read_text(encoding="utf-8-sig")
        except OSError:
            return None
        fm, body = fm_mod.parse_frontmatter(raw)
        title = (
            str(fm.get("title") or "").strip()
            or rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        )
        return title, body

    def _live_vault(self, vault: Any = None) -> Any:
        """取带 ``db`` / ``read_note`` 的 VaultService：显式传入优先，其次复用进程单例。

        与 ``self.root`` 不一致的单例（多库并行 / 测试临时目录）不复用，避免
        把另一个库的内容塞进当前指令上下文。拿不到索引服务时返回 None。
        """
        if vault is not None and getattr(vault, "db", None) is not None:
            return vault
        try:  # 延迟导入：deps 在模块顶层 import 本类，顶层反向 import 会成环
            from app.api import deps

            svc = deps.get_vault()
        except Exception:  # noqa: BLE001 —— 非 FastAPI 进程（CLI / 单测直调）没有 deps 可用
            return None
        if svc is None or getattr(svc, "db", None) is None:
            return None
        try:
            same_root = Path(svc.paths.root).resolve() == self.root.resolve()
        except (OSError, AttributeError):
            return None
        return svc if same_root else None

    def _focus_query(self, service: Any, instruction: str) -> str:
        """从指令里挑一个真正能命中的检索式（只探测元数据，不读正文）。"""
        try:
            from app.index.context import select_files
        except Exception:  # noqa: BLE001 —— 索引模块不可用时不做二次召回
            return ""
        best, best_score = "", -1.0
        for candidate in _keyword_candidates(instruction):
            try:
                hits = select_files(service, candidate, limit=3)
            except Exception:  # noqa: BLE001 —— 单个候选语法/图异常不影响其它候选
                continue
            if not hits:
                continue
            try:
                score = float(hits[0].get("score") or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            if score > best_score:
                best, best_score = candidate, score
        return best

    def build_agent_context(
        self,
        instruction: str,
        paths: Optional[List[str]] = None,
        vault: Any = None,
        max_chars: Optional[int] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """为整理 / 编译指令组装真实上下文，返回 ``(text, sources)``。

        - 未显式给 ``paths``：走 :func:`app.index.context.build_context`
          （FTS + 向量 + 链接图扩展 + 字符预算），以指令本身为 query；
        - 显式给 ``paths``：只读这些笔记（调用方已限定范围，保持原有语义）；
        - 索引不可用 / 空库：回退到按字母序扫描前 50 篇（见 ``_list_notes``）。

        ``sources`` 与 ``index.context.build_context`` 完全一致（path/score/reason），
        供调用方溯源；``run()`` 不改变返回 payload，故只使用 ``text``。
        """
        budget = int(self.config["max_context_chars"] if max_chars is None else max_chars)
        if paths:
            return self.build_context(paths=paths, max_chars=budget), []

        service = self._live_vault(vault)
        if service is not None:
            try:
                from app.index.context import build_context as index_build_context

                built = index_build_context(
                    service, instruction or "", max_chars=budget
                )
            except Exception:  # noqa: BLE001 —— 索引/图异常不得阻断 Provider 调用，按空库处理
                built = None
            if built and not built.get("sources") and (instruction or "").strip():
                # 整句当检索式时 FTS 多词 AND 常零命中：用指令关键词再召回一次，
                # 仍以 build_context 组装（保证 sources / 预算 / 图扩展语义不变）。
                # 二次召回失败不影响首轮结果（至少还有主索引可用）。
                try:
                    focused = self._focus_query(service, instruction)
                    if focused:
                        retry = index_build_context(service, focused, max_chars=budget)
                        if retry and retry.get("sources"):
                            built = retry
                except Exception:  # noqa: BLE001
                    pass
            if built and str(built.get("text") or "").strip():
                return str(built["text"]), list(built.get("sources") or [])

        # 兜底（仅索引不可用 / 空库时）：未打开索引或索引里没有笔记，无法做
        # 相关性召回，只能按字母序取前 50 篇；正常路径不会走到这里。
        return self.build_context(paths=None, max_chars=budget), []

    # ------------------------------------------------------------------ run
    def run(
        self,
        instruction: str,
        paths: Optional[List[str]] = None,
        *,
        vault: Any = None,
    ) -> List[Dict[str, Any]]:
        """调用 Provider 生成 ops；未配置 / 网络失败 / 解析失败抛 ``ProviderError``。"""
        if not self.configured:
            raise ProviderError(
                "未配置 Agent Provider：请在 <vault>/.kwey/provider.json 中设置 "
                "endpoint 等字段，或改用请求体直接传入 ops 进行预演 / 应用"
            )
        context, _sources = self.build_agent_context(
            instruction, paths=paths, vault=vault
        )
        protocol = self.config["protocol"]
        if protocol == "openai":
            payload, url = self._openai_payload(instruction, context)
        else:
            payload, url = self._http_payload(instruction, context)
        raw_text = self._post(url, payload, use_bearer=(protocol == "openai"))
        return self._parse_ops(raw_text)

    def _openai_payload(
        self, instruction: str, context: str
    ) -> Tuple[Dict[str, Any], str]:
        """拼 OpenAI Chat Completions 请求；endpoint 已含 /chat/completions 则不重复拼。"""
        endpoint = str(self.config["endpoint"]).rstrip("/")
        url = (
            endpoint
            if endpoint.endswith("/chat/completions")
            else endpoint + "/chat/completions"
        )
        user_content = f"{context}\n\n{instruction}" if context else instruction
        body: Dict[str, Any] = {
            "model": self.config["model"],
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        return body, url

    def _http_payload(
        self, instruction: str, context: str
    ) -> Tuple[Dict[str, Any], str]:
        return (
            {"instruction": instruction, "context": context},
            str(self.config["endpoint"]),
        )

    def _request(
        self, url: str, payload: Dict[str, Any], use_bearer: bool
    ) -> urllib.request.Request:
        """构造 JSON POST 请求（含鉴权头）；api_key 只进请求头，绝不进日志 / 异常。"""
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if use_bearer:
            key = str(self.config.get("api_key") or "")
            if key:
                headers["Authorization"] = f"Bearer {key}"
        return urllib.request.Request(url, data=data, headers=headers, method="POST")

    @staticmethod
    def _http_provider_error(exc: urllib.error.HTTPError) -> "ProviderError":
        """HTTP 错误 → ProviderError；透出响应体关键信息但不回显密钥。"""
        # 透出响应体关键信息（如阿里云 "Workspace endpoint access denied"），
        # 否则用户只看到 403 无法判断是 key / 空间 / 模型哪一步出错。
        detail = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")[:400]
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                err = parsed.get("error") or parsed
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or "")[:200]
            if not detail:
                detail = raw[:160]
        except (ValueError, OSError, AttributeError):
            pass
        hint = ""
        if "workspace" in detail.lower() and "denied" in detail.lower():
            hint = "（专属工作空间 endpoint 与 API Key 归属不一致；改用公网端点 dashscope.aliyuncs.com/compatible-mode/v1 或换成 key 所属空间的 endpoint）"
        return ProviderError(
            f"Provider 返回 HTTP {exc.code}{('：' + detail) if detail else ''}，请检查 endpoint / model / API Key{hint}"
        )

    @staticmethod
    def _network_provider_error(exc: BaseException, limit: float) -> "ProviderError":
        """超时与真断网分开报：思考型模型动辄 200s，笼统说「网络不通」会误导排查。"""
        reason = getattr(exc, "reason", exc)
        timed_out = isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError)
        if not timed_out and "timed out" in str(reason).lower():
            timed_out = True
        if timed_out:
            return ProviderError(
                f"Provider 请求超时（{limit:.0f}s 无响应）：可能是模型长思考或 endpoint 慢，"
                "可换更快的模型，或调大 provider.json 的 timeout"
            )
        return ProviderError("Provider 网络请求失败，请检查 endpoint 与网络连通性")

    def _post(
        self,
        url: str,
        payload: Dict[str, Any],
        use_bearer: bool,
        timeout: Optional[float] = None,
    ) -> str:
        """用 urllib 发 POST，返回响应体文本；异常统一转 ``ProviderError``。

        ``timeout`` 为空时取配置值；一次性长任务（如主题生成）可单独放宽，
        不必改全局配置。
        """
        limit = float(self.config["timeout"] if timeout is None else timeout)
        req = self._request(url, payload, use_bearer)
        # 结构化日志：LLM 调用耗时 / 超时 / 失败类型（timed 自动记 ok 与 error）。
        # 只记超时配置，不记 URL（endpoint 可能带密钥查询串）。
        with timed("llm", "provider_call", timeout_s=limit):
            try:
                with urllib.request.urlopen(req, timeout=limit) as resp:
                    return resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                raise self._http_provider_error(exc) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise self._network_provider_error(exc, limit) from None

    @staticmethod
    def _parse_ops(raw_text: str) -> List[Dict[str, Any]]:
        """解析响应：取 choices[0].message.content 或整体 {"ops":[...]}，剥离代码围栏。"""
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            raise ProviderError("Provider 返回的不是合法 JSON") from None

        content: Any = data
        if isinstance(data, dict) and "choices" in data:
            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                raise ProviderError(
                    "Provider（openai 协议）响应缺少 choices[0].message.content"
                ) from None
            if isinstance(content, str):
                content = _strip_fence(content)
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    raise ProviderError(
                        "Provider 返回的内容（剥离代码围栏后）不是合法 JSON"
                    ) from None

        if isinstance(content, dict):
            ops = content.get("ops")
        elif isinstance(content, list):
            ops = content
        else:
            ops = None
        if not isinstance(ops, list):
            raise ProviderError("Provider 响应中未找到 ops 数组")
        return [op for op in ops if isinstance(op, dict)]

    # ------------------------------------------------------------------ chat（卡B 内核）
    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        extra_body: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """OpenAI function-calling 聊天补全，返回规范化 assistant 消息。

        返回 ``{"content": str|None, "tool_calls": [{"id","name","arguments":dict}]}``。
        仅支持 openai 协议（http 协议是 ops 专用）；未配置 / 网络 / 解析失败抛
        ``ProviderError``（消息绝不回显 api_key）。``run()`` ops 路径不受影响。

        ``extra_body``：追加厂商扩展字段（如 DashScope 的 ``enable_thinking``），
        不覆盖 ``model`` / ``messages`` 等核心字段。``timeout``：本次调用的超时秒数。
        """
        if not self.configured:
            raise ProviderError(
                "未配置 Agent Provider：请在设置中填写 endpoint 等字段后再使用内置智能体"
            )
        if self.config["protocol"] != "openai":
            raise ProviderError("内置智能体聊天需要 openai 协议的 Provider（当前为 http）")
        url = self._chat_url()
        body = self._chat_body(messages, tools, extra_body)
        self.last_usage = None
        raw_text = self._post(url, body, use_bearer=True, timeout=timeout)
        self.last_usage = self._extract_usage(raw_text)
        return self._parse_chat(raw_text)

    @staticmethod
    def _extract_usage(raw_text: str) -> Optional[Dict[str, int]]:
        """从 Chat Completions 响应里取 usage（prompt/completion/total tokens）；没有则 None。"""
        try:
            data = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError):
            return None
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return None
        result: Dict[str, int] = {}
        for src, dst in (("prompt_tokens", "prompt_tokens"),
                         ("completion_tokens", "completion_tokens"),
                         ("total_tokens", "total_tokens")):
            try:
                value = int(usage.get(src))
            except (TypeError, ValueError):
                continue
            if value >= 0:
                result[dst] = value
        if "prompt_tokens" not in result and "completion_tokens" not in result:
            return None
        return result

    def _chat_url(self) -> str:
        endpoint = str(self.config["endpoint"]).rstrip("/")
        return (
            endpoint
            if endpoint.endswith("/chat/completions")
            else endpoint + "/chat/completions"
        )

    def _chat_body(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        extra_body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """构造 Chat Completions 请求体（chat 与 stream_chat 共用，字段顺序与旧实现一致）。"""
        body: Dict[str, Any] = {
            "model": self.config["model"],
            "messages": messages,
            "tool_choice": "auto",
        }
        if tools:
            body["tools"] = tools
        if extra_body:
            for key, value in dict(extra_body).items():
                body.setdefault(key, value)  # 扩展字段不覆盖核心字段
        return body

    def stream_chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        extra_body: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Iterator[Dict[str, Any]]:
        """流式聊天补全（OpenAI 兼容 SSE）。逐个 yield 事件：

        - ``{"type": "delta", "content": "增量文本"}``：边到边发；
        - ``{"type": "final", "message": {"content", "tool_calls"}}``：终态规范化消息，
          与 :meth:`chat` 返回结构完全一致（含流式拼装的 tool_calls）。

        自动降级：endpoint 拒绝 ``stream``（HTTP 400/422）时，一次性重试非流式
        ``chat()``，把整段文本作为单个 delta 发出，用户侧不感知错误；非
        ``text/event-stream`` 的 200 响应也按普通 JSON 响应解析。``http`` 协议 /
        未配置 / 网络错误与 :meth:`chat` 一样抛 ``ProviderError``（调用方保持阻塞降级）。
        """
        if not self.configured:
            raise ProviderError(
                "未配置 Agent Provider：请在设置中填写 endpoint 等字段后再使用内置智能体"
            )
        if self.config["protocol"] != "openai":
            raise ProviderError("内置智能体聊天需要 openai 协议的 Provider（当前为 http）")
        url = self._chat_url()
        body = self._chat_body(messages, tools, extra_body)
        body["stream"] = True
        limit = float(self.config["timeout"] if timeout is None else timeout)
        req = self._request(url, body, use_bearer=True)
        try:
            resp = urllib.request.urlopen(req, timeout=limit)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 422):
                # 网关 / 模型不认识 stream 参数：静默回退到今天的非流式路径，
                # 不把「不支持流式」当成错误抛给用户。
                yield from self._stream_as_blocking(messages, tools, extra_body, timeout)
                return
            raise self._http_provider_error(exc) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise self._network_provider_error(exc, limit) from None

        try:
            ctype = str(getattr(resp, "headers", {}).get("Content-Type") or "").lower()
            if "application/json" in ctype and "event-stream" not in ctype:
                # 有的兼容网关无视 stream=true，直接回整包 JSON：按普通响应收尾。
                raw = resp.read().decode("utf-8", errors="replace")
                yield {"type": "final", "message": self._parse_chat(raw)}
                return
            yield from self._stream_sse(resp)
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001 —— 关闭失败不影响已产出内容
                pass

    def _stream_as_blocking(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        extra_body: Optional[Dict[str, Any]],
        timeout: Optional[float],
    ) -> Iterator[Dict[str, Any]]:
        """非流式回退：复用 ``chat()``，整段文本作为单个 delta，终态结构不变。"""
        result = self.chat(messages, tools=tools, extra_body=extra_body, timeout=timeout)
        content = result.get("content")
        if isinstance(content, str) and content:
            yield {"type": "delta", "content": content}
        yield {"type": "final", "message": result}

    def _stream_sse(self, resp: Any) -> Iterator[Dict[str, Any]]:
        """解析 OpenAI 兼容 SSE 帧，拼装 content / tool_calls 后产出终态消息。"""
        content_parts: List[str] = []
        calls: Dict[int, Dict[str, Any]] = {}
        frames = 0
        done = False

        try:
            for data in _iter_sse_data(resp):
                frames += 1
                if data.strip() == "[DONE]":
                    done = True
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue  # 坏帧（心跳 / 厂商附加事件）跳过，不中断整轮回答
                if not isinstance(obj, dict):
                    continue
                choices = obj.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue  # usage-only / 空 choices 帧
                choice = choices[0] if isinstance(choices[0], dict) else {}
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    # 个别网关把非流式 message 塞进 SSE：兼容处理
                    delta = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                piece = delta.get("content")
                text = _content_text(piece)
                if text:
                    content_parts.append(text)
                    yield {"type": "delta", "content": text}
                _accumulate_tool_calls(calls, delta.get("tool_calls"))
        except (urllib.error.URLError, TimeoutError, OSError):
            # 已产出的 delta 不收回；调用方保留片段并按降级收尾
            raise ProviderError(
                "Provider 流式响应中断，请检查网络或调大 provider.json 的 timeout"
            ) from None

        if frames == 0 and not done:
            raise ProviderError("Provider 未返回流式数据，请检查 endpoint 是否为 OpenAI 兼容接口")

        message: Dict[str, Any] = {"role": "assistant"}
        content = "".join(content_parts)
        message["content"] = content if content else None
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        # 复用 _parse_chat 的规范化（arguments 字符串 → dict、缺字段校验）
        normalized = self._parse_chat(
            json.dumps({"choices": [{"message": message}]}, ensure_ascii=False)
        )
        yield {"type": "final", "message": normalized}

    @staticmethod
    def _parse_chat(raw_text: str) -> Dict[str, Any]:
        """解析 Chat Completions 响应 → 规范化 assistant 消息（tool_calls.arguments 转 dict）。"""
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            raise ProviderError("Provider 返回的不是合法 JSON") from None
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError(
                "Provider（openai 协议）响应缺少 choices[0].message"
            ) from None
        if not isinstance(msg, dict):
            raise ProviderError("Provider 响应的 message 不是对象")

        content = msg.get("content")
        if content is not None and not isinstance(content, str):
            content = str(content)

        tool_calls: List[Dict[str, Any]] = []
        for tc in msg.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            name = fn.get("name")
            if not name:
                continue
            raw_args = fn.get("arguments")
            if isinstance(raw_args, dict):
                args = raw_args
            elif isinstance(raw_args, str) and raw_args.strip():
                try:
                    args = json.loads(raw_args)
                except json.JSONDecodeError:
                    raise ProviderError(f"工具 {name} 的 arguments 不是合法 JSON") from None
            else:
                args = {}
            if not isinstance(args, dict):
                args = {}
            tool_calls.append({"id": tc.get("id") or "", "name": name, "arguments": args})
        return {"content": content, "tool_calls": tool_calls}


# 原始阻塞实现的句柄：内核据此判断 chat 是否被测试替身替换（替换时退回阻塞调用）。
_BLOCKING_CHAT = AgentProvider.chat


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
