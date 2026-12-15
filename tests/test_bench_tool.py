"""规模基准工具：合成库确定性、测量项齐全、小规模结果自洽。"""

from __future__ import annotations

from pathlib import Path

from app.api import deps
from tools import bench


def test_generate_vault_is_deterministic(tmp_path: Path):
    root = tmp_path / "v1"
    info = bench.generate_vault(root, 48, seed=7)
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.md"))
    assert info["notes"] == 48 and len(files) == 48
    assert info["bytes"] == sum((root / f).stat().st_size for f in files)
    # 目录分组 / 标签 / 双链齐全
    sample = (root / files[0]).read_text(encoding="utf-8")
    assert "tags: [主题/分类0, 批次/组0]" in sample and "[[" in sample and "# 笔记000000" in sample

    other = tmp_path / "v2"
    bench.generate_vault(other, 48, seed=7)
    assert (other / files[0]).read_text(encoding="utf-8") == sample
    assert sorted(p.relative_to(other).as_posix() for p in other.rglob("*.md")) == files


def test_run_scale_reports_expected_metrics(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("KWEY_BACKUPS_DIR", str(tmp_path / "backups"))
    work = tmp_path / "vault"
    result = bench.run_scale(36, seed=7, repeats=1, work_dir=work)
    try:
        assert result["scale"] == 36 and result["note_count"] == 36
        assert result["generate_s"] > 0
        assert result["index_build_ms"] > 0 and result["reopen_existing_ms"] > 0
        assert result["reopen_note_count"] == 36
        assert result["incremental"]["p50_ms"] > 0
        assert result["vault_bytes"] > 0 and result["index_db_mb"] > 0
        assert result["search"]["p50_ms"] >= 0 and result["search"]["p95_ms"] >= result["search"]["p50_ms"]
        assert len(result["search"]["by_query"]) == len(bench._queries(36)) + 1  # 含 1 个 hybrid 降级
        for q in result["search"]["by_query"]:
            assert q["total"] >= 1 and q["hits"] >= 1, q
        modes = [(q["q"], q["mode"]) for q in result["search"]["by_query"]]
        assert ("项目评审", "fts") in modes and ("项目评审", "hybrid") in modes
    finally:
        deps.reset_services()
