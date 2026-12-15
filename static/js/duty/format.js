/* 值班面板的纯格式化 / 预算 / 行级 diff（从 duty.js 抽出）。
 *
 * 只依赖入参，不触碰 DOM / dt 等模块状态，可在 Node 中直接单测
 * （tests/js/duty-format.test.mjs）。duty.js 只负责把结果塞进 DOM。
 */

import { str, num } from './normalize.js';

export const MAX_DIFF_ROWS = 400;

export const RECIPE_META = {
  inbox_duty: { label: '收件箱值班', desc: '把捕获内容按白名单目录与标签归置（仅补标签 / 移动）' },
  daily_brief: { label: '每日知识简报', desc: '汇总最近一天的变化、关联与明确待办' },
  weekly_health: { label: '每周健康巡检', desc: '列出最重要的体检问题与证据' },
};

const WEEKDAY_LABEL = ['一', '二', '三', '四', '五', '六', '日'];

export function recipeLabel(recipe) {
  return (RECIPE_META[recipe] && RECIPE_META[recipe].label) || recipe || '未知职责';
}

export function fmtTime(v) {
  if (v == null || v === '') return '';
  let t = NaN;
  if (typeof v === 'number') {
    t = v < 1e12 ? v * 1000 : v;
  } else {
    const s = String(v).trim();
    // 纯数字字符串：按 epoch 秒 / 毫秒识别（normalize 可能把数值时间戳转成字符串）
    if (/^\d+(?:\.\d+)?$/.test(s)) {
      const n = Number(s);
      if (Number.isFinite(n) && n >= 1e9) t = n < 1e12 ? n * 1000 : n;
    }
    if (!Number.isFinite(t)) t = Date.parse(s);
  }
  if (!Number.isFinite(t)) return String(v);
  const d = new Date(t);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function isExpired(iso, now = Date.now()) {
  if (!iso) return false;
  const t = Date.parse(iso);
  return Number.isFinite(t) && t < now;
}

export function scheduleText(schedule) {
  if (!schedule) return '仅手动';
  if (typeof schedule === 'string') return schedule;
  const kind = str(schedule.kind ?? schedule.mode);
  if (!kind || kind === 'manual') return '仅手动';
  if (kind === 'daily') return `每日 ${schedule.at || schedule.time || '—'}`;
  if (kind === 'weekly') {
    const idx = num(schedule.weekday ?? schedule.day);
    const day = idx == null ? '—' : (WEEKDAY_LABEL[idx] || String(idx));
    return `每周${day} ${schedule.at || schedule.time || ''}`.trim();
  }
  return kind;
}

/** 运行时段：schedule.window = {start, end}（HH:MM，end <= start 表示跨午夜）。 */
export function scheduleWindow(schedule) {
  if (!schedule || typeof schedule !== 'object') return null;
  const win = schedule.window;
  if (!win || typeof win !== 'object') return null;
  const parse = (text) => {
    const match = /^(\d{1,2}):(\d{2})$/.exec(str(text));
    if (!match) return null;
    const value = Number(match[1]) * 60 + Number(match[2]);
    return value >= 0 && value < 1440 ? value : null;
  };
  const start = parse(win.start);
  const end = parse(win.end);
  if (start == null || end == null || start === end) return null;
  return { start, end };
}

/** 运行时段切成 0~1440 分钟内的连续片段（跨午夜拆成两段，供轨道画区间）。 */
export function windowSegments(schedule) {
  const win = scheduleWindow(schedule);
  if (!win) return [];
  if (win.end > win.start) return [[win.start, win.end]];
  return [[win.start, 1440], [0, win.end]];
}

export function scheduleWindowText(schedule) {
  const win = schedule && schedule.window;
  if (!win || typeof win !== 'object' || !win.start || !win.end) return '';
  return `${win.start}–${win.end}`;
}

/** 操作预算：每轮最多改多少项、涉及多少文件。只写后端 limits 里真实存在的字段。 */
export function opsBudgetText(limits) {
  if (!limits || typeof limits !== 'object') return '默认';
  const parts = [];
  if (limits.max_ops != null) parts.push(`≤${limits.max_ops} 项/轮`);
  if (limits.max_files != null) parts.push(`≤${limits.max_files} 文件`);
  return parts.length ? parts.join(' · ') : '默认';
}

/** 模型预算：每轮的模型调用次数、输入字符数与金额上限（后端 RunBudget 的硬约束，超限即中止）。
 *  金额上限单位是分（max_cost_cents）；后端没配模型单价或未返回 usage 时不会估算实际费用。 */
export function modelBudgetText(limits) {
  if (!limits || typeof limits !== 'object') return '未设置';
  const calls = num(limits.max_model_calls);
  const chars = num(limits.max_model_input_chars);
  const costCents = num(limits.max_cost_cents);
  if (calls == null && chars == null && costCents == null) return '未设置';
  const parts = [];
  if (calls != null) parts.push(`最多 ${calls} 次调用`);
  if (chars != null) parts.push(`输入合计 ≤${chars} 字符`);
  if (costCents != null) parts.push(`金额上限 ¥${(costCents / 100).toFixed(2)}`);
  return parts.join('，');
}

/** 运行记录里的模型用量，对照该职责的预算显示。后端返回了 token 与 cost 才显示对应项；
 *  没有单价 / 没有 usage 时不估算金额。 */
export function usageText(usage, limits) {
  if (usage == null) return '';
  if (typeof usage !== 'object') return str(usage);
  const calls = num(usage.calls);
  const chars = num(usage.input_chars);
  const promptTokens = num(usage.prompt_tokens);
  const completionTokens = num(usage.completion_tokens);
  const cost = num(usage.cost);
  if (calls == null && chars == null && promptTokens == null && completionTokens == null && usage.cost == null) return '';
  const maxCalls = num(limits && limits.max_model_calls);
  const maxChars = num(limits && limits.max_model_input_chars);
  const ratio = (used, max) => (max == null ? `${used}` : `${used}/${max}`);
  const parts = [];
  if (calls != null) parts.push(`模型调用 ${ratio(calls, maxCalls)} 次`);
  if (chars != null) parts.push(`模型输入 ${ratio(chars, maxChars)} 字符`);
  if (promptTokens != null || completionTokens != null) {
    parts.push(`token 入 ${promptTokens ?? 0} / 出 ${completionTokens ?? 0}`);
  }
  if (usage.cost != null) {
    const costText = cost == null ? str(usage.cost) : `¥${cost.toFixed(4)}`;
    const maxCents = num(limits && limits.max_cost_cents);
    parts.push(`费用 ${costText}${maxCents != null ? ` / 上限 ¥${(maxCents / 100).toFixed(2)}` : ''}`);
  }
  return parts.join(' · ');
}

export function splitLines(text) {
  return String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
}

/**
 * 前后缀裁剪 + 变更块展示；不做逐字符 LCS（大文件下代价高且无必要）。
 * rows: {type: 'ctx'|'add'|'del', text}
 */
export function lineDiff(before, after) {
  const b = before == null ? [] : splitLines(before);
  const a = after == null ? [] : splitLines(after);
  let start = 0;
  while (start < b.length && start < a.length && b[start] === a[start]) start += 1;
  let endB = b.length - 1;
  let endA = a.length - 1;
  while (endB >= start && endA >= start && b[endB] === a[endA]) {
    endB -= 1;
    endA -= 1;
  }

  const removed = Math.max(0, endB - start + 1);
  const added = Math.max(0, endA - start + 1);
  const rows = [];
  const context = 2;

  for (let i = Math.max(0, start - context); i < start; i += 1) rows.push({ type: 'ctx', text: b[i] });

  let emitted = 0;
  for (let i = start; i <= endB && emitted < MAX_DIFF_ROWS; i += 1) {
    rows.push({ type: 'del', text: b[i] });
    emitted += 1;
  }
  for (let i = start; i <= endA && emitted < MAX_DIFF_ROWS; i += 1) {
    rows.push({ type: 'add', text: a[i] });
    emitted += 1;
  }

  for (let i = endB + 1; i < Math.min(b.length, endB + 1 + context); i += 1) {
    rows.push({ type: 'ctx', text: b[i] });
  }

  return { rows, added, removed, truncated: removed + added > MAX_DIFF_ROWS };
}
