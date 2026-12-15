"""每日写作量：统一写路径累计字数增量，GET /api/pulse 以 ``data.daily`` 返回最近 84 天。"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from app.agent.auth import TokenStore
from app.index.words import word_count
from app.vault.writing_stats import DAILY_DAYS, WritingStats

TODAY = datetime(2026, 12, 15, 10, 0, 0)


class Clock:
    """可推进的假时钟；``stats.clock = clock`` 后统计按它返回的本地日期归档。"""

    def __init__(self, now: datetime = TODAY) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _words(series, day: str) -> int:
    return next(item["words"] for item in series if item["date"] == day)


# ---------------------------------------------------------------- 存储本身
def test_add_accumulates_per_local_date(tmp_path):
    clock = Clock()
    stats = WritingStats(tmp_path, clock=clock)
    stats.add(30)
    stats.add(12)
    clock.now = datetime(2026, 12, 16, 0, 0, 0)  # 跨过本地午夜
    stats.add(5)
    assert _words(stats.series(), "2026-12-15") == 42
    assert _words(stats.series(), "2026-12-16") == 5


@pytest.mark.parametrize("delta", [0, -7])
def test_add_ignores_non_positive_delta(tmp_path, delta):
    stats = WritingStats(tmp_path, clock=Clock())
    stats.add(delta)
    assert all(item["words"] == 0 for item in stats.series())
    assert not stats.path.exists()  # 没有可记的内容时不落盘


def test_series_covers_last_84_days_ascending(tmp_path):
    series = WritingStats(tmp_path, clock=Clock()).series()
    assert len(series) == DAILY_DAYS == 84
    assert series[-1] == {"date": "2026-12-15", "words": 0}
    assert series[0] == {"date": "2026-09-23", "words": 0}  # 今天往前 83 天
    assert [item["date"] for item in series] == sorted(item["date"] for item in series)
    assert all(set(item) == {"date", "words"} and isinstance(item["words"], int) for item in series)


def test_data_lives_in_kwey_as_json(tmp_path):
    stats = WritingStats(tmp_path, clock=Clock())
    stats.add(8)
    saved = json.loads((tmp_path / ".kwey" / "writing-stats.json").read_text(encoding="utf-8"))
    assert saved == {"version": 1, "days": {"2026-12-15": 8}}
    # 不依赖内存：新的实例从磁盘读到同一份数据（CLI / MCP stdio 是另一个进程）
    assert WritingStats(tmp_path, clock=Clock()).series()[-1]["words"] == 8


def test_missing_or_damaged_file_counts_as_no_record(tmp_path):
    stats = WritingStats(tmp_path, clock=Clock())
    assert stats.series()[-1]["words"] == 0
    (tmp_path / ".kwey").mkdir()
    (tmp_path / ".kwey" / "writing-stats.json").write_text("{坏掉的", encoding="utf-8")
    assert stats.series()[-1]["words"] == 0
    stats.add(3)  # 损坏后仍能重新记录
    assert stats.series()[-1]["words"] == 3


def test_storage_failure_is_raised_to_caller(tmp_path):
    blocker = tmp_path / ".kwey"
    blocker.write_text("占住 .kwey 的位置", encoding="utf-8")  # 父路径是文件 → 无法建目录与加锁
    stats = WritingStats(tmp_path, clock=Clock())
    with pytest.raises(OSError):
        stats.add(100)


# ---------------------------------------------------------------- 统一写路径
def test_create_and_save_accumulate_added_words(vault):
    vault.writing_stats.clock = Clock()
    vault.create_note("写作/a.md", content="你好 world")  # 新建：保存前 0 字
    assert _words(vault.writing_stats.series(), "2026-12-15") == 3  # 2 个汉字 + 1 个拉丁词
    vault.write_note("写作/a.md", content="你好 world 再加四个字")  # 增加五个汉字
    assert _words(vault.writing_stats.series(), "2026-12-15") == 8


def test_unchanged_saves_and_deletions_do_not_count(vault):
    vault.writing_stats.clock = Clock()
    vault.create_note("写作/b.md", content="一二三四五六七八九十")
    vault.write_note("写作/b.md", content="一二三四五六七八九十")  # 原样保存：不计
    vault.write_note("写作/b.md", content="一二三")  # 删掉七个字：不计
    assert _words(vault.writing_stats.series(), "2026-12-15") == 10
    # 每次保存单独比较：删掉后再写回五个字，这五个字算新写的（不与删掉的相抵）
    vault.write_note("写作/b.md", content="一二三四五")
    assert _words(vault.writing_stats.series(), "2026-12-15") == 12


def test_saves_are_filed_by_local_day(vault):
    clock = Clock(datetime(2026, 12, 15, 23, 59, 0))
    vault.writing_stats.clock = clock
    vault.create_note("夜深.md", content="睡前写的")
    clock.now = datetime(2026, 12, 16, 0, 1, 0)
    vault.write_note("夜深.md", content="睡前写的 醒来又写")
    series = vault.writing_stats.series()
    assert _words(series, "2026-12-15") == 4
    assert _words(series, "2026-12-16") == 4
    assert series[-1]["date"] == "2026-12-16"


def test_stats_failure_does_not_break_saving(vault, monkeypatch):
    def explode(delta):
        raise RuntimeError("统计模块故障")

    monkeypatch.setattr(vault.writing_stats, "add", explode)
    result = vault.write_note("欢迎.md", content="# 统计坏了也能保存\n\n正文")
    assert result["updated"] is True
    assert vault.read_note("欢迎.md")["content"].startswith("# 统计坏了也能保存")
    vault.create_note("统计坏了也能新建.md", content="正文")
    assert (vault.paths.root / "统计坏了也能新建.md").is_file()


def test_pulse_returns_daily_for_home_heatmap(client, vault_dir):
    token = TokenStore(vault_dir).issue("write", "daily-test")["token"]
    client.headers.update({"X-Kwey-Token": token})
    first, second = "通过接口新写的正文内容", "通过接口新写的正文内容 再加几个字"
    client.post("/api/note", json={"path": "热力图.md", "content": first})
    client.put("/api/note", json={"path": "热力图.md", "content": second})
    daily = client.get("/api/pulse").json()["data"]["daily"]
    expected = word_count(first) + (word_count(second) - word_count(first))
    assert len(daily) == 84
    assert daily[-1]["date"] == datetime.now().date().isoformat()
    assert daily[-1]["words"] == expected == 16
    assert sum(item["words"] for item in daily) == expected  # 其余 83 天没有记录，为 0
