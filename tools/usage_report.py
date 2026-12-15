"""本地使用周报：读取 vault 的本地指标（usage-events.jsonl + duty.db）输出 Markdown。

用法：
    python tools/usage_report.py --vault "D:/my/notes"                # 打印 Markdown
    python tools/usage_report.py --vault "D:/my/notes" --out report.md
    python tools/usage_report.py --vault "D:/my/notes" --json          # 输出 JSON

数据全部来自本地文件，不联网、不上传；不含笔记内容、路径或查询词。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.vault.usage_stats import UsageStats  # noqa: E402


def _pct(value) -> str:
    return "—" if value is None else f"{round(float(value) * 100)}%"


def render_report(summary: dict, vault_path: str = "") -> str:
    a = summary.get("activity") or {}
    ret = summary.get("retention") or {}
    s = summary.get("search") or {}
    r = summary.get("rag") or {}
    d = summary.get("duty") or {}
    median = d.get("review_time_median_s")
    if ret.get("next_week_rate") is None:
        retention_text = "数据不足（需跨两个自然周）"
    else:
        retention_text = (
            f"{_pct(ret.get('next_week_rate'))}"
            f"（{ret.get('retained_weeks', 0)}/{ret.get('eligible_weeks', 0)} 周）"
        )
    lines = [
        "# 我的使用回顾（本地周报）",
        "",
        f"- 生成时间：{summary.get('generated_at')}",
    ]
    if vault_path:
        lines.append(f"- 知识库：{vault_path}")
    lines += [
        f"- 统计窗口：近 {summary.get('window_weeks', 4)} 周 · 累计事件 {summary.get('events_total', 0)} 条",
        "",
        "| 指标 | 本机统计 |",
        "|---|---|",
        f"| 活跃 | 今日{'已使用' if a.get('active_today') else '未使用'} · DAU {a.get('dau', 0)} · WAU {a.get('wau', 0)} · 近 7 天 {a.get('active_days_7', 0)} 天 · 近 28 天 {a.get('active_days_28', 0)} 天 |",
        f"| 搜索 → 打开（30 秒内） | {s.get('opens_within_30s', 0)} / {s.get('searches', 0)} 次（{_pct(s.get('open_rate'))}） |",
        f"| RAG 引用 | {r.get('citations_clicked', 0)} 次点击 / {r.get('asks', 0)} 次提问（{_pct(r.get('citation_rate'))}） |",
        f"| 值班提案采纳 | {_pct(d.get('adoption_rate'))}（采纳 {d.get('accepted', 0)} · 拒绝 {d.get('rejected', 0)}） |",
        f"| 人工审阅耗时中位数 | {'—' if median is None else f'{float(median):.1f} 秒'} |",
        f"| 值班周复用 | 近 {summary.get('window_weeks', 4)} 周有 {d.get('weeks_with_runs', 0)} 周有运行（{_pct(d.get('weekly_reuse_rate'))}） |",
        f"| 次周留存 | {retention_text} |",
        "> 仅本机统计：事件名与数值，不含笔记内容、路径或查询词；默认不上传。",
        "> 口径定义见 `GET /api/usage/summary` 的 `definitions` 字段。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Kwey 本地使用周报")
    ap.add_argument("--vault", required=True, help="知识库文件夹（绝对路径）")
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--out", default="", help="写入 Markdown 文件（可选）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 而非 Markdown")
    args = ap.parse_args(argv)

    root = Path(args.vault).expanduser().resolve()
    if not root.is_dir():
        print(f"知识库目录不存在: {args.vault}", file=sys.stderr)
        return 2
    summary = UsageStats(root).summary(weeks=args.weeks)
    text = (json.dumps(summary, ensure_ascii=False, indent=2)
            if args.json else render_report(summary, str(root)))
    if args.out:
        out = Path(args.out)
        out.write_text(text + ("\n" if not text.endswith("\n") else ""), encoding="utf-8")
        print(f"已写入 {out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
