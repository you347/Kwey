"""规模基准：合成知识库 → 建索引 / 增量写 / 检索 / 重开 / 内存 基线。

用法：
    python tools/bench.py                          # 1k + 10k 两档
    python tools/bench.py --scales 1000,10000,50000
    python tools/bench.py --out docs/benchmarks/2026-12-15-win64

每个规模都在独立子进程里生成与测量（避免上一档的内存/缓存污染下一档），
父进程汇总成 JSON 与 Markdown 表格（``--out`` 同时写 .json 与 .md）。

测量项：
- generate_s：写合成库耗时；
- index_build_s：从零建索引（``open_vault → full_scan``）；
- incremental：经 VaultService 统一写路径改一篇笔记（含原子写/索引/事件）的耗时；
- search：直接调用真实搜索路由（FTS + 操作符 + hybrid 降级），每个查询多轮取样；
- reopen_existing_ms：已有索引时再次打开（init_services + restore_graph）耗时；
- index_db_mb / vault_mb / rss / peak_rss。

脚本只读仓储代码、只写临时目录（``--keep`` 可保留现场），不修改用户数据。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MARKER = "@@BENCH@@"
KEYWORDS = ["项目评审", "知识管理", "发布计划", "用户研究", "数据分析", "会议纪要", "设计方案", "学习笔记"]
GROUPS = 20
TAG_CATEGORIES = 8
DEFAULT_SCALES = "1000,10000"


# ------------------------------------------------------------------ 合成库
def generate_vault(root: Path, count: int, seed: int = 42) -> dict:
    """生成确定性的合成知识库（中文正文、嵌套目录、标签、双链、少量英文词）。"""
    import random

    rng = random.Random(seed)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    made_dirs: set = set()
    total_bytes = 0
    filler = (
        "本段用于填充正文长度，模拟真实笔记的段落密度与中文检索负载，"
        "包含若干停顿、标点与用于区分文档的编号。"
    )
    for i in range(count):
        group = i % GROUPS
        folder = root / "notes" / f"g{group:02d}"
        if folder not in made_dirs:
            folder.mkdir(parents=True, exist_ok=True)
            made_dirs.add(folder)
        k1 = KEYWORDS[i % len(KEYWORDS)]
        k2 = KEYWORDS[(i + 2) % len(KEYWORDS)]
        tags = [f"主题/分类{i % TAG_CATEGORIES}", f"批次/组{group}"]
        nxt = (i + 1) % count
        nxt2 = (i + 7) % count
        body = (
            f"---\ntitle: 笔记{i:06d}\ntags: [{tags[0]}, {tags[1]}]\n"
            f"created: 2026-01-01T09:00:00+08:00\n---\n\n"
            f"# 笔记{i:06d}\n\n"
            f"本文围绕{k1}与{k2}展开，记录第 {i} 号样本的阶段进展。{filler}\n"
            f"延伸阅读：[[笔记{nxt:06d}]]、[[笔记{nxt2:06d}]]；"
            f"关联主题 #{tags[0]}，状态 {rng.choice(['进行中', '已完成', '待复核'])}。\n\n"
            f"## 详情\n\n"
            f"- 要点一：{k1}的结论与待办（第 {i} 条）\n"
            f"- 要点二：{k2}的输入输出与检查项\n"
            f"- 要点三：roadmap check {i % 17} / 复核记录\n\n"
            f"{filler}{filler}\n"
        )
        data = body.encode("utf-8")
        total_bytes += len(data)
        path = folder / f"笔记{i:06d}.md"
        path.write_bytes(data)
    return {"notes": count, "bytes": total_bytes, "seed": seed}


def _sample_note_rel(count: int) -> str:
    idx = count // 2
    return f"notes/g{idx % GROUPS:02d}/笔记{idx:06d}.md"


def _queries(count: int) -> list:
    return [
        "项目评审",
        "知识管理 用户研究",
        f"path:notes/g{9:02d} 知识管理",
        f"tag:主题/分类{3 % TAG_CATEGORIES}",
        f"file:笔记{max(0, count - 1):06d}",
        "roadmap",
    ]


# ------------------------------------------------------------------ 进程指标
def _memory_mb() -> dict:
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            counters = PMC()
            counters.cb = ctypes.sizeof(PMC)
            handle = kernel32.GetCurrentProcess()
            if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return {"rss_mb": None, "peak_rss_mb": None}
            return {
                "rss_mb": round(counters.WorkingSetSize / 1048576, 1),
                "peak_rss_mb": round(counters.PeakWorkingSetSize / 1048576, 1),
            }
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {"rss_mb": None, "peak_rss_mb": round(peak / 1024, 1)}
    except Exception:  # noqa: BLE001 —— 指标是增强项，拿不到不影响基准
        return {"rss_mb": None, "peak_rss_mb": None}


def _dir_size_mb(path: Path, suffixes=None) -> float:
    total = 0
    if not path.exists():
        return 0.0
    for p in path.rglob("*"):
        try:
            if not p.is_file():
                continue
            if suffixes and p.suffix not in suffixes:
                continue
            total += p.stat().st_size
        except OSError:
            continue
    return round(total / 1048576, 2)


def _retry_rmtree(path: Path) -> None:
    for _ in range(5):
        try:
            shutil.rmtree(path)
            return
        except OSError:
            time.sleep(0.3)


# ------------------------------------------------------------------ 单档测量
def run_scale(scale: int, seed: int = 42, repeats: int = 5, work_dir: Path = None) -> dict:
    """在当前进程测量一个规模；返回可 JSON 化的结果字典（结束会 reset 服务）。"""
    from app.api import deps

    work = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix=f"kwey-bench-{scale}-"))
    vault_root = work / "vault" if work_dir else work
    cleanup = work_dir is None
    result: dict = {"scale": int(scale), "seed": int(seed), "repeats": int(repeats)}
    try:
        deps.reset_services()
        started = time.perf_counter()
        gen = generate_vault(vault_root, scale, seed=seed)
        result["generate_s"] = round(time.perf_counter() - started, 3)
        result["vault_bytes"] = gen["bytes"]

        # 1) 从零建索引
        started = time.perf_counter()
        deps.init_services(vault_root, open_now=False)
        vault = deps.require_vault()
        info = vault.open_vault()
        result["index_build_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["note_count"] = int(vault.db.count_notes())
        assert result["note_count"] == scale, (result["note_count"], scale)
        result["index_build_ms_per_note"] = round(result["index_build_ms"] / max(1, scale), 3)
        result["index_db_mb"] = _dir_size_mb(vault_root / ".kwey", suffixes={".db", ".db-wal", ".db-shm"})
        result["vault_mb"] = _dir_size_mb(vault_root)
        result["cold_open_reported_notes"] = int(info.get("note_count") or 0)

        # 2) 增量写（经统一写路径改一篇笔记）
        rel = _sample_note_rel(scale)
        target = vault.paths.to_abs(rel)
        original = target.read_text(encoding="utf-8")
        samples = []
        for n in range(repeats):
            started = time.perf_counter()
            vault.write_note(rel, original + f"\n\n增量基准写入 {n} 项目评审\n")
            samples.append((time.perf_counter() - started) * 1000)
        result["incremental"] = {
            "p50_ms": round(statistics.median(samples), 2),
            "min_ms": round(min(samples), 2),
            "max_ms": round(max(samples), 2),
        }

        # 3) 检索（真实路由函数：FTS 操作符 + freshness 重排 + hybrid 降级）
        from app.api.routes_search import search as search_route

        query_defs = [(q, "fts") for q in _queries(scale)] + [("项目评审", "hybrid")]
        # 预热一次（加载 freshness/重排等惰性路径），不计入样本
        asyncio.run(search_route(q="知识管理", limit=10, mode="fts", as_of=None))
        by_query = []
        all_wall = []
        for q, mode in query_defs:
            wall_samples = []
            server_samples = []
            hits = total = 0
            for _ in range(max(1, repeats)):
                started = time.perf_counter()
                payload = asyncio.run(search_route(q=q, limit=50, mode=mode, as_of=None))
                wall_samples.append((time.perf_counter() - started) * 1000)
                data = payload["data"]
                server_samples.append(float(data.get("elapsed_ms") or 0.0))
                hits = len(data.get("hits") or [])
                total = int(data.get("total") or 0)
            all_wall.extend(wall_samples)
            by_query.append({
                "q": q,
                "mode": mode,
                "p50_ms": round(statistics.median(wall_samples), 2),
                "p95_ms": round(_percentile(wall_samples, 95), 2),
                "server_p50_ms": round(statistics.median(server_samples), 2),
                "hits": hits,
                "total": total,
            })
        result["search"] = {
            "p50_ms": round(statistics.median(all_wall), 2),
            "p95_ms": round(_percentile(all_wall, 95), 2),
            "max_ms": round(max(all_wall), 2),
            "by_query": by_query,
        }

        mem = _memory_mb()
        result.update(mem)

        # 4) 已有索引时重开（日常启动快路径）
        deps.reset_services()
        started = time.perf_counter()
        deps.init_services(vault_root, open_now=True)
        result["reopen_existing_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["reopen_note_count"] = int(deps.require_vault().db.count_notes())
    finally:
        try:
            deps.reset_services()
        except Exception:  # noqa: BLE001
            pass
        if cleanup:
            _retry_rmtree(work)
    return result


def _percentile(values, pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[k]


def _git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _meta(label: str, scales: list) -> dict:
    from app import __version__

    cpu = os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or platform.machine()
    return {
        "label": label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu": cpu,
        "app_version": str(__version__),
        "git_commit": _git_commit(),
        "scales": scales,
    }


# ------------------------------------------------------------------ 子进程入口
def _child_main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--_child", type=int, required=True, dest="scale")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--repeats", type=int, default=5)
    args = ap.parse_args(argv)
    data = run_scale(args.scale, seed=args.seed, repeats=args.repeats)
    print(MARKER + json.dumps(data, ensure_ascii=False))
    return 0


# ------------------------------------------------------------------ 父进程
def _run_child(scale: int, seed: int, repeats: int) -> dict:
    cmd = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
           "--_child", str(scale), "--seed", str(seed), "--repeats", str(repeats)]
    proc = subprocess.run(
        cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=3600,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        raise SystemExit(f"[bench] {scale} 档失败（exit {proc.returncode}）:\n{tail}")
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith(MARKER):
            return json.loads(line[len(MARKER):])
    raise SystemExit(f"[bench] {scale} 档没有返回结果:\n{proc.stdout[-800:]}")


def render_markdown(payload: dict) -> str:
    meta = payload["meta"]
    results = payload["results"]
    lines = [
        f"# Kwey 规模基准（{meta.get('label') or 'run'}）",
        "",
        f"- 时间：{meta['generated_at']}",
        f"- 环境：{meta['platform']} · Python {meta['python']} · {meta['cpu']}",
        f"- 版本：v{meta['app_version']} @ {meta['git_commit']}",
        "",
        "| 规模 | 生成 s | 全量建索引 s | 增量写 p50 ms | 重开已有索引 ms | 搜索 p50 ms | 搜索 p95 ms | index.db MB | RSS MB | RSS 峰值 MB |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    def num(v, digits=2):
        return "—" if v is None else f"{v:.{digits}f}"

    for r in results:
        lines.append(
            f"| {r['scale']} | {num(r['generate_s'], 2)} | {num(r['index_build_ms'] / 1000, 2)} | "
            f"{num(r['incremental']['p50_ms'], 2)} | {num(r['reopen_existing_ms'], 0)} | "
            f"{num(r['search']['p50_ms'], 2)} | {num(r['search']['p95_ms'], 2)} | "
            f"{num(r['index_db_mb'], 2)} | {num(r.get('rss_mb'), 1)} | {num(r.get('peak_rss_mb'), 1)} |"
        )
    lines.append("")
    for r in results:
        lines.append(f"## {r['scale']} 篇 · 查询明细")
        lines.append("")
        lines.append("| 查询 | 模式 | 命中 | 总数 | p50 ms | p95 ms | 服务端 p50 ms |")
        lines.append("|---|---|---:|---:|---:|---:|---:|")
        for q in r["search"]["by_query"]:
            lines.append(
                f"| `{q['q']}` | {q['mode']} | {q['hits']} | {q['total']} | "
                f"{num(q['p50_ms'], 2)} | {num(q['p95_ms'], 2)} | {num(q['server_p50_ms'], 2)} |"
            )
        lines.append("")
    lines.extend([
        "说明：每个规模在独立子进程里测量；搜索直接调用真实搜索路由（含 freshness 重排与 hybrid 降级）；",
        "增量写经 VaultService 统一写路径（原子写 + 增量索引 + 事件）；详细字段见同名 .json。",
        "",
    ])
    return "\n".join(lines)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--_child" in argv:
        return _child_main(argv)
    ap = argparse.ArgumentParser(description="Kwey 规模基准")
    ap.add_argument("--scales", default=DEFAULT_SCALES, help="逗号分隔的笔记数，默认 1000,10000")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--repeats", type=int, default=5, help="每项查询/增量取样次数")
    ap.add_argument("--out", default="", help="输出前缀：同时写 <out>.json 与 <out>.md")
    ap.add_argument("--label", default="", help="结果标签，例如 win64-baseline")
    args = ap.parse_args(argv)

    try:
        scales = [int(x) for x in str(args.scales).replace(" ", "").split(",") if x]
    except ValueError as exc:
        raise SystemExit(f"--scales 解析失败: {exc}") from exc
    if not scales or any(s < 1 for s in scales):
        raise SystemExit("--scales 需要正整数")
    scales = sorted(set(scales))

    results = []
    for scale in scales:
        started = time.perf_counter()
        print(f"[bench] 开始 {scale} 篇…", flush=True)
        data = _run_child(scale, args.seed, args.repeats)
        results.append(data)
        print(
            f"[bench] {scale} 篇完成：建索引 {data['index_build_ms'] / 1000:.2f}s，"
            f"搜索 p50 {data['search']['p50_ms']:.2f}ms / p95 {data['search']['p95_ms']:.2f}ms"
            f"（{time.perf_counter() - started:.1f}s）",
            flush=True,
        )

    payload = {"meta": _meta(args.label, scales), "results": results}
    markdown = render_markdown(payload)
    if args.out:
        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        json_path = out.with_suffix(".json")
        md_path = out.with_suffix(".md")
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path.write_text(markdown, encoding="utf-8")
        print(f"[bench] 已写入 {json_path} 与 {md_path}")
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
