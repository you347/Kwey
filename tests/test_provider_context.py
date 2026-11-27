"""整理上下文：AgentProvider 必须用索引相关性召回，而不是字母序前 50 篇。

覆盖：
1. 200 篇笔记 + 一篇字母序靠后的强相关笔记（zz-定价策略.md）——run() 组装的
   Provider user 消息里必须出现它（证明走的是 index.context.build_context）；
2. 索引不可用（未打开 / 库外目录）时才回退字母序前 50 篇；
3. 显式 paths 仍只读指定笔记（调用方限定范围的语义不变）。

全部 mock _post，绝不调用真实模型。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agent.provider import AgentProvider, _keyword_candidates
from app.api import deps


def test_keyword_candidates_do_not_mangle_ascii_words():
    """ASCII 停用词按词边界剥离，不能把 data 拆成 d / t。"""
    cands = _keyword_candidates("please organize data files")
    assert "data" in cands
    assert all("d" != c for c in cands)


def _ops_response():
    content = json.dumps({"ops": []}, ensure_ascii=False)
    return json.dumps({"choices": [{"message": {"content": content}}]}, ensure_ascii=False)


@pytest.fixture
def many_notes(vault):
    """在 conftest 的 3 篇外再加 200 篇无关笔记 + 1 篇强相关笔记。"""
    root = vault.paths.root
    for i in range(200):
        rel = f"notes/bulk-{i:03d}.md"
        (root / rel).write_text(
            f"# 日常记录 {i:03d}\n\n第 {i} 篇流水账，讨论天气与通勤，与定价无关。\n",
            encoding="utf-8",
        )
        vault.indexer.reindex_note(rel)
    rel = "notes/zz-定价策略.md"
    (root / rel).write_text(
        "# 定价策略\n\n"
        "本笔记讨论定价策略：订阅折扣、阶梯定价、企业报价审批流程。\n\n"
        "关键结论：企业版按席位阶梯定价，年付享 15% 折扣。\n",
        encoding="utf-8",
    )
    vault.indexer.reindex_note(rel)
    return vault


def test_organize_uses_semantic_context_not_alphabetical(many_notes, monkeypatch):
    """指令相关的 zz-定价策略.md（字母序最后）必须进入 Provider 上下文。"""
    captured = {}

    def fake_post(self, url, payload, use_bearer, timeout=None):
        captured["payload"] = payload
        return _ops_response()

    monkeypatch.setattr(AgentProvider, "_post", fake_post)
    provider = AgentProvider(many_notes.paths.root)
    # 没有 provider.json 时 run() 会先因未配置报错，这里直接测上下文组装 + 组装后 payload
    text, sources = provider.build_agent_context("整理 定价策略 相关笔记", vault=many_notes)

    assert "notes/zz-定价策略.md" in text
    assert "阶梯定价" in text
    assert any(s["path"] == "notes/zz-定价策略.md" for s in sources)
    # 主索引仍保留全库可发现性，不是只读前 50 篇
    assert "主索引" in text

    # 再验证 run() 真正把这段 text 拼进 OpenAI user 消息（无需 provider.json）
    payload, _url = provider._openai_payload("整理 定价策略 相关笔记", text)
    assert "notes/zz-定价策略.md" in payload["messages"][-1]["content"]


def test_run_sends_assembled_context_to_provider(many_notes, monkeypatch, vault_dir):
    """run() 端到端：写 provider.json 后，捕获 _post 的 payload 断言内容。"""
    cfg = {
        "endpoint": "http://stub.local/v1",
        "api_key": "SECRET-KEY",
        "model": "test-model",
        "protocol": "openai",
    }
    path = vault_dir / ".kwey" / "provider.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg), encoding="utf-8")

    captured = {}

    def fake_post(self, url, payload, use_bearer, timeout=None):
        captured["payload"] = payload
        return _ops_response()

    monkeypatch.setattr(AgentProvider, "_post", fake_post)
    ops = AgentProvider(vault_dir).run("整理 定价策略 相关笔记", vault=many_notes)

    assert ops == []
    user_content = captured["payload"]["messages"][-1]["content"]
    assert "notes/zz-定价策略.md" in user_content
    assert "SECRET-KEY" not in json.dumps(captured["payload"], ensure_ascii=False)


def test_no_space_chinese_instruction_still_finds_topic(many_notes):
    """无空格中文长句（FTS AND 零命中）时，关键词二次召回仍应命中主题笔记。"""
    provider = AgentProvider(many_notes.paths.root)
    text, sources = provider.build_agent_context("把定价策略相关笔记整理一下", vault=many_notes)
    assert "notes/zz-定价策略.md" in text
    assert any(s["path"] == "notes/zz-定价策略.md" for s in sources)


def test_fallback_alphabetical_only_without_index(tmp_path: Path):
    """没有任何索引服务时才回退：字母序前 50 篇（60 篇里第 51 篇起不进入）。"""
    root = tmp_path / "无索引库"
    root.mkdir()
    for i in range(60):
        (root / f"n-{i:02d}.md").write_text(f"# 笔记 {i}\n\n内容 {i}\n", encoding="utf-8")

    provider = AgentProvider(root)
    text, sources = provider.build_agent_context("随便一个指令")

    assert sources == []
    assert "n-00.md" in text
    assert "n-49.md" in text
    assert "n-50.md" not in text  # 前 50 篇上限：兜底仍保持旧语义


def test_explicit_paths_still_win(many_notes):
    """调用方显式给 paths 时只读这些笔记（不做召回，也不拼主索引）。"""
    provider = AgentProvider(many_notes.paths.root)
    text, sources = provider.build_agent_context(
        "定价策略", paths=["notes/zz-定价策略.md"], vault=many_notes
    )
    assert "notes/zz-定价策略.md" in text
    assert "主索引" not in text
    assert sources == []


def test_live_vault_root_mismatch_is_not_reused(tmp_path: Path):
    """单例 vault 与 self.root 不一致（另一个库）时不得复用它的索引。"""
    other = tmp_path / "另一个库"
    other.mkdir()
    (other / "a.md").write_text("# 另一个库的笔记\n\n不应出现\n", encoding="utf-8")

    provider = AgentProvider(other)
    assert provider._live_vault() is None or deps.get_vault() is None
    text, _sources = provider.build_agent_context("x")
    # 当前 deps 单例是 conftest 的库；root 不同 → 回退到 other 的字母序扫描
    assert "a.md" in text
