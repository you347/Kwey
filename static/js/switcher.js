/* 快速切换器 Ctrl+O：最近笔记优先 + 模糊片段 → file: 检索 → 键盘导航（P0-8）。 */

import { api, reportError } from './api.js';
import { state, emit } from './state.js';
import { $, showOverlay, hideOverlay } from './utils.js';

let overlayEl = null;
let inputEl = null;
let resultsEl = null;
let items = [];
let selected = 0;
let debouncedTimer = null;
let querySeq = 0;

export function initSwitcher() {
  overlayEl = $('#overlay-switcher');
  inputEl = $('#switcher-input');
  resultsEl = $('#switcher-results');

  resultsEl.setAttribute('role', 'listbox');
  resultsEl.setAttribute('aria-label', '笔记');
  overlayEl.addEventListener('mousedown', (e) => { if (e.target === overlayEl) closeSwitcher(); });
  inputEl.addEventListener('input', () => {
    clearTimeout(debouncedTimer);
    debouncedTimer = setTimeout(() => query(inputEl.value), 150);
  });
  inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeSwitcher(); return; }
    if (e.key === 'Tab') { e.preventDefault(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    if (e.key === 'Enter') { e.preventDefault(); pick(); }
  });
}

export function openSwitcher() {
  showOverlay(overlayEl);
  inputEl.value = '';
  items = [];
  selected = 0;
  query('');
  inputEl.focus();
}

export function closeSwitcher() {
  hideOverlay(overlayEl);
}

/** 最近打开过的笔记路径 → 排序权重；未出现过的排在后面。 */
function recentRank() {
  const recent = (state.settings && Array.isArray(state.settings.recent)) ? state.settings.recent : [];
  const map = new Map();
  recent.forEach((p, i) => map.set(String(p).replace(/\\/g, '/'), i));
  return map;
}

async function query(q) {
  const seq = ++querySeq;
  const text = (q || '').trim();
  resultsEl.innerHTML = '<div class="panel-loading"><span class="panel-loading__spinner"></span>读取笔记…</div>';
  try {
    const data = await api.get('/api/search', { q: text ? `file:${text}` : '', limit: 30 });
    if (seq !== querySeq) return;
    items = data.hits;
    if (!text) {
      const rank = recentRank();
      items = items.slice().sort((a, b) => {
        const ra = rank.has(a.path) ? rank.get(a.path) : Number.MAX_SAFE_INTEGER;
        const rb = rank.has(b.path) ? rank.get(b.path) : Number.MAX_SAFE_INTEGER;
        return ra - rb;
      });
    }
    selected = 0;
    render(text);
  } catch (err) {
    if (seq === querySeq) {
      resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">读取失败<br/>请稍后重试</div>';
      reportError(err);
    }
  }
}

function highlight(text, q) {
  const raw = String(text == null ? '' : text);
  if (!q) return escapeText(raw);
  const idx = raw.toLowerCase().indexOf(q.toLowerCase());
  if (idx === -1) return escapeText(raw);
  return `${escapeText(raw.slice(0, idx))}<mark>${escapeText(raw.slice(idx, idx + q.length))}</mark>${escapeText(raw.slice(idx + q.length))}`;
}

function render(q = '') {
  resultsEl.innerHTML = '';
  if (!items.length) {
    resultsEl.innerHTML = q
      ? '<div class="panel-empty panel-empty--center">无匹配笔记<br/>换个关键词，或按 Esc 关闭</div>'
      : '<div class="panel-empty panel-empty--center">还没有可切换的笔记</div>';
    return;
  }
  const head = document.createElement('div');
  head.className = 'results-meta';
  head.innerHTML = `<span>${q ? '匹配笔记' : '最近编辑'}</span><span class="results-meta__stat">${items.length} 篇</span>`;
  resultsEl.appendChild(head);
  items.forEach((hit, i) => {
    const el = document.createElement('div');
    el.className = `result-item${i === selected ? ' result-item--active' : ''}`;
    el.dataset.path = hit.path;
    el.setAttribute('role', 'option');
    el.setAttribute('aria-selected', i === selected ? 'true' : 'false');
    el.innerHTML = `
      <span class="result-item__title">${highlight(hit.title, q)}</span>
      <span class="result-item__path">${escapeText(hit.path)}</span>`;
    el.addEventListener('click', () => { emit('open-note', hit.path); closeSwitcher(); });
    resultsEl.appendChild(el);
  });
  const active = resultsEl.querySelector('.result-item--active');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

function move(delta) {
  if (!items.length) return;
  selected = (selected + delta + items.length) % items.length;
  render((inputEl ? inputEl.value : '').trim());
}

function pick() {
  const hit = items[selected];
  if (hit) { emit('open-note', hit.path); closeSwitcher(); }
}

function escapeText(text) {
  const div = document.createElement('div');
  div.textContent = String(text == null ? '' : text);
  return div.innerHTML;
}
