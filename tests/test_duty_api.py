"""A0 值班集成测试：API 形状、grant 审批边界、apply 预检/逐项状态、事件与恢复。

全部使用临时 vault 与内存 TestClient，不联网、不碰真实库。
"""

from __future__ import annotations

import hashlib
import time

import pytest

from app.api import deps
from app.duty.approval import ApprovalGrants
from app.duty.links import IndexDutyLinks
from app.duty.policy import (
    compute_proposal_hash,
    last_due_slot,
    normalize_definition,
    slot_key,
)
from app.duty.reader import VaultDutyReader
from app.duty.runtime import DutyRuntime
from app.duty.store import DutyStore
from app.events import EventType, VaultEvent


def _headers(client) -> dict:
    data = client.post("/api/agent/bootstrap", json={}).json()["data"]
    return {"X-Kwey-Token": data["token"]}


def _entry(reader, path: str, role: str) -> dict:
    raw = reader.read_raw(path)
    return {
        "path": path,
        "exists": raw is not None,
        "raw_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else None,
        "mtime": time.time(),
        "role": role,
    }


def _make_proposal(*, ops, manifest, sources=None, reason="测试提案"):
    store = deps.require_duty_store()
    runtime = deps.require_duty_runtime()
    run = store.create_run(
        duty_id="inbox_duty",
        vault_generation=runtime.generation,
        config_version=1,
        slot="test-slot",
    )["run"]
    proposal_hash = compute_proposal_hash(
        ops=ops, manifest=manifest, sources=sources or [], reason=reason
    )
    return store.create_proposal(
        proposal_id=f"prop_{int(time.time() * 1000)}_{len(store.list_proposals(limit=500))}",
        run_id=run["run_id"],
        ops=ops,
        diffs=[
            {
                "op": "tag",
                "action": "modify",
                "path": ops[0]["path"] if ops else "",
                "before": None,
                "after": None,
            }
        ],
        manifest=manifest,
        sources=sources or [],
        reason=reason,
        proposal_hash=proposal_hash,
    )


# ---------------------------------------------------------------------- API 形状
def test_overview_seeds_three_disabled_duties(client):
    headers = _headers(client)
    response = client.get("/api/duty", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert len(data["definitions"]) == 3
    assert {item["recipe"] for item in data["definitions"]} == {
        "inbox_duty",
        "daily_brief",
        "weekly_health",
    }
    assert all(item["enabled"] is False for item in data["definitions"])
    # 空范围语义：仅收件箱值班必填，每日简报/每周巡检按全库运行。
    required = {item["recipe"]: item["scope_required"] for item in data["definitions"]}
    assert required == {
        "inbox_duty": True,
        "daily_brief": False,
        "weekly_health": False,
    }
    assert data["runtime_state"]["mode"] == "server"
    # 两步人工确认在浏览器/--server 下同样可用（grant 仍一次性且绑定版本/哈希）。
    assert data["runtime_state"]["apply_enabled"] is True
    assert data["pending_count"] == 0
    assert client.get("/api/duty").status_code == 401


def test_overview_exposes_budget_and_model_for_confirmation_dialog(client, vault):
    """值班面板在「启用值班」「手动试跑」前要向用户确认预算与将使用的模型。"""
    from app.duty.recipes import DEFAULT_LIMITS
    from app.duty.recipes import LIMIT_CEILINGS

    headers = _headers(client)
    data = client.get("/api/duty", headers=headers).json()["data"]

    # 预算：每个值班对象自带 limits，键与上限固定
    for definition in data["definitions"]:
        assert definition["limits"] == DEFAULT_LIMITS
        assert set(definition["limits"]) == set(LIMIT_CEILINGS) == {
            "max_ops", "max_files", "max_note_chars", "max_model_calls",
            "max_model_input_chars", "max_cost_cents",
        }
        # 新增的运行时段与「曾启用」字段也在概览里返回
        for definition in data["definitions"]:
            window = definition["schedule"].get("window")
            assert isinstance(window, dict) and window.get("start") and window.get("end")
            assert definition["ever_enabled"] is False
    assert all(value >= 1 for value in DEFAULT_LIMITS.values())

    # 模型：runtime_state.model 与 ai_ready；未配置 Provider 时为空串 / False
    state = data["runtime_state"]
    assert state["ai_ready"] is False and state["model"] == ""

    configured = client.put(
        "/api/agent/provider-config", headers=headers, json={"endpoint": "http://127.0.0.1:9/v1", "model": "m-test"}
    )
    assert configured.status_code == 200, configured.text
    state = client.get("/api/duty", headers=headers).json()["data"]["runtime_state"]
    assert state["ai_ready"] is True and state["model"] == "m-test"
    provider = client.get("/api/agent/provider-config", headers=headers).json()["data"]
    assert provider["model"] == "m-test" and provider["configured"] is True


def test_put_definition_bumps_config_version_and_rejects_stale_version(client):
    headers = _headers(client)
    client.get("/api/duty", headers=headers)
    current = deps.require_duty_supervisor().store.get_definition("inbox_duty")
    response = client.put(
        "/api/duty/inbox_duty",
        headers=headers,
        json={
            "enabled": True,
            "scope": "inbox",
            "schedule": current["schedule"],
            "limits": current["limits"],
            "config_version": current["config_version"],
        },
    )
    assert response.status_code == 200, response.text
    updated = response.json()["data"]
    assert updated["enabled"] is True
    assert updated["config_version"] == current["config_version"] + 1

    stale = client.put(
        "/api/duty/inbox_duty",
        headers=headers,
        json={"enabled": False, "config_version": current["config_version"]},
    )
    assert stale.status_code == 409


def test_runs_and_proposals_lists_use_envelopes(client):
    headers = _headers(client)
    runs = client.get("/api/duty/runs?limit=10", headers=headers)
    assert runs.status_code == 200
    assert isinstance(runs.json()["data"]["runs"], list)
    proposals = client.get("/api/duty/proposals?status=pending", headers=headers)
    assert proposals.status_code == 200
    assert isinstance(proposals.json()["data"]["proposals"], list)
    assert proposals.json()["data"]["next_cursor"] is None


# ---------------------------------------------------------------------- 审批边界
def test_approve_without_confirm_requires_confirmation_but_reject_is_allowed(client, vault):
    headers = _headers(client)
    deps.get_duty_supervisor().ensure_seeded()
    vault.create_note("inbox/想法.md", content="随手记")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/想法.md", "tag": "待办"}],
        manifest=[_entry(reader, "inbox/想法.md", "write_target")],
    )
    denied = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
        },
    )
    # 无显式确认 → 409 + 确认预览；不得写入任何文件。
    assert denied.status_code == 409, denied.text
    payload = denied.json()
    assert payload["code"] == 409
    assert payload["data"]["confirm_required"] is True
    assert payload["data"]["version"] == proposal["version"]
    assert payload["data"]["proposal_hash"] == proposal["proposal_hash"]
    assert payload["data"]["actions"]
    assert "待办" not in (
        vault.read_note("inbox/想法.md")["frontmatter"].get("tags") or []
    )

    rejected = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "reject",
            "reason": "不需要",
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["status"] == "rejected"
    assert not (vault.paths.root / "inbox" / "想法.md").read_text(
        encoding="utf-8"
    ).startswith("---\ntags:")


def test_grant_is_single_use_and_version_bound(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/想法.md", content="需要补标签")
    reader = deps.require_duty_reader()
    ops = [{"type": "tag", "path": "inbox/想法.md", "tag": "待办"}]
    proposal = _make_proposal(
        ops=ops, manifest=[_entry(reader, "inbox/想法.md", "write_target")]
    )
    supervisor = deps.require_duty_supervisor()
    grant = supervisor.issue_grant(proposal["proposal_id"])
    assert grant

    applied = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "approval_grant": grant,
        },
    )
    assert applied.status_code == 200, applied.text
    data = applied.json()["data"]
    assert data["status"] == "applied"
    assert data["applied"] == 1
    assert "待办" in (vault.read_note("inbox/想法.md")["frontmatter"].get("tags") or [])

    # 重复批准：返回既有状态，不再次执行。
    again = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "approval_grant": grant,
        },
    )
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "applied"


def test_approve_with_confirm_writes_and_records_decision(client, vault):
    headers = _headers(client)
    deps.get_duty_supervisor().ensure_seeded()
    vault.create_note("inbox/确认.md", content="确认后落盘")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/确认.md", "tag": "已确认"}],
        manifest=[_entry(reader, "inbox/确认.md", "write_target")],
    )
    response = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "confirm": True,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "applied"
    assert data["applied"] == 1
    assert "已确认" in (
        vault.read_note("inbox/确认.md")["frontmatter"].get("tags") or []
    )
    # 决策与逐项落盘都留痕（journal 记录）。
    store = deps.require_duty_store()
    decision = store.get_decision(proposal["proposal_id"])
    assert decision and decision["decision"] == "approve"
    items = store.list_apply_items(proposal["proposal_id"])
    assert [item["status"] for item in items] == ["applied"]


def test_approve_with_confirm_and_stale_version_is_409_without_write(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/旧版本.md", content="旧版本不能落盘")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/旧版本.md", "tag": "不该出现"}],
        manifest=[_entry(reader, "inbox/旧版本.md", "write_target")],
    )
    response = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"] + 7,
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "confirm": True,
        },
    )
    assert response.status_code == 409
    wrong_hash = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": "deadbeef",
            "decision": "approve",
            "confirm": True,
        },
    )
    assert wrong_hash.status_code == 409
    assert "不该出现" not in (
        vault.read_note("inbox/旧版本.md")["frontmatter"].get("tags") or []
    )
    assert deps.require_duty_store().get_proposal(proposal["proposal_id"])["status"] == "pending"


def test_confirm_grant_is_single_use(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/一次性.md", content="grant 不可复用")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/一次性.md", "tag": "一次"}],
        manifest=[_entry(reader, "inbox/一次性.md", "write_target")],
    )
    body = {
        "version": proposal["version"],
        "proposal_hash": proposal["proposal_hash"],
        "decision": "approve",
        "confirm": True,
    }
    first = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json=body,
    )
    assert first.status_code == 200, first.text

    # 再次用同一确认请求：提案已是终态，不能再签发新 grant，也不会重复写。
    again = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json=body,
    )
    assert again.status_code == 409
    items = deps.require_duty_store().list_apply_items(proposal["proposal_id"])
    assert len(items) == 1


def test_consumed_grant_cannot_be_reused(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/甲.md", content="甲")
    vault.create_note("inbox/乙.md", content="乙")
    reader = deps.require_duty_reader()
    first = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/甲.md", "tag": "甲标签"}],
        manifest=[_entry(reader, "inbox/甲.md", "write_target")],
    )
    second = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/乙.md", "tag": "乙标签"}],
        manifest=[_entry(reader, "inbox/乙.md", "write_target")],
    )
    grant = deps.require_duty_supervisor().issue_grant(first["proposal_id"])
    assert grant
    applied = client.post(
        f"/api/duty/proposals/{first['proposal_id']}/decision",
        headers=headers,
        json={
            "version": first["version"],
            "proposal_hash": first["proposal_hash"],
            "decision": "approve",
            "approval_grant": grant,
        },
    )
    assert applied.status_code == 200, applied.text

    # 同一 grant 已被消费：换到另一提案上必然被拒，且不会写入。
    reused = client.post(
        f"/api/duty/proposals/{second['proposal_id']}/decision",
        headers=headers,
        json={
            "version": second["version"],
            "proposal_hash": second["proposal_hash"],
            "decision": "approve",
            "approval_grant": grant,
        },
    )
    assert reused.status_code == 403, reused.text
    assert "乙标签" not in (
        vault.read_note("inbox/乙.md")["frontmatter"].get("tags") or []
    )
    assert deps.require_duty_store().get_proposal(second["proposal_id"])["status"] == "pending"


def test_apply_marks_stale_when_file_changed_after_preview(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/想法.md", content="原始内容")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/想法.md", "tag": "待办"}],
        manifest=[_entry(reader, "inbox/想法.md", "write_target")],
    )
    vault.write_note("inbox/想法.md", content="用户刚改过")

    grant = deps.require_duty_supervisor().issue_grant(proposal["proposal_id"])
    response = client.post(
        f"/api/duty/proposals/{proposal['proposal_id']}/decision",
        headers=headers,
        json={
            "version": proposal["version"],
            "proposal_hash": proposal["proposal_hash"],
            "decision": "approve",
            "approval_grant": grant,
        },
    )
    assert response.status_code == 409
    assert deps.require_duty_store().get_proposal(proposal["proposal_id"])["status"] == "stale"


# ---------------------------------------------------------------------- 链接影响（复用索引）
def test_runtime_manifest_includes_link_impact(services, vault, fake_provider, fake_clock, tmp_path):
    vault.create_note("inbox/想法.md", content="随手记一条")
    vault.create_note("notes/工作/引用.md", content="见 [[想法]]")
    provider = fake_provider(
        {"items": [{"path": "inbox/想法.md", "tags": [], "folder": "notes/工作"}]}
    )
    store = DutyStore(tmp_path / "duty-links.db", clock=fake_clock(time.time()))
    try:
        reader = VaultDutyReader(deps.require_vault(), deps.require_db())
        runtime = DutyRuntime(
            store=store,
            reader=reader,
            clock=fake_clock(time.time()),
            provider=provider,
            links=IndexDutyLinks(deps.require_vault().rewriter, deps.require_linkgraph()),
        )
        store.save_definition(normalize_definition("inbox_duty", enabled=True, scope="inbox"))
        result = runtime.run_once("inbox_duty")
        proposal = result["proposal"]
        assert proposal is not None
        roles = {(entry["path"], entry["role"]) for entry in proposal["manifest"]}
        assert ("notes/工作/引用.md", "link_impact") in roles
        move_diff = next(diff for diff in proposal["diffs"] if diff["op"] == "move")
        assert move_diff["links_affected"] >= 1
    finally:
        store.close()


# ---------------------------------------------------------------------- 生命周期
def test_restart_marks_applying_interrupted(client, vault):
    headers = _headers(client)
    vault.create_note("inbox/想法.md", content="中断恢复")
    reader = deps.require_duty_reader()
    proposal = _make_proposal(
        ops=[{"type": "tag", "path": "inbox/想法.md", "tag": "待办"}],
        manifest=[_entry(reader, "inbox/想法.md", "write_target")],
    )
    store = deps.require_duty_store()
    store.record_decision(
        proposal["proposal_id"], version=1, decision="approve", actor="tester"
    )
    store.record_apply_item(proposal["proposal_id"], 0, status="intent")

    supervisor = deps.require_duty_supervisor()
    supervisor.prepare()

    assert store.get_proposal(proposal["proposal_id"])["status"] == "interrupted"
    item = store.get_apply_item(proposal["proposal_id"], 0)
    assert item["status"] == "uncertain"
    supervisor.stop()


def test_event_callback_only_enqueues_inbox_and_debounces(client, vault):
    headers = _headers(client)  # noqa: F841 —— 触发 bootstrap，保证 vault 已打开
    supervisor = deps.require_duty_supervisor()
    supervisor.ensure_seeded()
    definition = supervisor.store.get_definition("inbox_duty")
    supervisor.update_definition(
        "inbox_duty",
        {
            "enabled": True,
            "scope": "inbox",
            "schedule": definition["schedule"],
            "limits": definition["limits"],
            "config_version": definition["config_version"],
        },
    )
    supervisor.prepare()
    store = deps.require_duty_store()
    runtime = deps.require_duty_runtime()
    now = time.time()
    # 预先占位最近一个已到期定时槽，隔离 scheduler 补跑，只观察事件入队。
    due_ts = last_due_slot(definition["schedule"], now) or now
    store.create_run(
        duty_id="inbox_duty",
        vault_generation=runtime.generation,
        config_version=2,
        slot=slot_key("inbox_duty", due_ts),
        status="skipped",
    )

    bus = deps.require_eventbus()
    bus.publish(VaultEvent(EventType.CREATED, path="inbox/新想法.md"))
    bus.publish(VaultEvent(EventType.CREATED, path="daily/2026-11-25-知识简报.md"))
    supervisor.tick(now + 31)

    queued = store.list_runs(status="queued", limit=50)
    assert len(queued) == 1
    assert queued[0]["duty_id"] == "inbox_duty"

    # 输出目录事件不产生新任务。
    bus.publish(VaultEvent(EventType.CREATED, path="daily/2026-11-26-知识简报.md"))
    supervisor.tick(now + 62)
    assert len(store.list_runs(status="queued", limit=50)) == 1
    supervisor.stop()


# ---------------------------------------------------------------------- 批次 A：待我审（成本 / 失败原因 / 重试）
def test_proposal_detail_includes_budget_and_model_usage(client, vault):
    """批准前同屏成本：详情返回职责预算与关联运行的真实用量。"""
    from app.duty.recipes import DEFAULT_LIMITS

    headers = _headers(client)
    proposal = _make_proposal(
        ops=[{"op": "tag", "path": "欢迎.md", "tags": ["待审"]}],
        manifest=[_entry(deps.require_duty_reader(), "欢迎.md", "source")],
        sources=["欢迎.md"],
    )
    store = deps.require_duty_store()
    run_id = proposal["run_id"]
    store.transition_run(run_id, "running")
    store.transition_run(
        run_id, "awaiting_review",
        model_usage={"calls": 1, "input_chars": 321, "prompt_tokens": 200,
                     "completion_tokens": 80, "cost": 0.0123},
    )
    res = client.get(f"/api/duty/proposals/{proposal['proposal_id']}", headers=headers)
    assert res.status_code == 200, res.text
    detail = res.json()["data"]
    assert detail["limits"] == DEFAULT_LIMITS
    assert detail["limits"]["max_cost_cents"] == 100
    assert detail["model_usage"]["cost"] == pytest.approx(0.0123)
    assert detail["model_usage"]["prompt_tokens"] == 200
    assert detail["run_status"] == "awaiting_review"
    # 详情里的文案同时包含来源与变更（前端同屏展示依赖这些字段）
    assert detail["sources"] and detail["diffs"]


def test_runs_list_exposes_failure_reason_and_retry_enqueues(client, vault):
    """失败运行要能看到原因，并且「重试」入口（POST /api/duty/{id}/run）能重新入队。"""
    headers = _headers(client)
    store = deps.require_duty_store()
    runtime = deps.require_duty_runtime()
    run = store.create_run(
        duty_id="daily_brief", vault_generation=runtime.generation,
        config_version=1, slot="fail-slot",
    )["run"]
    store.transition_run(run["run_id"], "running")
    store.transition_run(
        run["run_id"], "failed", error_code="provider_error",
        summary={"reason": "生成模型调用失败"},
    )
    res = client.get("/api/duty/runs", headers=headers)
    assert res.status_code == 200, res.text
    item = next(r for r in res.json()["data"]["runs"] if r["run_id"] == run["run_id"])
    assert item["status"] == "failed"
    assert item["error_code"] == "provider_error"
    assert item["error"] == "生成模型调用失败"

    retry = client.post("/api/duty/daily_brief/run", json={}, headers=headers)
    assert retry.status_code == 200, retry.text
    assert retry.json()["data"]["queued"] is True
    assert retry.json()["data"]["run_id"] != run["run_id"]
