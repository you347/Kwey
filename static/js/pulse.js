/* 知识脉冲：空态驾驶舱。今日字数 / 连续天数 / 孤儿 / 断链 四统计块（数字滚动到最新值）+ Agent 最近活动，
   以及统计块下方的图表：近 12 周的逐日热力图与迷你趋势线（GET /api/pulse 的 data.daily，
   接口没有这个字段时整块不显示）、已连接 / 孤儿笔记占比圆环。
   图表部分全部用 createElement / SVG 命名空间创建，不经过 innerHTML。
   孤儿/断链明细点击时懒加载 /api/graph/full 前端推导。 */

import { api, reportError } from './api.js';
import { on, emit } from './state.js';
import { $, escapeHtml, toast, debounce, basename, stripMd } from './utils.js';
import * as templates from './templates.js';

const ACTION_LABEL = {
  create: '新建', update: '更新', delete: '删除', link: '加链', tags: '改标签',
  append: '追加', move: '移动', rename: '重命名', mkdir: '建目录', rmdir: '删目录',
  restore: '恢复', rollback: '回滚', organize: '整理', purge: '清除',
};

let initialized = false;
let rootEl = null;
let overlayEl = null;
let listEl = null;
let listTitleEl = null;
let loading = false;
let lastData = null;

const SVG_NS = 'http://www.w3.org/2000/svg';
const COUNT_MS = 600;    // 统计数字滚动的时长
const HEAT_WEEKS = 12;   // 热力图显示的周数
const HEAT_CELL = 10;    // 热力图格子边长（px）
const HEAT_GAP = 2;      // 热力图格子间距（px）
const RING_SIZE = 48;    // 双链连接圆环的直径（px）
const RING_RADIUS = 19;  // 圆环半径（px）
const HEAT_COLORS = [    // 当天写作量从无到多的五档
  'color-mix(in srgb, var(--text) 8%, transparent)',
  'color-mix(in srgb, var(--accent) 30%, transparent)',
  'color-mix(in srgb, var(--accent) 55%, transparent)',
  'color-mix(in srgb, var(--accent) 80%, transparent)',
  'var(--accent)',
];
const shownValues = {};  // 各统计块当前显示的数字：再次渲染时从这里滚到新值

const prefersReduced = () =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function makeSvg(tag, attrs, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const key of Object.keys(attrs)) node.setAttribute(key, attrs[key]);
  if (parent) parent.appendChild(node);
  return node;
}

export function initPulse() {
  if (initialized) return;
  initialized = true;
  rootEl = $('#pulse');
  overlayEl = $('#overlay-pulse');
  listEl = $('#pulse-list');
  listTitleEl = $('#pulse-list-title');

  if (rootEl) rootEl.addEventListener('click', onRootClick);

  if (overlayEl) {
    overlayEl.addEventListener('mousedown', (e) => {
      if (e.target === overlayEl) closeList();
    });
    const closeBtn = $('#btn-pulse-list-close');
    if (closeBtn) closeBtn.addEventListener('click', closeList);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !overlayEl.classList.contains('hidden')) closeList();
    });
  }

  const wsRefresh = debounce(() => refreshPulse(), 800);
  for (const ev of ['ws:created', 'ws:updated', 'ws:deleted', 'ws:moved', 'ws:links_changed']) {
    on(ev, wsRefresh);
  }
}

/** 空态可见时拉取并渲染脉冲数据；失败不阻塞空态其余部分。 */
export async function refreshPulse() {
  if (!rootEl) return;
  const empty = $('#empty-state');
  if (empty && empty.classList.contains('hidden')) return;
  if (loading) return;
  loading = true;
  if (!lastData) renderSkeleton();
  try {
    const data = await api.get('/api/pulse');
    lastData = data;
    render(data);
  } catch (err) {
    if (!lastData) renderError(err);
    // 已有旧数据时静默保留，避免 WS 抖动清空驾驶舱
  } finally {
    loading = false;
  }
}

/* ------------------------------------------------------------------ 渲染 */

function renderSkeleton() {
  rootEl.innerHTML = `
    <div class="pulse__tiles">
      ${'<div class="pulse-tile pulse-tile--skeleton"><span class="pulse-tile__num"></span><span class="pulse-tile__label"></span></div>'.repeat(4)}
    </div>`;
}

function renderError(err) {
  rootEl.innerHTML = `
    <div class="pulse__error">
      <span>知识脉冲加载失败：${escapeHtml(err.message || String(err))}</span>
      <button type="button" class="btn btn--mini" data-act="retry">重试</button>
    </div>`;
}

function render(d) {
  const tiles = [
    { act: 'today', num: d.today_words, label: '今日字数', cls: ' pulse-tile--accent', tip: d.today_notes && d.today_notes.length ? '打开今日最新笔记' : '今天还没有笔记' },
    { act: 'daily', num: d.streak_days, label: '连续天数', cls: '', tip: '打开/创建每日笔记' },
    { act: 'orphan', num: d.orphan_count, label: '孤儿笔记', cls: '', tip: '无任何双链的笔记，点击查看明细' },
    { act: 'broken', num: d.broken_count, label: '断链', cls: d.broken_count > 0 ? ' pulse-tile--broken' : '', tip: '指向不存在目标的链接，点击查看明细' },
  ];
  const tilesHtml = tiles.map((t) => `
    <button type="button" class="pulse-tile${t.cls}" data-act="${t.act}" title="${escapeHtml(t.tip)}">
      <span class="pulse-tile__num">${Number(t.num) || 0}</span>
      <span class="pulse-tile__label">${t.label}</span>
    </button>`).join('');

  const agents = (Array.isArray(d.agent_recent) ? d.agent_recent : []).slice(0, 3);
  const agentHtml = agents.length ? `
    <div class="pulse__agent">
      <div class="pulse__agent-title">Agent 最近活动</div>
      ${agents.map((a) => `
        <div class="pulse__agent-item" data-path="${escapeHtml(a.path || '')}" title="${escapeHtml(a.path || '')}">
          <span class="pulse__agent-name">${escapeHtml(a.name || a.role || 'agent')}</span>
          <span class="pulse__agent-action">${escapeHtml(ACTION_LABEL[a.action] || a.action || '')}</span>
          <span class="pulse__agent-path">${escapeHtml(stripMd(basename(a.path || '')))}</span>
          <span class="pulse__agent-time">${relTime(a.ts)}</span>
        </div>`).join('')}
    </div>` : '';

  rootEl.innerHTML = `
    <div class="pulse__head">
      <span class="pulse__head-title">知识脉冲</span>
      <span class="pulse__head-count">共 ${Number(d.note_count) || 0} 篇</span>
    </div>
    <div class="pulse__tiles">${tilesHtml}</div>
    ${agentHtml}`;

  countTiles(tiles);
  mountInsights(d);
}

/** 四个统计数字滚动到最新值；减少动效或数值没有变化时直接显示最终值。 */
function countTiles(tiles) {
  const nums = rootEl.querySelectorAll('.pulse-tile__num');
  tiles.forEach((t, i) => {
    const el = nums[i];
    if (!el) return;
    const to = Number(t.num) || 0;
    const seen = Object.prototype.hasOwnProperty.call(shownValues, t.act);
    const from = seen ? shownValues[t.act] : 0;
    shownValues[t.act] = to;
    // 数字滚动过程中读屏不应读出中间值：固定的无障碍名称跟随最终值
    const tile = el.closest('.pulse-tile');
    if (tile) tile.setAttribute('aria-label', `${t.label} ${to}`);
    if (prefersReduced() || from === to) {
      el.textContent = String(to);
      return;
    }
    el.textContent = String(from); // 滚动从起点开始，不先闪一下最终值
    const start = performance.now();
    const frame = (now) => {
      if (!el.isConnected) return; // 统计区已被重新渲染
      const p = Math.min(1, Math.max(0, (now - start) / COUNT_MS)); // 第一帧的时间戳可能早于起始时刻
      el.textContent = String(Math.round(from + (to - from) * (1 - (1 - p) ** 3)));
      if (p < 1) requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  });
}

/** 统计块下方的一张图表卡片：写作活动（接口没有 daily 时这部分不显示）与双链连接占比圆环。 */
function mountInsights(d) {
  const tilesBox = rootEl.querySelector('.pulse__tiles');
  if (!tilesBox) return;
  const row = make('div', 'pulse__insights');
  const card = make('div', 'pulse-card');
  const daily = normalizeDaily(d.daily);
  if (daily) {
    const total = daily.reduce((sum, x) => sum + x.words, 0);
    const head = make('div', 'pulse-card__head');
    head.append(
      make('span', 'pulse-card__title', `最近 ${HEAT_WEEKS} 周`),
      // 不写「日均」：按 84 天平均，写得少的时候会显示成「日均 0 字」
      make('span', 'pulse-card__meta', total ? `共 ${total} 字 · ${daily.filter((x) => x.words > 0).length} 天有写作` : '这段时间还没有写作记录'),
    );
    const chart = make('div', 'pulse-chart-row');
    chart.appendChild(buildHeatmap(daily));
    // 这段时间一个字都没写时没有可画的趋势线，只留热力图
    const trend = buildTrend(daily);
    if (trend) chart.appendChild(trend);
    card.append(head, chart);
  }
  const body = card.querySelector('.pulse-chart-row');
  (body || card).appendChild(buildLinkRing(d));
  row.appendChild(card);
  tilesBox.after(row);
}

/** 逐日写作量：只保留最近 12 周，字数不是正数的按 0 计。 */
function normalizeDaily(raw) {
  if (!Array.isArray(raw) || !raw.length) return null;
  return raw.slice(-HEAT_WEEKS * 7).map((item) => {
    const words = Number(item && item.words);
    return {
      date: item && typeof item.date === 'string' ? item.date : '',
      words: Number.isFinite(words) && words > 0 ? Math.floor(words) : 0,
    };
  });
}

/** 逐日热力图：一列一周、一行一个星期几（周一在最上），深浅表示当天字数相对最高日的比例。 */
function buildHeatmap(days) {
  const step = HEAT_CELL + HEAT_GAP;
  const svg = makeSvg('svg', {
    class: 'pulse-heat',
    width: HEAT_WEEKS * step - HEAT_GAP,
    height: 7 * step - HEAT_GAP,
    role: 'img',
    'aria-label': `最近 ${HEAT_WEEKS} 周每天的写作量`,
  });
  const max = days.reduce((m, x) => Math.max(m, x.words), 0);
  // 从最后一天往前排：先定位它在最后一列的哪一行（周日的 getDay() 是 0）
  const lastDate = new Date(`${days[days.length - 1].date}T00:00:00`);
  let col = HEAT_WEEKS - 1;
  let row = Number.isNaN(lastDate.getTime()) ? 6 : (lastDate.getDay() + 6) % 7;
  for (let i = days.length - 1; i >= 0; i -= 1) {
    const { date, words } = days[i];
    const level = words > 0 && max > 0 ? Math.max(1, Math.ceil((words / max) * 4)) : 0;
    const rect = makeSvg('rect', { x: col * step, y: row * step, width: HEAT_CELL, height: HEAT_CELL, rx: 2 }, svg);
    rect.style.fill = HEAT_COLORS[level];
    makeSvg('title', {}, rect).textContent = `${date} · ${words} 字`;
    row -= 1;
    if (row < 0) {
      row = 6;
      col -= 1;
    }
  }
  return svg;
}

/** 迷你趋势线（与热力图等高）：细线是逐日字数，粗线是 7 日均值。 */
function buildTrend(days) {
  const W = 300;
  const H = 7 * (HEAT_CELL + HEAT_GAP) - HEAT_GAP;
  const values = days.map((x) => x.words);
  const max = Math.max(...values);
  if (!max) return null;
  const avg = values.map((_, i) => {
    const window = values.slice(Math.max(0, i - 6), i + 1);
    return window.reduce((sum, v) => sum + v, 0) / window.length;
  });
  const points = (list) => list
    .map((v, i) => `${((i / Math.max(1, list.length - 1)) * W).toFixed(1)},${(H - 1 - (v / max) * (H - 2)).toFixed(1)}`)
    .join(' ');
  const svg = makeSvg('svg', {
    class: 'pulse-trend', viewBox: `0 0 ${W} ${H}`, width: '100%', height: H,
    preserveAspectRatio: 'none', role: 'img', 'aria-label': `逐日字数与 7 日均值，最高的一天 ${max} 字`,
  });
  makeSvg('polygon', { class: 'pulse-trend__area', points: `${points(avg)} ${W},${H} 0,${H}` }, svg);
  makeSvg('polyline', { class: 'pulse-trend__daily', points: points(values) }, svg);
  makeSvg('polyline', { class: 'pulse-trend__avg', points: points(avg) }, svg);
  return svg;
}

/** 已连接 / 孤儿笔记占比圆环（圆环加图例）；点击打开孤儿笔记明细。 */
function buildLinkRing(d) {
  const notes = Number(d.note_count) || 0;
  const orphans = Math.max(0, Math.min(Number(d.orphan_count) || 0, notes));
  const linked = notes - orphans;
  const size = RING_SIZE;
  const circumference = 2 * Math.PI * RING_RADIUS;

  const box = make('button', 'pulse-link');
  box.type = 'button';
  box.dataset.act = 'orphan';
  box.title = '已连接：至少有一条双链（出链或反链）的笔记；点击查看孤儿笔记明细';

  const ring = make('span', 'pulse-ring');
  const svg = makeSvg('svg', { viewBox: `0 0 ${size} ${size}`, role: 'img', 'aria-label': `已连接 ${linked} 篇，孤儿 ${orphans} 篇` }, ring);
  makeSvg('circle', { class: 'pulse-ring__track', cx: size / 2, cy: size / 2, r: RING_RADIUS }, svg);
  // 两段弧首尾相接：第二段用偏移量接到第一段之后
  const linkedLen = notes ? (linked / notes) * circumference : 0;
  const orphanLen = notes ? (orphans / notes) * circumference : 0;
  const centre = `rotate(-90 ${size / 2} ${size / 2})`;
  makeSvg('circle', {
    class: 'pulse-ring__value', cx: size / 2, cy: size / 2, r: RING_RADIUS,
    'stroke-dasharray': `${linkedLen.toFixed(2)} ${circumference.toFixed(2)}`, transform: centre,
  }, svg);
  makeSvg('circle', {
    class: 'pulse-ring__orphan', cx: size / 2, cy: size / 2, r: RING_RADIUS,
    'stroke-dasharray': `${orphanLen.toFixed(2)} ${circumference.toFixed(2)}`,
    'stroke-dashoffset': (-linkedLen).toFixed(2), transform: centre,
  }, svg);
  ring.appendChild(make('span', 'pulse-ring__center', notes ? `${Math.round((linked / notes) * 100)}%` : '—'));

  const legend = make('span', 'pulse-legend');
  for (const [color, text] of [['var(--accent)', `已连接 ${linked} 篇`], ['var(--text-dim)', `孤儿 ${orphans} 篇`]]) {
    const line = make('span');
    const dot = make('i', 'pulse-legend__dot');
    dot.style.background = color;
    line.append(dot, document.createTextNode(text));
    legend.appendChild(line);
  }
  box.append(ring, legend);
  return box;
}

function relTime(ts) {
  const t = Number(ts);
  if (!Number.isFinite(t) || t <= 0) return '';
  const diff = Math.max(0, Date.now() / 1000 - t);
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

/* ------------------------------------------------------------------ 交互 */

function onRootClick(e) {
  const agentItem = e.target.closest('.pulse__agent-item');
  if (agentItem && rootEl.contains(agentItem)) {
    const p = agentItem.dataset.path;
    if (p) emit('open-note', p);
    return;
  }
  const btn = e.target.closest('[data-act]');
  if (!btn || !rootEl.contains(btn)) return;
  const act = btn.dataset.act;
  if (act === 'retry') { refreshPulse(); return; }
  if (act === 'today') {
    const path = lastData && lastData.today_notes && lastData.today_notes[0];
    if (path) emit('open-note', path);
    else toast('今天还没有笔记，先写一篇吧');
    return;
  }
  if (act === 'daily') {
    templates.openDailyNote().catch(reportError);
    return;
  }
  if (act === 'orphan' || act === 'broken') openList(act);
}

/** 孤儿/断链明细浮层：懒加载全库图谱，前端推导名单（与 /api/pulse 口径一致）。 */
async function openList(kind) {
  if (!overlayEl || !listEl) return;
  overlayEl.classList.remove('hidden');
  if (listTitleEl) listTitleEl.textContent = kind === 'orphan' ? '孤儿笔记' : '断链明细';
  listEl.innerHTML = '<div class="panel-empty">加载中…</div>';
  try {
    const data = await api.get('/api/graph/full');
    const items = kind === 'orphan' ? orphanItems(data) : brokenItems(data);
    renderList(kind, items);
  } catch (err) {
    listEl.innerHTML = '';
    const box = document.createElement('div');
    box.className = 'panel-empty';
    box.textContent = `加载失败：${err.message || err}`;
    listEl.appendChild(box);
  }
}

function orphanItems(data) {
  const linked = new Set();
  for (const edge of (data.edges || [])) {
    linked.add(edge.source);
    linked.add(edge.target);
  }
  return (data.nodes || [])
    .filter((n) => !linked.has(n.path))
    .map((n) => ({ path: n.path, title: n.title || n.path, sub: n.path }));
}

function brokenItems(data) {
  return (data.unresolved || []).map((u) => ({
    path: u.source,
    title: `${stripMd(basename(u.source))} → ${u.target}`,
    sub: u.source,
  }));
}

function renderList(kind, items) {
  listEl.innerHTML = '';
  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'panel-empty';
    empty.textContent = kind === 'orphan' ? '没有孤儿笔记，双链覆盖良好' : '没有断链';
    listEl.appendChild(empty);
    return;
  }
  for (const item of items) {
    const row = document.createElement('div');
    row.className = 'result-item';
    row.title = item.sub;
    row.innerHTML = `
      <span class="result-item__title">${escapeHtml(item.title)}</span>
      <span class="result-item__path">${escapeHtml(item.sub)}</span>`;
    row.addEventListener('click', () => {
      closeList();
      emit('open-note', item.path);
    });
    listEl.appendChild(row);
  }
}

function closeList() {
  if (overlayEl) overlayEl.classList.add('hidden');
}