"""Phase 4：核心内核 / 可插拔扩展的边界注册表（后端唯一真源）。

设计取向：
- **核心层**（tier=core）始终启用，保持零回归：编辑器与预览、双链/反链/标签、
  FTS5/语义混合检索、文件树与安全写路径、MCP/Agent 基础契约、桌面壳打包。
- **扩展层**（tier=extension）只在「命令面板 / 设置页」层收敛入口：
  前端从 ``GET /api/extensions`` 拉清单，按 ``commands`` / ``command_prefixes``
  过滤命令，用户可一键开启「精简模式」或单独关掉某一组。
- 状态按 vault 持久化在 ``<vault>/.kwey/extensions.json``，与索引同属可重建的
  衍生数据；默认 ``core_only=false``，即不改变任何既有行为。

清单只在这里定义一份，前端不复制，避免新增扩展时两边漂移。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

FILENAME = "extensions.json"

CATALOG: List[Dict[str, Any]] = [
    {
        "id": "core",
        "name": "核心内核",
        "tier": "core",
        "description": "Markdown 编辑与预览、双链/反链/标签、混合检索、文件树与安全写路径、MCP/Agent 基础契约、桌面壳。始终启用。",
        "commands": [],
        "command_prefixes": [],
    },
    {
        "id": "health",
        "name": "知识体检 / 周期笔记 / 间隔重复",
        "tier": "extension",
        "description": "孤儿与断链扫描、周/月笔记、到期复习。",
        "commands": ["diagnose.open", "periodic.week", "periodic.month", "review.open", "review.schedule"],
        "command_prefixes": [],
    },
    {
        "id": "ai",
        "name": "AI 工作台（编译 / RAG / 记忆 / 蒸馏）",
        "tier": "extension",
        "description": "F1 知识编译、RAG 问答、个人信息库、会话蒸馏。",
        "commands": ["compile.open", "rag.open", "memory.open", "distill.open"],
        "command_prefixes": [],
    },
    {
        "id": "capture",
        "name": "捕获与剪藏",
        "tier": "extension",
        "description": "快速捕获、网页剪藏、AI 收件箱。",
        "commands": ["capture", "clip.open", "inbox.open"],
        "command_prefixes": [],
    },
    {
        "id": "views",
        "name": "画布 / 视图 / 幻灯片",
        "tier": "extension",
        "description": "Canvas 白板、Bases 结构化视图、幻灯片放映。",
        "commands": ["canvas.open", "views.open", "slides.present"],
        "command_prefixes": [],
    },
    {
        "id": "duty",
        "name": "值班 Agent",
        "tier": "extension",
        "description": "职责 / 提案 / 审批 / 运行记录。",
        "commands": ["duty.open"],
        "command_prefixes": [],
    },
    {
        "id": "autopush",
        "name": "每日自动推送",
        "tier": "extension",
        "description": "启动补推与 Gitee/GitHub 同步。",
        "commands": ["autopush.run", "autopush.settings"],
        "command_prefixes": [],
    },
    {
        "id": "plugins",
        "name": "插件市场命令",
        "tier": "extension",
        "description": "受信插件动态注册的命令（id 以 plugin: 开头）。",
        "commands": [],
        "command_prefixes": ["plugin:"],
    },
    {
        "id": "ai-theme",
        "name": "AI CSS 主题",
        "tier": "extension",
        "description": "自然语言生成自定义 CSS 主题。",
        "commands": [],
        "command_prefixes": ["theme."],
    },
]

EXTENSION_IDS = frozenset(
    item["id"] for item in CATALOG if item["tier"] == "extension"
)

#: 预设：新库 / 向导 / 设置页共用同一份分组定义（唯一真源，前端不复制 disabled 列表）。
#: 老库（已存在 .kwey 目录）不自动写入；没有 extensions.json 时仍按「全部启用」兼容。
PRESET_META = [
    {"id": "focused", "label": "精简默认", "description": "核心编辑、双链、检索与视图/画布；收起其余扩展入口"},
    {"id": "writer", "label": "写作与笔记", "description": "在精简默认上再开启知识体检 / 周期笔记 / 复习"},
    {"id": "researcher", "label": "研究与阅读", "description": "开启知识编译 / RAG / 记忆与知识体检"},
    {"id": "agent", "label": "Agent 自动化", "description": "开启值班、自动推送、插件与 AI 主题"},
    {"id": "full", "label": "全部开启", "description": "不改默认，保留所有扩展组入口"},
]
DEFAULT_PRESET = "focused"

#: 每个预设保留的扩展组（核心层始终启用，不写在这里）。
PRESET_ENABLED = {
    "focused": ("views",),
    "writer": ("views", "health"),
    "researcher": ("views", "health", "ai"),
    "agent": ("views", "ai", "duty", "autopush", "plugins", "ai-theme"),
    "full": tuple(item["id"] for item in CATALOG if item["tier"] == "extension"),
}


def preset_state(name: str) -> Dict[str, Any]:
    """按预设名构造开关状态（未知预设抛 ValueError）。"""
    if name not in PRESET_ENABLED:
        raise ValueError(f"未知预设: {name}")
    enabled = set(PRESET_ENABLED[name])
    return {
        "core_only": False,
        "disabled": [
            item["id"] for item in CATALOG
            if item["tier"] == "extension" and item["id"] not in enabled
        ],
    }


class ExtensionStore:
    """读写 vault 级扩展开关；文件缺失 / 损坏一律回退默认（全部启用）。"""

    def __init__(self, vault_root: Path) -> None:
        self._root = Path(vault_root)
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._root / ".kwey" / FILENAME

    @staticmethod
    def _clean_disabled(values: Iterable[Any]) -> List[str]:
        return [v for v in values if isinstance(v, str) and v in EXTENSION_IDS]

    def state(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"core_only": False, "disabled": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("core_only"), bool):
                    data["core_only"] = raw["core_only"]
                if isinstance(raw.get("disabled"), list):
                    data["disabled"] = self._clean_disabled(raw["disabled"])
        except (OSError, json.JSONDecodeError, ValueError):
            pass
        return data

    def _write(self, data: Dict[str, Any]) -> Dict[str, Any]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        return data

    def save(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            data = self.state()
            if isinstance(patch.get("core_only"), bool):
                data["core_only"] = patch["core_only"]
            if isinstance(patch.get("disabled"), list):
                data["disabled"] = self._clean_disabled(patch["disabled"])
            if isinstance(patch.get("preset"), str):
                data = preset_state(patch["preset"])
            return self._write(data)

    def apply_preset(self, name: str) -> Dict[str, Any]:
        """把开关切到指定预设并落盘（未知预设抛 ValueError）。"""
        state = preset_state(str(name or ""))
        with self._lock:
            return self._write(state)

    def catalog(self) -> Dict[str, Any]:
        return {
            "catalog": CATALOG,
            "presets": PRESET_META,
            "default_preset": DEFAULT_PRESET,
            **self.state(),
        }

    def is_enabled(self, ext_id: str, core_only: Optional[bool] = None) -> bool:
        """核心层永远启用；扩展层受精简模式与单独开关约束。"""
        item = next((c for c in CATALOG if c["id"] == ext_id), None)
        if item is None or item["tier"] == "core":
            return True
        state = self.state()
        flag = state["core_only"] if core_only is None else core_only
        return not flag and ext_id not in state["disabled"]

    def command_extension(self, command_id: str) -> Optional[str]:
        """给后端路由用：反查某命令属于哪个扩展（核心命令返回 None）。"""
        for item in CATALOG:
            if item["tier"] != "extension":
                continue
            if command_id in item.get("commands", []):
                return item["id"]
            if any(command_id.startswith(p) for p in item.get("command_prefixes", [])):
                return item["id"]
        return None
