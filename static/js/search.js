/* 搜索面板：操作符输入 + 高亮结果 + 点击/键盘跳转（P0-6）。 */

import { api, reportError } from './api.js';
import { emit, state } from './state.js';
import { aiChip } from './ai-chip.js';
import { getSearchPref, isVectorAvailable, refreshVectorStatus, setSearchPref, vectorBackend } from './searchmode.js';
import { openSettings } from './settings/index.js';
import { trackUsage } from './usage.js';
import { $, showOverlay, hideOverlay } from './utils.js';

let overlayEl = null;
let inputEl = null;
let resultsEl = null;
let debouncedTimer = null;
let searchSeq = 0;
let modeButtons = { auto: null, fts: null };
let setupBtn = null;
let apiChip = null;
let searchTrackTimer = null;
let pendingSearchMeta = null;

export function initSearch() {
  overlayEl = $('#overlay-search');
  inputEl = $('#search-input');
  resultsEl = $('#search-results');

  resultsEl.setAttribute('role', 'listbox');
  resultsEl.setAttribute('aria-label', '搜索结果');
  $('#btn-search').addEventListener('click', openSearch);
  overlayEl.addEventListener('mousedown', (e) => { if (e.target === overlayEl) closeSearch(); });
  buildModeSwitch();
  inputEl.addEventListener('input', () => {
    clearTimeout(debouncedTimer);
    debouncedTimer = setTimeout(() => runSearch(inputEl.value), 180);
  });
  // Alt+M 在「混合检索 / 全文检索」之间切换。输入框截获了 Tab，键盘用户靠它到达这个开关；
  // 监听整个浮层，焦点停在开关按钮上时同样有效。
  overlayEl.addEventListener('keydown', (e) => {
    if (!e.altKey || (e.key !== 'm' && e.key !== 'M')) return;
    e.preventDefault();
    setSearchPref(getSearchPref() === 'fts' ? 'auto' : 'fts');
    syncModeSwitch();
    inputEl.focus();
    runSearch(inputEl.value);
  });
  inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeSearch(); return; }
    if (e.key === 'Tab') { e.preventDefault(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); moveSelection(1); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); moveSelection(-1); return; }
    if (e.key === 'Enter') { e.preventDefault(); pickSelection(); }
  });
}

/** 检索方式开关：输入框下方的一组分段按钮。元素全部用 DOM 接口创建。 */
function buildModeSwitch() {
  const row = document.createElement('div');
  row.className = 'mode-switch search-modes';
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', '检索方式');
  const make = (label, value, title) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn--mini';
    btn.textContent = label;
    btn.title = title;
    btn.setAttribute('aria-pressed', 'false');
    btn.addEventListener('click', () => {
      setSearchPref(value);
      syncModeSwitch();
      inputEl.focus();   // 切换后可以继续输入，方向键与回车仍然作用于结果列表
      runSearch(inputEl.value);
    });
    row.appendChild(btn);
    return btn;
  };
  modeButtons.auto = make('混合检索', 'auto', '全文 + 向量 + 链接图融合排序；向量检索不可用时自动退回全文检索（Alt+M 切换）');
  modeButtons.fts = make('全文检索', 'fts', '只按关键词检索（Alt+M 切换）');
  setupBtn = document.createElement('button');
  setupBtn.type = 'button';
  setupBtn.className = 'btn btn--mini btn--ghost search-modes__setup';
  setupBtn.textContent = '启用语义检索';
  setupBtn.title = '在设置的「检索与向量」里开启向量检索后，搜索会同时按语义匹配';
  setupBtn.addEventListener('click', () => {
    closeSearch();
    openSettings({ group: 'search' });
  });
  row.appendChild(setupBtn);
  resultsEl.before(row);
  syncModeSwitch();
}

/** 按当前选择与向量检索状态刷新开关：不可用时「混合检索」禁用，并给出启用入口。 */
function syncModeSwitch() {
  const pref = getSearchPref();
  const ready = isVectorAvailable();
  const hybridOn = pref === 'hybrid' || (pref === 'auto' && ready);
  modeButtons.auto.classList.toggle('btn--active', hybridOn);
  modeButtons.auto.setAttribute('aria-pressed', String(hybridOn));
  modeButtons.fts.classList.toggle('btn--active', !hybridOn);
  modeButtons.fts.setAttribute('aria-pressed', String(!hybridOn));
  modeButtons.auto.disabled = !ready && pref !== 'hybrid';
  setupBtn.hidden = ready;
  // 嵌入来源是 API 时，混合检索会请求外部嵌入模型：在开关旁标明「会调用模型」。
  // 只在确实会请求时才放入标识（与 ai-chip.js 的做法一致），其余情况不留隐藏元素。
  const vector = (state.settings && state.settings.vector) || {};
  const apiEmbedding = vectorBackend() === 'api'
    || (vector.embedder === 'api' && Boolean(String(vector.api_model || '').trim()));
  const showChip = hybridOn && apiEmbedding;
  if (showChip && !apiChip) {
    apiChip = aiChip('嵌入来源是 API：混合检索会把搜索词发给已配置的模型服务生成向量，可能产生费用');
    modeButtons.auto.parentElement.appendChild(apiChip);
  } else if (!showChip && apiChip) {
    apiChip.remove();
    apiChip = null;
  }
}

export function openSearch() {
  showOverlay(overlayEl);
  inputEl.value = '';
  resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">输入关键词开始搜索<br/>可用 path:目录 tag:标签 file:文件名 缩小范围</div>';
  inputEl.focus();
  refreshVectorStatus().then(syncModeSwitch);
}

export function closeSearch() {
  hideOverlay(overlayEl);
}

/* 使用指标：结果停稳约 0.9s 记为一次搜索（避免把输入中的每个前缀都算一次）；
 * 点开结果时立刻落一次 search 再记 search_open，供「搜索后 30s 内打开率」配对。 */
function queueSearchTrack(meta) {
  if (searchTrackTimer) clearTimeout(searchTrackTimer);
  pendingSearchMeta = meta;
  searchTrackTimer = setTimeout(() => {
    searchTrackTimer = null;
    flushSearchTrack(false);
  }, 900);
}

function flushSearchTrack(open) {
  if (searchTrackTimer) { clearTimeout(searchTrackTimer); searchTrackTimer = null; }
  if (pendingSearchMeta) {
    trackUsage('search', pendingSearchMeta);
    pendingSearchMeta = null;
  }
  if (open) trackUsage('search_open');
}

function items() { return [...resultsEl.querySelectorAll('.result-item')]; }

function moveSelection(delta) {
  const list = items();
  if (!list.length) return;
  const idx = list.findIndex((el) => el.classList.contains('result-item--active'));
  const next = (Math.max(idx, 0) + delta + list.length) % list.length;
  list.forEach((el, i) => {
    el.classList.toggle('result-item--active', i === next);
    el.setAttribute('aria-selected', i === next ? 'true' : 'false');
  });
  list[next].scrollIntoView({ block: 'nearest' });
}

function pickSelection() {
  const el = resultsEl.querySelector('.result-item--active') || resultsEl.querySelector('.result-item');
  if (el && el.dataset.path) {
    flushSearchTrack(true);
    emit(el.dataset.kind === 'attachment' ? 'open-file' : 'open-note', el.dataset.path);
    closeSearch();
  }
}

async function runSearch(q) {
  const seq = ++searchSeq;
  if (!q.trim()) {
    resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">输入关键词开始搜索</div>';
    return;
  }
  resultsEl.innerHTML = '<div class="panel-loading"><span class="panel-loading__spinner"></span>搜索中…</div>';
  try {
    const data = await api.get('/api/search', { q, limit: 50 });
    if (seq !== searchSeq) return;   // 丢弃过期响应（快速输入时避免结果倒序）
    queueSearchTrack({ mode: data.mode === 'hybrid' ? 'hybrid' : 'fts', hits: data.hits.length, total: data.total || 0 });
    resultsEl.innerHTML = '';
    if (!data.hits.length) {
      resultsEl.innerHTML = `<div class="panel-empty panel-empty--center">无结果<br/><span>${data.total} 条 · ${data.elapsed_ms}ms</span></div>`;
      return;
    }
    const head = document.createElement('div');
    head.className = 'results-meta';
    const count = document.createElement('span');
    count.textContent = `共 ${data.total} 条`;
    const stat = document.createElement('span');
    stat.className = 'results-meta__stat';
    stat.textContent = `${data.elapsed_ms}ms · ${modeLabel(data)}`;
    head.append(count, stat);
    resultsEl.appendChild(head);
    data.hits.forEach((hit, i) => {
      const isAttachment = hit.kind === 'attachment';
      const el = document.createElement('div');
      el.className = `result-item${i === 0 ? ' result-item--active' : ''}`;
      el.dataset.path = hit.path;
      el.dataset.kind = isAttachment ? 'attachment' : 'note';
      el.setAttribute('role', 'option');
      el.setAttribute('aria-selected', i === 0 ? 'true' : 'false');
      const badge = isAttachment ? '<small class="result-item__badge">附件</small>' : '';
      const tags = hit.tags.map((t) => `<small class="result-item__tag">#${escapeText(t)}</small>`).join('');
      // snippet 由服务端转义 + <mark> 高亮，此处可直接插入
      el.innerHTML = `
        <span class="result-item__title">${escapeText(hit.title)}${badge}${tags}</span>
        <span class="result-item__path">${escapeText(hit.path)}</span>
        ${hit.snippet ? `<span class="result-item__snippet">${hit.snippet}</span>` : ''}`;
      el.addEventListener('click', () => {
        flushSearchTrack(true);
        emit(isAttachment ? 'open-file' : 'open-note', hit.path);
        closeSearch();
      });
      resultsEl.appendChild(el);
    });
  } catch (err) {
    if (seq === searchSeq) {
      resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">搜索失败<br/>请稍后重试</div>';
    }
    reportError(err);
  }
}

function modeLabel(data) {
  if (data.mode !== 'hybrid') return '全文检索';
  // 请求了混合检索但向量后端不可用时，后端的结果与纯全文检索一致
  if (data.vector && data.vector.available === false) return '全文检索（语义检索不可用）';
  return '混合检索';
}

function escapeText(text) {
  const div = document.createElement('div');
  div.textContent = String(text == null ? '' : text);
  return div.innerHTML;
}
