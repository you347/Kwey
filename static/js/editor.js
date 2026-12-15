/* 编辑器：CodeMirror 6 为主（vendored IIFE），设置 editor_engine=cm5 可回退 CM5；
 * 任一 vendor 加载失败自动降级增强 textarea。
 * 另提供光标状态、行跳转与 [[双链]] 行内补全（Obsidian 式轻提示）。
 * P1-19 起支持多实例：createEditor(container, onInput) 每容器一个独立实例；
 * 模块级同名导出为「主编辑区」兼容层，app.js 等现有调用零改动。 */

import { api } from './api.js';
import { state } from './state.js';
import { shortestDisambiguatingPath } from './link-hint.js';

const VENDOR = '/static/vendor/codemirror/';
const MODE_SCRIPTS = [
  'mode/xml/xml.min.js',
  'mode/javascript/javascript.min.js',
  'mode/css/css.min.js',
  'mode/clike/clike.min.js',
  'mode/htmlmixed/htmlmixed.min.js',
  'mode/markdown/markdown.min.js',
  'addon/edit/closebrackets.min.js',
  'addon/selection/active-line.min.js',
];

/* ------------------------------------------------------------------ 加载 */
function loadScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error(`加载失败: ${src}`));
    document.head.appendChild(s);
  });
}

let vendorPromise = null;
/** vendored CM 全应用只加载一次，多实例共享。 */
function loadVendor() {
  if (!vendorPromise) {
    vendorPromise = (async () => {
      try {
        await loadScript(VENDOR + 'codemirror.min.js');
        for (const rel of MODE_SCRIPTS) await loadScript(VENDOR + rel);
        window.KweyVendorOK = true;
      } catch {
        window.KweyVendorOK = false;
      }
      return Boolean(window.KweyVendorOK && window.CodeMirror);
    })();
  }
  return vendorPromise;
}

/* ------------------------------------------------------------------ CM6 vendor */
const CM6_VENDOR = '/static/vendor/codemirror6/kwey-codemirror6.min.js';

let cm6Promise = null;
/** 加载 CM6 单文件 bundle（全应用一次）；失败返回 false，由调用方回退 CM5/textarea。 */
function loadCM6Vendor() {
  if (!cm6Promise) {
    cm6Promise = (async () => {
      try {
        if (!window.KweyCM6) await loadScript(CM6_VENDOR);
        const ok = Boolean(window.KweyCM6 && window.KweyCM6.EditorView);
        if (ok) window.KweyVendorOK = true;
        return ok;
      } catch {
        return false;
      }
    })();
  }
  return cm6Promise;
}

/** 引擎选择：settings.editor_engine = cm5 时走旧 CM5（兼容回退），默认 cm6。 */
function editorEnginePreference() {
  try {
    return state.settings && state.settings.editor_engine === 'cm5' ? 'cm5' : 'cm6';
  } catch {
    return 'cm6';
  }
}

/** CM6 语法高亮样式：颜色全部走主题 CSS 变量，与皮肤/明暗联动。 */
function buildCM6HighlightStyle(K) {
  const t = K.tags;
  const specs = [];
  const add = (tag, style) => { if (tag) specs.push({ tag, ...style }); };
  add(t.heading1, { color: 'var(--accent-fg)', fontWeight: '600' });
  add(t.heading2, { color: 'var(--accent-fg)', fontWeight: '600' });
  add([t.heading3, t.heading4, t.heading5, t.heading6], { color: 'var(--text)', fontWeight: '600' });
  add(t.heading, { color: 'var(--text)', fontWeight: '600' });
  add(t.strong, { fontWeight: '600' });
  add(t.emphasis, { fontStyle: 'italic' });
  add(t.strikethrough, { textDecoration: 'line-through', color: 'var(--text-dim)' });
  add(t.link, { color: 'var(--accent-2)' });
  add(t.url, { color: 'var(--accent-2)' });
  add(t.quote, { color: 'var(--tag)' });
  add(t.monospace, { color: 'var(--accent-fg)' });
  add(t.list, { color: 'var(--text)' });
  add(t.string, { color: 'var(--accent-2)' });
  add(t.keyword, { color: 'var(--tag)' });
  add(t.number, { color: 'var(--warning)' });
  add(t.comment, { color: 'var(--text-dim)', fontStyle: 'italic' });
  add(t.meta, { color: 'var(--text-dim)' });
  add(t.processingInstruction, { color: 'var(--text-dim)' });
  add(t.contentSeparator, { color: 'var(--border-strong)' });
  return K.HighlightStyle.define(specs);
}

/**
 * CodeMirror 6 实例：句柄 API 与 CM5 完全一致（getValue/setValue/focus/onCursor/
 * scrollToLine/insertText/enableLinkHints/refresh/preserveCursor/getCursor.history/
 * destroy/isCM），app.js / splitview.js 无需感知引擎差异。
 */
function createCM6Editor(container, ta, gutter, onInput) {
  const K = window.KweyCM6;
  const fallbackEl = ta.closest('.fallback-editor') || container;
  let view = null;
  let destroyed = false;
  let suppressInput = false;
  let hintsEnabled = false;
  const cursorHandlers = [];

  // [[ 双链 / #tag 补全提示（与 CM5 版交互一致）
  let hintEl = null;
  let hintItems = [];
  let hintIndex = 0;
  let hintStart = null;
  let hintTimer = null;
  let hintMode = 'link';
  let hintAllPaths = [];
  let tagNames = null;
  let tagLoading = null;

  function getValue() {
    return view ? view.state.doc.toString() : (ta.value || '');
  }

  function getCursor() {
    if (!view) return { line: 1, ch: 1 };
    const head = view.state.selection.main.head;
    const line = view.state.doc.lineAt(head);
    return { line: line.number, ch: head - line.from + 1 };
  }

  function getSelectionLength() {
    if (!view) return 0;
    const r = view.state.selection.main;
    return r.to - r.from;
  }

  function emitInput() {
    if (!suppressInput && !destroyed && onInput) onInput(getValue());
  }

  function notifyCursor() {
    if (destroyed) return;
    const cur = { ...getCursor(), selLen: getSelectionLength() };
    for (const cb of cursorHandlers) {
      try { cb(cur); } catch { /* 单个订阅异常不影响其它 */ }
    }
  }

  /* ---------------- 补全提示 ---------------- */
  function scheduleHints(run, wait) {
    clearTimeout(hintTimer);
    hintTimer = setTimeout(run, wait);
  }

  function clearHintDom() {
    clearTimeout(hintTimer);
    hintTimer = null;
    if (hintEl) { hintEl.remove(); hintEl = null; }
  }

  function hideHint() {
    clearHintDom();
    hintItems = [];
    hintStart = null;
    hintMode = 'link';
  }

  function detectHintNow() {
    if (!hintsEnabled || destroyed || !view) return;
    const head = view.state.selection.main.head;
    const line = view.state.doc.lineAt(head);
    const ch = head - line.from;
    const before = line.text.slice(0, ch);
    const link = /\[\[([^\]\n|]*)$/.exec(before);
    if (link) {
      hintMode = 'link';
      hintStart = head - link[0].length;
      const query = link[1];
      scheduleHints(() => fetchHints(query), 140);
      return;
    }
    const tag = /(?:^|[\s(（\[【])#([\w\u4e00-\u9fff-]*(?:\/[\w\u4e00-\u9fff-]*)*)$/u.exec(before);
    if (tag && tag[1]) {
      hintMode = 'tag';
      hintStart = head - tag[1].length - 1;
      const query = tag[1];
      scheduleHints(() => fetchTagHints(query), 80);
      return;
    }
    hideHint();
  }

  function showHint(items) {
    clearHintDom();
    if (!items.length || !view || destroyed) { hideHint(); return; }
    hintItems = items;
    hintIndex = 0;
    const head = view.state.selection.main.head;
    const coords = view.coordsAtPos(head);
    if (!coords) { hideHint(); return; }
    hintEl = document.createElement('div');
    hintEl.className = 'link-hint';
    hintEl.style.left = `${Math.min(coords.left + window.scrollX, window.innerWidth - 290)}px`;
    hintEl.style.top = `${coords.bottom + 4 + window.scrollY}px`;
    hintItems.forEach((item, i) => {
      const row = document.createElement('div');
      row.className = `link-hint__item${i === 0 ? ' link-hint__item--active' : ''}`;
      row.dataset.i = String(i);
      row.textContent = item.label || '';
      if (item.meta) {
        const meta = document.createElement('span');
        meta.className = 'panel-list__meta';
        meta.textContent = ` ${item.meta}`;
        row.appendChild(meta);
      }
      row.addEventListener('mousedown', (e) => {
        e.preventDefault();
        hintIndex = i;
        applyHint();
      });
      hintEl.appendChild(row);
    });
    document.body.appendChild(hintEl);
  }

  async function fetchHints(query) {
    try {
      const data = await api.get('/api/search', { q: query ? `file:${query}` : '', limit: 50 });
      if (hintMode !== 'link') return;
      const notes = (data.hits || []).filter((hit) => hit.kind !== 'attachment');
      hintAllPaths = notes.map((hit) => hit.path).filter(Boolean);
      const items = notes.slice(0, 8).map((hit) => {
        const label = shortestDisambiguatingPath(hit.path, hintAllPaths);
        return { label, meta: hit.path, insert: `[[${label}]]` };
      });
      showHint(items);
    } catch { hideHint(); }
  }

  function flattenTags(nodes, out = []) {
    for (const node of nodes || []) {
      if (!node || !node.name) continue;
      out.push(node.name);
      flattenTags(node.children, out);
    }
    return out;
  }

  async function fetchTagHints(query) {
    try {
      if (!tagNames) {
        if (!tagLoading) tagLoading = api.get('/api/graph/tags');
        tagNames = flattenTags(await tagLoading);
      }
      if (hintMode !== 'tag') return;
      const q = String(query || '').toLowerCase();
      const items = tagNames
        .filter((tag) => tag.toLowerCase().includes(q))
        .slice(0, 8)
        .map((tag) => ({ label: `#${tag}`, meta: '', insert: `#${tag} ` }));
      showHint(items);
    } catch {
      tagLoading = null;
      hideHint();
    }
  }

  function moveHint(delta) {
    if (!hintEl || !hintItems.length) return;
    hintIndex = (hintIndex + delta + hintItems.length) % hintItems.length;
    hintEl.querySelectorAll('.link-hint__item').forEach((el, i) => {
      el.classList.toggle('link-hint__item--active', i === hintIndex);
    });
  }

  function applyHint() {
    if (!hintEl || !view || hintStart == null) { hideHint(); return; }
    const hit = hintItems[hintIndex];
    const head = view.state.selection.main.head;
    if (!hit || head < hintStart) { hideHint(); return; }
    const from = hintStart;
    hideHint();
    view.dispatch({ changes: { from, to: head, insert: hit.insert }, selection: { anchor: from + hit.insert.length } });
    view.focus();
  }

  /* ---------------- 扩展装配 ---------------- */
  const updateListener = K.EditorView.updateListener.of((update) => {
    if (update.docChanged) {
      emitInput();
      if (hintsEnabled) detectHintNow();
    }
    if (update.selectionSet) {
      notifyCursor();
      if (hintsEnabled) detectHintNow();
    }
  });

  const keyHandlers = K.EditorView.domEventHandlers({
    keydown(event) {
      if (!hintEl) return false;
      if (event.key === 'ArrowDown') { event.preventDefault(); moveHint(1); return true; }
      if (event.key === 'ArrowUp') { event.preventDefault(); moveHint(-1); return true; }
      if (event.key === 'Enter') { event.preventDefault(); applyHint(); return true; }
      if (event.key === 'Escape') { event.preventDefault(); hideHint(); return false; }
      return false;
    },
  });

  const extensions = [
    K.lineNumbers(),
    K.highlightActiveLine(),
    K.highlightActiveLineGutter(),
    K.history(),
    K.drawSelection(),
    K.dropCursor(),
    K.bracketMatching(),
    K.closeBrackets(),
    K.indentOnInput(),
    K.EditorView.lineWrapping,
    K.markdown(),
    K.syntaxHighlighting(buildCM6HighlightStyle(K)),
    K.keymap.of([...K.closeBracketsKeymap, ...K.defaultKeymap, ...K.historyKeymap]),
    updateListener,
    keyHandlers,
  ];

  function createState(doc) {
    return K.EditorState.create({ doc: doc || '', extensions });
  }

  view = new K.EditorView({ state: createState(ta.value || ''), parent: fallbackEl });
  view.dom.classList.add('kwey-cm6');
  ta.classList.add('hidden');
  if (gutter) gutter.classList.add('hidden');

  return {
    getValue,
    setValue(text, { keepHistory = false } = {}) {
      suppressInput = true;
      try {
        hideHint();
        if (keepHistory) {
          view.dispatch({
            changes: { from: 0, to: view.state.doc.length, insert: text || '' },
          });
        } else {
          view.setState(createState(text || ''));
        }
      } finally {
        suppressInput = false;
      }
      notifyCursor();
    },
    insertText(text) {
      const insert = String(text == null ? '' : text);
      view.dispatch(view.state.replaceSelection(insert));
      view.focus();
    },
    focus() { view.focus(); },
    preserveCursor() { view.requestMeasure(); view.focus(); },
    getCursor,
    onCursor(cb) {
      cursorHandlers.push(cb);
      if (view) cb({ ...getCursor(), selLen: getSelectionLength() });
    },
    scrollToLine(line) {
      if (!view) return;
      const doc = view.state.doc;
      const n = Math.max(1, Math.min(Number(line) || 1, doc.lines));
      const target = doc.line(n).from;
      view.dispatch({
        selection: { anchor: target },
        effects: K.EditorView.scrollIntoView(target, { y: 'start' }),
      });
      view.focus();
    },
    enableLinkHints() {
      hintsEnabled = true;
      detectHintNow();
    },
    refresh() { if (view) view.requestMeasure(); },
    isCM() { return true; },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      hideHint();
      cursorHandlers.length = 0;
      if (view) { view.destroy(); view = null; }
      ta.classList.remove('hidden');
      if (gutter) gutter.classList.remove('hidden');
    },
  };
}

/* ------------------------------------------------------------------ 实例工厂 */
/**
 * 创建一个独立编辑器实例。container 内须含 textarea（可选 .editor-gutter /
 * .fallback-editor 降级行号）。vendor 加载完成后 resolve 出操作句柄。
 * @param {HTMLElement} container 编辑源码窗格容器
 * @param {(content: string) => void} onInput 内容变化回调（调用方做防抖保存）
 * @returns {Promise<{getValue,setValue,focus,onCursor,scrollToLine,insertText,enableLinkHints,refresh,destroy,getCursor,preserveCursor,isCM}>}
 */
export async function createEditor(container, onInput) {
  const ta = container.querySelector('textarea');
  const gutter = container.querySelector('.editor-gutter');
  if (!ta) throw new Error('createEditor: container 内缺少 textarea');

  // 默认 CM6；设置 editor_engine=cm5 或 CM6 bundle 加载失败时回退 CM5（再失败降级 textarea）
  if (editorEnginePreference() === 'cm6' && await loadCM6Vendor()) {
    return createCM6Editor(container, ta, gutter, onInput);
  }

  let cm = null;            // 本实例的 CodeMirror（可用时）
  let suppressInput = false;
  let destroyed = false;
  const taCursorHandlers = [];

  // [[ 双链 / #tag 补全提示：每实例独立，避免两屏互相抢提示框
  let hintEl = null;
  let hintItems = [];
  let hintIndex = 0;
  let hintStart = null;
  let hintTimer = null;
  let hintMode = 'link';
  let hintAllPaths = [];
  let tagNames = null;
  let tagLoading = null;

  const emitInput = () => {
    if (!suppressInput && !destroyed && onInput) onInput(handle.getValue());
  };
  const onTaInput = () => { updateGutter(); emitInput(); };
  ta.addEventListener('input', onTaInput);

  function updateGutter() {
    if (!gutter) return;
    const lines = Math.max(ta.value.split('\n').length, 1);
    const nums = [];
    for (let i = 1; i <= lines; i++) nums.push(i);
    gutter.textContent = nums.join('\n');
  }

  function getCursor() {
    if (cm) {
      const c = cm.getCursor();
      return { line: c.line + 1, ch: c.ch + 1 };
    }
    const before = ta.value.slice(0, ta.selectionStart ?? 0).split('\n');
    return { line: before.length, ch: before[before.length - 1].length + 1 };
  }

  function getSelectionLength() {
    if (cm) return cm.getSelection().length;
    return Math.abs((ta.selectionEnd ?? 0) - (ta.selectionStart ?? 0));
  }

  /* ---------------- [[ 双链 / #tag 补全（仅 CodeMirror 模式） ---------------- */
  function scheduleHints(run, wait) {
    clearTimeout(hintTimer);
    hintTimer = setTimeout(run, wait);
  }

  function detectHint() {
    if (!cm || destroyed) return;
    const cur = cm.getCursor();
    const before = cm.getLine(cur.line).slice(0, cur.ch);
    const link = /\[\[([^\]\n|]*)$/.exec(before);
    if (link) {
      hintMode = 'link';
      hintStart = { line: cur.line, ch: cur.ch - link[0].length };
      const query = link[1];
      scheduleHints(() => fetchHints(query), 140);
      return;
    }
    const tag = /(?:^|[\s(（\[【])#([\w\u4e00-\u9fff-]*(?:\/[\w\u4e00-\u9fff-]*)*)$/u.exec(before);
    if (tag && tag[1]) {
      hintMode = 'tag';
      hintStart = { line: cur.line, ch: cur.ch - tag[1].length - 1 };
      const query = tag[1];
      scheduleHints(() => fetchTagHints(query), 80);
      return;
    }
    hideHint();
  }

  async function fetchHints(query) {
    try {
      const data = await api.get('/api/search', { q: query ? `file:${query}` : '', limit: 50 });
      if (hintMode !== 'link') return;
      const notes = (data.hits || []).filter((hit) => hit.kind !== 'attachment');
      hintAllPaths = notes.map((hit) => hit.path).filter(Boolean);
      const items = notes.slice(0, 8).map((hit) => {
        const label = shortestDisambiguatingPath(hit.path, hintAllPaths);
        return { label, meta: hit.path, insert: `[[${label}]]` };
      });
      showHint(items);
    } catch { hideHint(); }
  }

  function flattenTags(nodes, out = []) {
    for (const node of nodes || []) {
      if (!node || !node.name) continue;
      out.push(node.name);
      flattenTags(node.children, out);
    }
    return out;
  }

  async function fetchTagHints(query) {
    try {
      if (!tagNames) {
        if (!tagLoading) tagLoading = api.get('/api/graph/tags');
        tagNames = flattenTags(await tagLoading);
      }
      if (hintMode !== 'tag') return;
      const q = String(query || '').toLowerCase();
      const items = tagNames
        .filter((tag) => tag.toLowerCase().includes(q))
        .slice(0, 8)
        .map((tag) => ({ label: `#${tag}`, meta: '', insert: `#${tag} ` }));
      showHint(items);
    } catch {
      tagLoading = null;
      hideHint();
    }
  }

  function showHint(items) {
    clearHintDom();
    if (!items.length || !cm || destroyed) { hideHint(); return; }
    hintItems = items;
    hintIndex = 0;
    const coords = cm.cursorCoords(true, 'page');
    hintEl = document.createElement('div');
    hintEl.className = 'link-hint';
    hintEl.style.left = `${Math.min(coords.left, window.innerWidth - 290)}px`;
    hintEl.style.top = `${coords.bottom + 4}px`;
    hintEl.innerHTML = hintItems.map((item, i) => `
      <div class="link-hint__item${i === 0 ? ' link-hint__item--active' : ''}" data-i="${i}">
        ${escapeText(item.label)}${item.meta ? ` <span class="panel-list__meta">${escapeText(item.meta)}</span>` : ''}
      </div>`).join('');
    hintEl.querySelectorAll('.link-hint__item').forEach((el) => {
      el.addEventListener('mousedown', (e) => { e.preventDefault(); hintIndex = Number(el.dataset.i); applyHint(); });
    });
    document.body.appendChild(hintEl);
  }

  function moveHint(delta) {
    if (!hintEl) return;
    hintIndex = (hintIndex + delta + hintItems.length) % hintItems.length;
    hintEl.querySelectorAll('.link-hint__item').forEach((el, i) => {
      el.classList.toggle('link-hint__item--active', i === hintIndex);
    });
  }

  function applyHint() {
    if (!hintEl || !cm || !hintStart) { hideHint(); return; }
    const hit = hintItems[hintIndex];
    const cur = cm.getCursor();
    if (!hit || cur.line !== hintStart.line || cur.ch < hintStart.ch) { hideHint(); return; }
    cm.replaceRange(hit.insert, hintStart, cur);
    hideHint();
    cm.focus();
  }

  function clearHintDom() {
    clearTimeout(hintTimer);
    if (hintEl) { hintEl.remove(); hintEl = null; }
  }

  function hideHint() {
    clearHintDom();
    hintItems = [];
    hintStart = null;
    hintMode = 'link';
  }

  const handle = {
    getValue() {
      return cm ? cm.getValue() : ta.value;
    },

    /**
     * 替换全部内容。默认同时清空撤销历史：CodeMirror 会把 setValue 记成一次改动，
     * 不清的话刚打开的笔记按一次 Ctrl+Z 就把整篇正文撤掉（随后自动保存会写盘）。
     * 只有「用户改动之后回写、且应当可以撤销」的场景（CSV 表格切回源码）才传
     * keepHistory 保留撤销栈。
     */
    setValue(text, { keepHistory = false } = {}) {
      suppressInput = true;
      try {
        if (cm) {
          cm.setValue(text || '');
          if (!keepHistory) cm.clearHistory();
        } else { ta.value = text || ''; updateGutter(); }
      } finally {
        suppressInput = false;
      }
      hideHint();
    },

    /** 光标处插入文本（附件粘贴/拖入、模板插入用）。 */
    insertText(text) {
      if (cm) {
        cm.replaceSelection(text);
        cm.focus();
      } else {
        const start = ta.selectionStart ?? ta.value.length;
        const end = ta.selectionEnd ?? start;
        ta.value = ta.value.slice(0, start) + text + ta.value.slice(end);
        ta.selectionStart = ta.selectionEnd = start + text.length;
        ta.focus();
      }
      if (onInput) onInput(handle.getValue());
    },

    focus() {
      if (cm) cm.focus();
      else ta.focus();
    },

    /** 模式切换时保持光标位置合理（源码模式回到编辑焦点）。 */
    preserveCursor() {
      if (cm) { cm.refresh(); cm.focus(); }
      else ta.focus();
    },

    getCursor,

    /** 订阅光标移动（状态栏行列 + 选区字数显示）。 */
    onCursor(cb) {
      const emitCursor = () => cb({ ...getCursor(), selLen: getSelectionLength() });
      if (cm) cm.on('cursorActivity', emitCursor);
      ta.addEventListener('keyup', emitCursor);
      ta.addEventListener('click', emitCursor);
      ta.addEventListener('select', emitCursor);
      taCursorHandlers.push(emitCursor);
      emitCursor();
    },

    /** 跳到指定 1-based 行（大纲面板点击）。 */
    scrollToLine(line) {
      const n = Math.max(1, Number(line) || 1);
      if (cm) {
        cm.setCursor({ line: n - 1, ch: 0 });
        cm.scrollIntoView({ line: n - 1, ch: 0 }, 80);
        cm.focus();
      } else {
        const lines = ta.value.split('\n');
        const pos = lines.slice(0, n - 1).reduce((sum, s) => sum + s.length + 1, 0);
        ta.focus();
        ta.setSelectionRange(pos, pos);
      }
    },

    /** 启用 [[ 触发的笔记名补全（仅 CodeMirror 模式；降级 textarea 功能不受影响）。 */
    enableLinkHints() {
      if (!cm) return;
      cm.on('change', detectHint);
      cm.on('cursorActivity', detectHint);
      cm.on('keydown', (_instance, ev) => {
        if (!hintEl) return;
        if (ev.key === 'ArrowDown') { ev.preventDefault(); moveHint(1); }
        else if (ev.key === 'ArrowUp') { ev.preventDefault(); moveHint(-1); }
        else if (ev.key === 'Enter') { ev.preventDefault(); applyHint(); }
        else if (ev.key === 'Escape') { hideHint(); }
      });
    },

    /** 容器尺寸/可见性变化后重排（分屏拖拽、模式切换）。 */
    refresh() {
      if (cm) cm.refresh();
    },

    isCM() { return cm !== null; },

    destroy() {
      if (destroyed) return;
      destroyed = true;
      hideHint();
      ta.removeEventListener('input', onTaInput);
      for (const h of taCursorHandlers) {
        ta.removeEventListener('keyup', h);
        ta.removeEventListener('click', h);
        ta.removeEventListener('select', h);
      }
      if (cm) { cm.toTextArea(); cm = null; }
      ta.classList.remove('hidden');
      if (gutter) gutter.classList.remove('hidden');
    },
  };

  if (await loadVendor()) {
    cm = window.CodeMirror.fromTextArea(ta, {
      mode: 'markdown',
      theme: 'kwey',
      lineNumbers: true,
      lineWrapping: true,
      styleActiveLine: true,
      autoCloseBrackets: true,
      viewportMargin: Infinity,
      extraKeys: {
        // 交还给 document 上的全局保存快捷键（CodeMirror.Pass 不吞事件）
        'Ctrl-S': () => window.CodeMirror.Pass,
      },
    });
    cm.on('change', emitInput);
    // CM 包装器插在 .fallback-editor 内部：只能隐藏 textarea/行号，不能隐藏整个降级容器
    ta.classList.add('hidden');
    if (gutter) gutter.classList.add('hidden');
  } else {
    // 降级：增强 textarea（行号 + 等宽 + 保存/预览功能完整）
    window.KweyVendorOK = false;
    updateGutter();
  }

  return handle;
}

/* ------------------------------------------------------------------ 主编辑区兼容层 */
let main = null;

/**
 * 初始化主编辑区。container 内须含 #editor-textarea / #editor-gutter。
 * @param {HTMLElement} container 编辑源码窗格容器
 * @param {(content: string) => void} onInput 内容变化回调（app.js 做防抖保存）
 */
export async function initEditor(container, onInput) {
  main = await createEditor(container, onInput);
}

/** 主编辑区句柄（splitview 拖拽后 refresh 用）；未初始化返回 null。 */
export function getMainEditor() { return main; }

export function isReady() { return main !== null; }

/** 字号/主题变化后重排 CodeMirror（行高与光标位置依赖字体度量）。 */
export function refreshLayout() {
  if (main && typeof main.refresh === 'function') main.refresh();
}
export function isCM() { return main ? main.isCM() : false; }

export function getValue() {
  return main ? main.getValue() : '';
}

export function setValue(text, options) {
  if (main) main.setValue(text, options);
}

export function insertText(text) {
  if (main) main.insertText(text);
}

/** 分屏时焦点在副屏则不抢焦点（WS 重载/409 重载不打断另一屏输入）。 */
function secondaryHasFocus() {
  if (!state.split || !state.split.open) return false;
  const sec = document.getElementById('editor-secondary');
  return !!sec && sec.contains(document.activeElement);
}

export function focus() {
  if (main && !secondaryHasFocus()) main.focus();
}

export function preserveCursor() {
  if (!main) return;
  if (secondaryHasFocus()) { main.refresh(); return; }
  main.preserveCursor();
}

export function getCursor() {
  return main ? main.getCursor() : { line: 1, ch: 1 };
}

export function onCursor(cb) {
  if (main) main.onCursor(cb);
}

export function scrollToLine(line) {
  if (main) main.scrollToLine(line);
}

export function enableLinkHints() {
  if (main) main.enableLinkHints();
}

function escapeText(text) {
  const div = document.createElement('div');
  div.textContent = String(text == null ? '' : text);
  return div.innerHTML;
}

/* ------------------------------------------------------------------ 中央区 LeiBox 增强
 * 只在欢迎屏 / 空态真正可见时动态 import 组件；任何一步失败都静默降级为原生样式。
 * 组件只做视觉增强：空态 CTA 的点击与 aria 仍由原按钮 #btn-empty-new 承载。 */

const LBX_BRAND_CSS = `
  .motion-body { min-height: 0 !important; height: auto !important; background: transparent !important; }
  .motion-frame { height: auto !important; min-height: 0 !important; }
  .library-demo, .library-visual { background: transparent !important; }
  .library-demo { min-height: 0 !important; height: auto !important; display: block !important; }
  .library-visual { overflow: visible !important; min-height: 0 !important; height: auto !important; }
  .library-visual > div {
    width: auto !important; padding: 0 !important; gap: 0 !important;
    background: transparent !important; border-radius: 0 !important;
  }
  .library-visual > div > div:first-child { display: none !important; }
  .library-visual > div > div:nth-child(2) { display: none !important; }
  .library-visual > div > div:nth-child(3) {
    justify-content: center !important; min-height: 0 !important; padding-top: 0 !important; gap: 0 !important;
  }
  .library-visual > div > div:nth-child(3) > div:first-child { display: none !important; }
  .library-visual > div > div:nth-child(3) > .metal-fx-root { transform: scale(1.22); }
  .library-controls { display: none !important; }
  .metal-fx-root, .metal-fx-root button { pointer-events: none !important; }
`;

const LBX_TACTILE_CSS = `
  .motion-body { min-height: 0 !important; height: auto !important; background: transparent !important; }
  .tactile-button { pointer-events: auto !important; }
  .tactile-button:focus-visible { outline: none !important; }
`;

let lbxBrand = null;
let lbxBrandTheme = '';
let lbxBrandBusy = false;
let lbxTactile = null;
let lbxTactileBusy = false;
let lbxTactileWired = false;
let lbxSurfacesWatched = false;

/** 元素是否真实可见（.hidden => display:none => offsetParent 为 null）。 */
function surfaceVisible(el) {
  return !!el && !el.classList.contains('hidden') && el.offsetParent !== null;
}

function currentTheme() {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}

/** 欢迎屏标题区：液态金属徽记；失败时不插入任何占位，保留原文字标题。 */
async function mountWelcomeBrand() {
  const screen = document.getElementById('welcome-screen');
  if (!screen || lbxBrand || lbxBrandBusy || !surfaceVisible(screen)) return;
  const heading = screen.querySelector('.welcome-screen__inner h2');
  if (!heading) return;
  let host = screen.querySelector('.welcome-brand');
  if (!host) {
    host = document.createElement('div');
    host.className = 'welcome-brand';
    host.setAttribute('aria-hidden', 'true');
    heading.parentElement.insertBefore(host, heading);
  }
  lbxBrandBusy = true;
  try {
    const { mountLiquidMetal } = await import('./leibox/index.js');
    if (lbxBrand || !surfaceVisible(screen)) return;
    const theme = currentTheme();
    const handle = await mountLiquidMetal(host, {
      preset: 'silver',
      variant: 'circle',
      showControls: false,
      theme,
      locale: 'zh',
    });
    if (!handle) { host.remove(); return; }
    if (handle.root) {
      const style = document.createElement('style');
      style.textContent = LBX_BRAND_CSS;
      handle.root.appendChild(style);
    }
    if (handle.element) handle.element.style.setProperty('height', 'auto', 'important');
    lbxBrand = handle;
    lbxBrandTheme = theme;
    screen.classList.add('welcome-screen--lbx');
  } catch {
    host.remove();
  } finally {
    lbxBrandBusy = false;
  }
}

function unmountWelcomeBrand() {
  if (lbxBrand) {
    const handle = lbxBrand;
    import('./leibox/index.js').then(({ destroyLeibox }) => destroyLeibox(handle)).catch(() => {});
    lbxBrand = null;
  }
  lbxBrandTheme = '';
  document.querySelector('.welcome-brand')?.replaceChildren();
  document.getElementById('welcome-screen')?.classList.remove('welcome-screen--lbx');
}

/** 空态主 CTA：立体按压按钮接管视觉，原按钮保留语义并代理点击。 */
async function mountEmptyCta() {
  const empty = document.getElementById('empty-state');
  const native = document.getElementById('btn-empty-new');
  if (!empty || !native || lbxTactile || lbxTactileBusy || !surfaceVisible(empty)) return;

  let wrap = native.parentElement;
  if (!wrap || !wrap.classList.contains('empty-cta')) {
    wrap = document.createElement('span');
    wrap.className = 'empty-cta';
    native.parentElement.insertBefore(wrap, native);
    wrap.appendChild(native);
  }
  native.classList.add('empty-cta__native');

  const deco = document.createElement('span');
  deco.className = 'empty-cta__deco';
  deco.setAttribute('aria-hidden', 'true');
  wrap.insertBefore(deco, native);

  let handle = null;
  lbxTactileBusy = true;
  try {
    const { mountTactileButton } = await import('./leibox/index.js');
    if (lbxTactile || !surfaceVisible(empty)) { deco.remove(); return; }
    handle = await mountTactileButton(deco);
    if (!handle) { deco.remove(); native.classList.remove('empty-cta__native'); return; }

    if (handle.root) {
      const style = document.createElement('style');
      style.textContent = LBX_TACTILE_CSS;
      handle.root.appendChild(style);
    }
    if (handle.element) handle.element.style.setProperty('height', 'auto', 'important');

    const btn = handle.root && handle.root.querySelector('.tactile-button');
    if (!btn) throw new Error('tactile button missing');
    const label = btn.querySelector('.button-inner > span');
    if (label) label.textContent = '新建笔记';
    btn.setAttribute('aria-hidden', 'true');
    btn.setAttribute('tabindex', '-1');
    btn.style.setProperty('--button-padding-x', '1.15em');
    btn.style.setProperty('--button-padding-y', '0.46em');
    btn.style.setProperty('--button-surface-start', 'var(--accent-hover)');
    btn.style.setProperty('--button-surface-end', 'var(--accent)');
    btn.style.setProperty('--button-text-start', 'var(--accent-text)');
    btn.style.setProperty('--button-text-end', 'var(--accent-text)');
    btn.addEventListener('click', (event) => {
      event.preventDefault();
      native.click();
    });

    // 等两帧让组件完成 ResizeObserver 布局，再对齐到原按钮的布局位置。
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    if (!surfaceVisible(empty)) throw new Error('empty state hidden');
    const btnRect = btn.getBoundingClientRect();
    const decoRect = deco.getBoundingClientRect();
    if (btnRect.width < 8 || btnRect.height < 8) throw new Error('tactile not measured');

    wrap.style.width = `${Math.round(btnRect.width)}px`;
    wrap.style.height = `${Math.round(btnRect.height)}px`;
    deco.style.left = `${Math.round(decoRect.left - btnRect.left)}px`;
    deco.style.top = `${Math.round(decoRect.top - btnRect.top)}px`;
    wrap.classList.add('empty-cta--rich');
    lbxTactile = handle;
    wireTactileOnce();
  } catch {
    if (handle) {
      import('./leibox/index.js').then(({ destroyLeibox }) => destroyLeibox(handle)).catch(() => {});
    }
    deco.remove();
    wrap.classList.remove('empty-cta--rich');
    wrap.style.width = '';
    wrap.style.height = '';
    native.classList.remove('empty-cta__native');
  } finally {
    lbxTactileBusy = false;
  }
}

function unwireTactile() {
  if (!lbxTactile) return;
  const handle = lbxTactile;
  lbxTactile = null;
  import('./leibox/index.js').then(({ destroyLeibox }) => destroyLeibox(handle)).catch(() => {});
  const wrap = document.querySelector('.empty-cta');
  if (wrap) {
    wrap.classList.remove('empty-cta--rich');
    wrap.style.width = '';
    wrap.style.height = '';
    wrap.querySelector('.empty-cta__deco')?.remove();
    wrap.querySelector('#btn-empty-new')?.classList.remove('empty-cta__native');
  }
}

/** 注册一次窗口尺寸监听：组件按像素对齐，窗口变化后重新贴合原按钮。 */
function wireTactileOnce() {
  if (lbxTactileWired) return;
  lbxTactileWired = true;
  window.addEventListener('resize', () => {
    if (!lbxTactile) return;
    unwireTactile();
    mountEmptyCta();
  });
}

function syncCentralSurfaces() {
  const welcome = document.getElementById('welcome-screen');
  const empty = document.getElementById('empty-state');
  if (surfaceVisible(welcome)) mountWelcomeBrand();
  else if (lbxBrand) unmountWelcomeBrand();
  if (surfaceVisible(empty)) mountEmptyCta();
  else if (lbxTactile) unwireTactile();
}

/** 主题变化时同步 WebGL 组件的 theme 参数（destroy + 重新 mount）。 */
function watchBrandTheme() {
  const rootEl = document.documentElement;
  new MutationObserver(() => {
    if (!lbxBrand) return;
    if (currentTheme() === lbxBrandTheme) return;
    unmountWelcomeBrand();
    mountWelcomeBrand();
  }).observe(rootEl, { attributes: true, attributeFilter: ['data-theme'] });
}

function initCentralLeibox() {
  if (lbxSurfacesWatched) return;
  lbxSurfacesWatched = true;
  const targets = [document.getElementById('welcome-screen'), document.getElementById('empty-state')];
  const observer = new MutationObserver(syncCentralSurfaces);
  for (const el of targets) {
    if (el) observer.observe(el, { attributes: true, attributeFilter: ['class'] });
  }
  watchBrandTheme();
  // 不在启动路径上加载组件：等首屏 vault 探测/标签恢复稳定后再判断一次。
  window.setTimeout(syncCentralSurfaces, 1200);
}

initCentralLeibox();
