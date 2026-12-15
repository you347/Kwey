/* 我的使用回顾（本地）：设置页「关于」分组下的动态卡片。
 * 数据来自 GET /api/usage/summary（只含事件计数与时间，不含笔记内容/路径/查询词）；
 * 数据存于 <vault>/.kwey/usage-events.jsonl，默认不上传，可随时删除。
 */
import { api } from './api.js';
import { registerSection } from './settings/registry.js';

export const SECTION_ID = 'usage-stats-section';

let mountEl = null;
let summary = null;
let errorText = '';
let loading = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function pct(rate) {
  if (rate == null || !Number.isFinite(Number(rate))) return '—';
  return `${Math.round(Number(rate) * 100)}%`;
}

function row(label, value) {
  const item = el('div', 'usage-row');
  item.append(el('span', 'usage-row__label', label), el('span', 'usage-row__value', value));
  return item;
}

function render() {
  if (!mountEl) return;
  mountEl.textContent = '';
  if (loading && !summary) {
    mountEl.appendChild(el('p', 'settings-muted', '读取本地使用指标…'));
    return;
  }
  if (errorText) mountEl.appendChild(el('p', 'settings-muted', `读取失败：${errorText}`));
  if (!summary) return;
  const a = summary.activity || {};
  const s = summary.search || {};
  const r = summary.rag || {};
  const d = summary.duty || {};
  const ret = summary.retention || {};
  const wrap = el('div', 'usage-stats');
  wrap.append(
    row('活跃', `今日${a.active_today ? '已使用' : '未使用'} · 近 7 天 ${a.active_days_7 ?? 0} 天 · 近 28 天 ${a.active_days_28 ?? 0} 天`),
    row('搜索 → 打开', `${s.opens_within_30s ?? 0} / ${s.searches ?? 0} 次在 30 秒内打开（${pct(s.open_rate)}）`),
    row('RAG 引用', `${r.citations_clicked ?? 0} 次点击 / ${r.asks ?? 0} 次提问（${pct(r.citation_rate)}）`),
    row('值班采纳', `${pct(d.adoption_rate)}（采纳 ${d.accepted ?? 0} · 拒绝 ${d.rejected ?? 0}）`),
    row('审阅耗时', d.review_time_median_s == null ? '—' : `${Number(d.review_time_median_s).toFixed(1)} 秒（中位数）`),
    row('值班周复用', `近 ${summary.window_weeks || 4} 周有 ${d.weeks_with_runs ?? 0} 周有运行（${pct(d.weekly_reuse_rate)}）`),
    row('次周留存', ret.next_week_rate == null
      ? '数据不足（需跨两个自然周）'
      : `${pct(ret.next_week_rate)}（${ret.retained_weeks}/${ret.eligible_weeks} 周）`),
  );
  mountEl.appendChild(wrap);
  mountEl.appendChild(el(
    'p',
    'settings-muted',
    '只在本机统计事件名与数值，不含笔记内容、路径或查询词；默认不上传。'
      + '数据存于 .kwey/usage-events.jsonl；周报：python tools/usage_report.py --vault "<库路径>"',
  ));
}

async function refresh() {
  if (!mountEl) return;
  loading = true;
  errorText = '';
  if (summary) render();
  try {
    summary = await api.get('/api/usage/summary', { weeks: 4 });
  } catch (err) {
    errorText = err && err.message ? err.message : '未知错误';
  } finally {
    loading = false;
    render();
  }
}

export function initUsageStats() {
  registerSection({
    id: 'usage-stats',
    group: 'about',
    domId: SECTION_ID,
    order: 15,
    title: '我的使用回顾（本地）',
    description: '活跃 / 搜索→打开 / RAG 引用 / 值班采纳与留存；只在本机统计事件计数，不上传',
    mount: (body) => {
      mountEl = body;
      render();
    },
    refresh: () => refresh(),
  });
}
