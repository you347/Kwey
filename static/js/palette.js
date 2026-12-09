/* 命令面板 Ctrl+P：命令注册表（按 id 去重/可注销）+ 模糊匹配 + 快捷键提示。 */

import { fuzzyScore, $, showOverlay, hideOverlay } from './utils.js';
import { isCommandVisible } from './extensions.js';

const registry = new Map();
let overlayEl = null;
let inputEl = null;
let resultsEl = null;
let filtered = [];
let selected = 0;

/** 注册命令：{id, title, hotkey?, run}。同 id 覆盖，避免动态命令重复累积。 */
export function registerCommand(cmd) {
  registry.set(cmd.id, cmd);
}

export function unregisterCommand(id) {
  return registry.delete(id);
}

/** 快捷键自定义后同步面板里的展示文本。 */
export function setHotkeyLabel(id, label) {
  const cmd = registry.get(id);
  if (cmd) cmd.hotkey = label;
}

export function initPalette() {
  overlayEl = $('#overlay-palette');
  inputEl = $('#palette-input');
  resultsEl = $('#palette-results');

  resultsEl.setAttribute('role', 'listbox');
  resultsEl.setAttribute('aria-label', '命令');
  overlayEl.addEventListener('mousedown', (e) => { if (e.target === overlayEl) closePalette(); });
  inputEl.addEventListener('input', () => render(inputEl.value));
  inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closePalette(); return; }
    if (e.key === 'Tab') { e.preventDefault(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    if (e.key === 'Enter') { e.preventDefault(); pick(); }
  });
}

export function openPalette() {
  showOverlay(overlayEl);
  inputEl.value = '';
  selected = 0;
  render('');
  inputEl.focus();
}

export function closePalette() {
  hideOverlay(overlayEl);
}

export function getCommands() {
  // Phase 4：扩展层入口按开关收起；核心命令（清单外）始终保留。
  return Array.from(registry.values()).filter((cmd) => isCommandVisible(cmd.id));
}

function render(query) {
  filtered = getCommands()
    .map((cmd) => ({ cmd, score: fuzzyScore(query, cmd.title) }))
    .filter((x) => x.score >= 0)
    .sort((a, b) => b.score - a.score)
    .map((x) => x.cmd);
  if (selected >= filtered.length) selected = 0;
  resultsEl.innerHTML = '';
  if (!filtered.length) {
    resultsEl.innerHTML = '<div class="panel-empty panel-empty--center">无匹配命令<br/>试试「新建」「搜索」「切换」</div>';
    return;
  }
  const head = document.createElement('div');
  head.className = 'results-meta';
  head.innerHTML = `<span>${filtered.length} 条命令</span><span class="results-meta__stat">↑↓ 选择 · Enter 执行</span>`;
  resultsEl.appendChild(head);
  filtered.forEach((cmd, i) => {
    const el = document.createElement('div');
    el.className = `result-item${i === selected ? ' result-item--active' : ''}`;
    el.setAttribute('role', 'option');
    el.setAttribute('aria-selected', i === selected ? 'true' : 'false');
    el.innerHTML = `
      <span class="result-item__title">${escapeText(cmd.title)}</span>
      ${cmd.hotkey ? `<span class="result-item__hotkey">${escapeText(cmd.hotkey)}</span>` : ''}`;
    el.addEventListener('click', () => { run(cmd); });
    resultsEl.appendChild(el);
  });
  const active = resultsEl.querySelector('.result-item--active');
  if (active) active.scrollIntoView({ block: 'nearest' });
}

function move(delta) {
  if (!filtered.length) return;
  selected = (selected + delta + filtered.length) % filtered.length;
  render(inputEl.value);
}

function pick() {
  const cmd = filtered[selected];
  if (cmd) run(cmd);
}

function run(cmd) {
  closePalette();
  try { cmd.run(); } catch (err) { console.error('[kwey] 命令执行失败', err); }
}

function escapeText(text) {
  const div = document.createElement('div');
  div.textContent = String(text == null ? '' : text);
  return div.innerHTML;
}
