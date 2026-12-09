/* 搜索面板：操作符输入 + 高亮结果 + 点击/键盘跳转（P0-6）。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { $, showOverlay, hideOverlay } from './utils.js';

let overlayEl = null;
let inputEl = null;
let resultsEl = null;
let debouncedTimer = null;
let searchSeq = 0;

export function initSearch() {
  overlayEl = $('#overlay-search');
  inputEl = $('#search-input');
  resultsEl = $('#search-results');

  resultsEl.setAttribute('role', 'listbox');
  resultsEl.setAttribute('aria-label', '搜索结果');
  $('#btn-search').addEventListener('click', openSearch);
  overlayEl.addEventListener('mousedown', (e) => { if (e.target === overlayEl) closeSearch(); });
  inputEl.addEventListener('input', () => {
    clearTimeout(debouncedTimer);
    debouncedTimer = setTimeout(() => runSearch(inputEl.value), 180);
  });
  inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeSearch(); return; }
    if (e.key === 'Tab') { e.preventDefault(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); moveSelection(1); return; }
    if (e.key === 'ArrowUp') { e.preventDefault(); moveSelection(-1); return; }
    if (e.key === 'Enter') { e.preventDefault(); pickSelection(); }
  });
}

export function openSearch() {
  showOverlay(overlayEl);
  inputEl.value = '';
  resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">输入关键词开始搜索<br/>可用 path:目录 tag:标签 file:文件名 缩小范围</div>';
  inputEl.focus();
}

export function closeSearch() {
  hideOverlay(overlayEl);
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
    resultsEl.innerHTML = '';
    if (!data.hits.length) {
      resultsEl.innerHTML = `<div class="panel-empty panel-empty--center">无结果<br/><span>${data.total} 条 · ${data.elapsed_ms}ms</span></div>`;
      return;
    }
    const head = document.createElement('div');
    head.className = 'results-meta';
    head.innerHTML = `<span>共 ${data.total} 条</span><span class="results-meta__stat">${data.elapsed_ms}ms · ${data.mode === 'hybrid' ? '混合检索' : '全文检索'}</span>`;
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

function escapeText(text) {
  const div = document.createElement('div');
  div.textContent = String(text == null ? '' : text);
  return div.innerHTML;
}
