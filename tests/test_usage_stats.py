"""本地使用指标：事件白名单/隐私字段过滤、活跃与留存、搜索→打开、RAG、值班聚合与 API。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.duty.store import DutyStore
from app.vault.usage_stats import ALLOWED_EVENTS, UsageStats


def _dev_root(tmp_path: Path) -> Path:
    root = tmp_path / "vault"
    (root / ".kwey").mkdir(parents=True)
    return root


def test_record_filters_meta_and_rejects_unknown(tmp_path):
    stats = UsageStats(_dev_root(tmp_path), clock=lambda: datetime(2026, 12, 15, 9, 30))
    ev = stats.record("search", {
        "mode": "hybrid", "hits": 12, "total": 40,
        "q": "机密内容", "path": "私密.md", "name": "x",
    })
    assert ev["name"] == "search" and ev["meta"] == {"mode": "hybrid", "hits": 12, "total": 40}
    assert ev["date"] == "2026-12-15" and ev["ts_epoch"] > 0

    with pytest.raises(ValueError):
        stats.record("hack", {})
    assert set(ALLOWED_EVENTS) == {
        "app_open", "note_open", "search", "search_open", "rag_ask", "rag_citation",
    }

    # 事件日志绝不能出现查询词/路径
    raw = stats.path.read_text(encoding="utf-8")
    assert "机密内容" not in raw and "私密.md" not in raw

    # 非 search 事件一律丢弃 meta（即使客户端多发）
    ev2 = stats.record("note_open", {"mode": "fts", "path": "x.md"})
    assert "meta" not in ev2
    # 非法 search meta 被逐项清洗
    ev3 = stats.record("search", {"mode": "bad", "hits": -1, "total": True})
    assert "meta" not in ev3

    # 损坏行/未知事件行被 load 忽略
    with stats.path.open("a", encoding="utf-8") as fh:
        fh.write("{bad json}\n")
        fh.write(json.dumps({"date": "2026-12-15", "name": "evil", "ts_epoch": 1}) + "\n")
    events = stats.load()
    assert len(events) == 3
    assert all(e["name"] in ALLOWED_EVENTS for e in events)


def _seed(stats: UsageStats, rows):
    for dt, name, meta in rows:
        stats.clock = lambda d=dt: d
        stats.record(name, meta or {})


def test_summary_activity_retention_search_rag(tmp_path):
    root = _dev_root(tmp_path)
    stats = UsageStats(root)
    t = lambda mo, d, h=10, mi=0, s=0: datetime(2026, mo, d, h, mi, s)  # noqa: E731
    rows = [
        # 第 47 周（11/16 周）：有使用
        (t(11, 16, 10), "app_open", None),
        (t(11, 18, 11), "search", {"mode": "fts", "hits": 2, "total": 2}),
        (t(11, 18, 11, 0, 5), "search_open", None),
        (t(11, 20, 9), "rag_ask", None),
        (t(11, 20, 9, 1), "rag_citation", None),
        (t(11, 20, 9, 2), "rag_citation", None),
        # 第 48 周（11/23）：活跃且下一周（11/30）也活跃
        (t(11, 23, 9), "app_open", None),
        (t(11, 24, 9), "search", {"mode": "fts", "hits": 0, "total": 0}),
        # 第 49 周（11/30）：用户打开但下一周（12/7）无活动
        (t(11, 30, 9), "note_open", None),
        # 第 50 周（12/7）不活跃；当前周（12/14 起）活跃
        (t(12, 14, 10), "app_open", None),
        (t(12, 15, 8), "app_open", None),
        (t(12, 15, 8), "search", {"mode": "fts", "hits": 3, "total": 3}),
        (t(12, 15, 8, 0, 20), "note_open", None),          # 搜索后 20 秒打开（计入）
        (t(12, 15, 9), "search", {"mode": "hybrid", "hits": 1, "total": 1}),
        (t(12, 15, 9, 0, 31), "note_open", None),          # 31 秒（不计入）
    ]
    _seed(stats, rows)
    data = stats.summary(weeks=4, now=t(12, 15, 20))

    a = data["activity"]
    assert a["today"] == "2026-12-15" and a["active_today"] is True
    assert a["dau"] == 1 and a["wau"] == 1
    assert a["active_days_7"] == 2            # 12/14、12/15
    assert a["active_days_28"] == 7           # 11/18 起（不含 11/16）
    assert a["total_active_days"] == 8

    ret = data["retention"]
    assert (ret["eligible_weeks"], ret["retained_weeks"]) == (3, 2)
    assert ret["next_week_rate"] == pytest.approx(2 / 3, abs=1e-3)

    s = data["search"]
    assert s["searches"] == 4 and s["opens_within_30s"] == 2
    assert s["open_rate"] == 0.5 and s["avg_hits"] == 1.5

    r = data["rag"]
    assert r["asks"] == 1 and r["citations_clicked"] == 2 and r["citation_rate"] == 2.0

    # 汇总里不能出现任何笔记内容 / 路径 / 查询词
    blob = json.dumps(data, ensure_ascii=False)
    assert "机密内容" not in blob and "私密.md" not in blob


def test_summary_duty_metrics_from_readonly_db(tmp_path):
    root = _dev_root(tmp_path)
    store = DutyStore.for_vault(root)
    try:
        base = datetime(2026, 12, 1, 10).timestamp()
        # 两个不同周各一条运行（近 4 周），其中一条带估算费用
        r1 = store.create_run(duty_id="daily_brief", vault_generation=1, slot="s1", now=base)["run"]
        store.transition_run(r1["run_id"], "running", now=base + 1,
                             model_usage={"calls": 1, "input_chars": 100, "cost": 0.125})
        r2 = store.create_run(duty_id="daily_brief", vault_generation=1, slot="s2",
                              now=base + 7 * 86400)["run"]
        store.transition_run(r2["run_id"], "running", now=base + 7 * 86400 + 1,
                             model_usage={"calls": 1, "input_chars": 100})
        # 已采纳提案（applied）+ 已拒绝提案（rejected）；审阅耗时分别 120s / 30s → 中位数 75s
        p1 = store.create_proposal(
            proposal_id="p1", run_id=r1["run_id"], ops=[], diffs=[], manifest=[], sources=[],
            reason="a", proposal_hash="h1", now=base,
        )
        store.record_decision("p1", version=1, decision="approve", actor="u", now=base + 120)
        store.transition_proposal("p1", "applied", expected="applying")
        p2 = store.create_proposal(
            proposal_id="p2", run_id=r2["run_id"], ops=[], diffs=[], manifest=[], sources=[],
            reason="b", proposal_hash="h2", now=base + 7 * 86400,
        )
        store.record_decision("p2", version=1, decision="reject", actor="u",
                              now=base + 7 * 86400 + 30)
        assert p1 and p2
    finally:
        store.close()

    stats = UsageStats(root, clock=lambda: datetime(2026, 12, 15, 20))
    d = stats.summary(weeks=4)["duty"]
    assert d["runs_total"] == 2 and d["runs_window"] == 2
    assert d["proposals_total"] == 2 and d["accepted"] == 1 and d["rejected"] == 1
    assert d["adoption_rate"] == 0.5
    assert d["review_time_median_s"] == pytest.approx(75.0)
    assert d["weeks_with_runs"] == 2 and d["weekly_reuse_rate"] == 0.5
    assert d["model_cost_yuan_window"] == pytest.approx(0.125)

    # 无 duty.db 时全 0 / None，不报错
    empty = UsageStats(_dev_root(tmp_path / "empty"), clock=lambda: datetime(2026, 12, 15, 20))
    d0 = empty.summary()["duty"]
    assert d0["runs_total"] == 0 and d0["adoption_rate"] is None and d0["review_time_median_s"] is None


def test_usage_api_event_and_summary(client):
    assert client.post("/api/usage/event", json={"name": "app_open"}).status_code == 200
    bad = client.post("/api/usage/event", json={"name": "unknown"})
    assert bad.status_code == 400
    res = client.get("/api/usage/summary", params={"weeks": 2})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["window_weeks"] == 2
    assert data["events_total"] >= 1
    assert data["activity"]["dau"] == 1      # 测试里刚上报了 app_open
    assert "privacy" in data and "definitions" in data
    assert data["search"]["searches"] == 0 and data["search"]["open_rate"] is None


def test_usage_report_markdown(tmp_path):
    from tools.usage_report import render_report

    root = _dev_root(tmp_path)
    stats = UsageStats(root, clock=lambda: datetime(2026, 12, 15, 20))
    stats.record("app_open")
    stats.clock = lambda: datetime(2026, 12, 15, 20, 1)
    stats.record("search", {"mode": "fts", "hits": 2, "total": 2})
    stats.record("search_open")
    text = render_report(stats.summary(weeks=4), str(root))
    assert "我的使用回顾" in text
    assert "搜索 → 打开" in text and "默认不上传" in text
    assert "100%" in text  # 1 次搜索 1 次打开
