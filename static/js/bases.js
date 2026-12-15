/* Bases 式结构化视图：frontmatter → 表格 / 卡片 / 列表。
 *
 * 定位：对标 Obsidian Bases（2025 爆款），差异点是「自然语言建视图」——
 * 描述一句"这周要交的项目按截止日期排"，AI 产出定义，人确认后落盘。
 *
 * 约束：不新增 index.html 面板依赖（工具栏/侧栏都在浮层内），样式注入走主题变量，
 * 零第三方依赖；所有写操作经 /api/views/cell → VaultService 统一写路径。
 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { $, $all, escapeHtml, debounce, toast } from './utils.js';
import { registerCommand } from './palette.js';
import { askConfirm } from './dialog.js';
import { showContextMenu } from './contextmenu.js';
import { attachAiChip, syncAiChips } from './ai-chip.js';

export const COMMAND_ID = 'views.open';
const LAST_SLUG = 'kwey.views.last';
const PAGE = 200;

const bs = {
  initialized: false,
  open: false,
  views: [],
  slug: null,
  def: null,
  result: null,
  schema: null,
  offset: 0,
  prevFocus: null,
  dirty: false,
  loading: false,
  hidden: new Set(),   // 本会话隐藏的列（只影响显示，不改视图定义）
};

let dom = null;

/* ------------------------------------------------------------------ 初始化 */
export function initBases() {
  if (bs.initialized) return;
  bs.initialized = true;
  registerCommand({
    id: COMMAND_ID,
    title: '打开视图（Bases）',
    run: () => { openBases().catch(reportError); },
  });
  const ribbon = $('#btn-bases');
  if (ribbon) ribbon.addEventListener('click', () => { openBases().catch(reportError); });
}

export async function openBases(slug) {
  ensureDom();
  bs.open = true;
  bs.prevFocus = document.activeElement;
  dom.overlay.classList.remove('hidden');
  dom.search.value = '';
  await reloadList(slug);
}

export function closeBases() {
  if (!bs.open) return;
  bs.open = false;
  dom.overlay.classList.add('hidden');
  hideModal();
  try { bs.prevFocus && bs.prevFocus.focus({ preventScroll: true }); } catch { /* 已卸载 */ }
}

/* ------------------------------------------------------------------ 数据 */
async function reloadList(prefer) {
  try {
    const data = await api.get('/api/views');
    bs.views = data.items || [];
  } catch (err) {
    renderEmpty(`视图列表读取失败：${err.message || err}`);
    return;
  }
  renderList();
  if (!bs.views.length) {
    bs.slug = null;
    bs.def = null;
    bs.result = null;
    renderEmpty();
    renderHeadMeta();
    return;
  }
  const last = localStorage.getItem(LAST_SLUG);
  const target =
    (prefer && prefer.definition ? prefer : null) ||
    (prefer && bs.views.find((v) => v.slug === prefer)) ||
    bs.views.find((v) => v.slug === bs.slug) ||
    bs.views.find((v) => v.slug === last) ||
    bs.views[0];
  await selectView(target.slug);
}

async function selectView(slug) {
  const item = bs.views.find((v) => v.slug === slug);
  if (!item) return;
  bs.slug = slug;
  bs.def = item.definition;
  bs.offset = 0;
  bs.dirty = false;
  bs.hidden.clear();
  localStorage.setItem(LAST_SLUG, slug);
  renderList();
  await loadSchema();
  await query();
}

async function loadSchema() {
  if (bs.schema) return;
  try { bs.schema = await api.get('/api/views/schema'); } catch { bs.schema = { keys: [], total: 0 }; }
}

async function query(append = false) {
  if (!bs.def || bs.loading) return;
  bs.loading = true;
  if (!append) bs.offset = 0;
  // 视觉：首次查询显示骨架屏；后续筛选只降低透明度，避免闪烁
  if (!append && !bs.result) renderLoading();
  if (dom) {
    dom.content.classList.add('is-loading');
    dom.content.setAttribute('aria-busy', 'true');
  }
  try {
    const data = await api.post('/api/views/query', {
      slug: bs.slug,
      definition: bs.def,
      offset: bs.offset,
      limit: PAGE,
    });
    if (append && bs.result) {
      bs.result = { ...data, rows: [...bs.result.rows, ...data.rows] };
    } else {
      bs.result = data;
    }
    renderContent();
    renderFoot();
    renderHeadMeta();
  } catch (err) {
    renderEmpty(`查询失败：${err.message || err}`);
  } finally {
    bs.loading = false;
    if (dom) {
      dom.content.classList.remove('is-loading');
      dom.content.removeAttribute('aria-busy');
    }
  }
}

/* ------------------------------------------------------------------ 渲染：外壳 */
function ensureDom() {
  if (dom) return;

  const overlay = document.createElement('div');
  overlay.id = 'overlay-bases';
  overlay.className = 'overlay hidden';
  overlay.innerHTML = `
    <div id="bases-panel" class="overlay__panel">
      <div id="bases-head">
        <svg class="icon" aria-hidden="true"><use href="#i-columns"/></svg>
        <span class="bases-title">视图</span>
        <span id="bases-head-meta" class="settings-muted"></span>
        <span class="bases-head-actions">
          <button id="btn-bases-ai" class="btn btn--mini" type="button" title="用一句话描述想看的笔记">AI 建视图</button>
          <button id="btn-bases-def" class="btn btn--mini" type="button" title="编辑当前视图的定义（JSON）">定义</button>
          <button id="btn-bases-new" class="btn btn--mini" type="button">新建</button>
          <button id="btn-bases-refresh" class="btn btn--mini" type="button" title="重新读取索引">刷新</button>
          <button id="btn-bases-close" class="btn btn--ghost btn--mini" type="button" title="关闭 (Esc)">关闭</button>
        </span>
      </div>
      <div id="bases-body">
        <aside id="bases-side">
          <div class="bases-side__head">我的视图</div>
          <div id="bases-list" class="bases-list"></div>
          <div class="bases-side__foot">
            <button id="btn-bases-new2" class="btn btn--mini" type="button">＋ 新建视图</button>
          </div>
        </aside>
        <main id="bases-main">
          <div id="bases-toolbar">
            <input id="bases-search" type="search" placeholder="在结果中筛选…" aria-label="筛选">
            <select id="bases-mode" title="展示方式" aria-label="展示方式">
              <option value="table">表格</option>
              <option value="cards">卡片</option>
              <option value="list">列表</option>
            </select>
            <select id="bases-group" title="分组" aria-label="分组"></select>
            <button id="btn-bases-fields" class="btn btn--mini" type="button" title="显示 / 隐藏字段">字段</button>
            <span id="bases-toolbar-meta" class="settings-muted"></span>
          </div>
          <div id="bases-chips" class="bases-chips" role="group" aria-label="当前筛选"></div>
          <div id="bases-content" class="bases-content"></div>
          <div id="bases-foot" class="bases-foot"></div>
        </main>
      </div>
      <div class="overlay__hint">
        单击表头排序 · 单击单元格直接改属性（走统一写路径，自动进快照）· 双击标题打开笔记 · Esc 关闭
      </div>
      <div id="bases-modal" class="bases-modal hidden"></div>
    </div>`;
  document.body.appendChild(overlay);

  dom = {
    overlay,
    panel: $('#bases-panel', overlay),
    headMeta: $('#bases-head-meta', overlay),
    list: $('#bases-list', overlay),
    search: $('#bases-search', overlay),
    mode: $('#bases-mode', overlay),
    group: $('#bases-group', overlay),
    toolbarMeta: $('#bases-toolbar-meta', overlay),
    chips: $('#bases-chips', overlay),
    content: $('#bases-content', overlay),
    foot: $('#bases-foot', overlay),
    modal: $('#bases-modal', overlay),
  };

  $('#btn-bases-close', overlay).addEventListener('click', closeBases);
  $('#btn-bases-refresh', overlay).addEventListener('click', () => {
    bs.schema = null;
    query().catch(reportError);
    toast('已刷新', 'success', 1200);
  });
  $('#btn-bases-new', overlay).addEventListener('click', openNewDialog);
  $('#btn-bases-new2', overlay).addEventListener('click', openNewDialog);
  $('#btn-bases-ai', overlay).addEventListener('click', openAiDialog);
  attachAiChip($('#btn-bases-ai', overlay), { mode: 'openai' });
  $('#btn-bases-def', overlay).addEventListener('click', openDefinitionDialog);
  $('#btn-bases-fields', overlay).addEventListener('click', (e) => {
    showFieldsMenu(e.currentTarget);
  });

  dom.mode.addEventListener('change', () => {
    if (!bs.def) return;
    bs.def.mode = dom.mode.value;
    persistDef().catch(reportError);
    if (dom.toolbarMeta) {
      dom.toolbarMeta.textContent = bs.def.mode === 'table' ? '单击表头排序' : '';
    }
    renderContent();
  });
  dom.group.addEventListener('change', () => {
    if (!bs.def) return;
    bs.def.group_by = dom.group.value;
    persistDef().catch(reportError);
    query().catch(reportError);
  });
  dom.search.addEventListener('input', debounce(() => {
    if (!bs.def) return;
    bs.def.search = dom.search.value.trim();
    renderChips();
    query().catch(reportError);
  }, 260));

  overlay.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (!dom.modal.classList.contains('hidden')) { hideModal(); e.stopPropagation(); return; }
    closeBases();
    e.stopPropagation();
  });
}

/* ------------------------------------------------------------------ 渲染：列表/头部 */
function renderList() {
  if (!dom) return;
  dom.list.innerHTML = bs.views.map((item) => {
    const active = item.slug === bs.slug ? ' is-active' : '';
    const modeIcon = item.mode === 'cards' ? '▦' : item.mode === 'list' ? '☰' : '▤';
    return `<div class="bases-item${active}" data-slug="${escapeHtml(item.slug)}" title="${escapeHtml(item.path)}">
      <span>${modeIcon}</span>
      <span class="bases-item__name">${escapeHtml(item.name || item.slug)}</span>
    </div>`;
  }).join('');
  for (const el of $all('.bases-item', dom.list)) {
    el.addEventListener('click', () => selectView(el.dataset.slug).catch(reportError));
  }
}

function renderHeadMeta() {
  if (!dom) return;
  if (!bs.def) { dom.headMeta.textContent = ''; renderChips(); return; }
  const count = bs.result ? bs.result.total : '…';
  dom.headMeta.textContent = `${bs.def.name} · ${count} 篇`;
  dom.mode.value = bs.def.mode || 'table';
  renderGroupOptions();
  renderChips();
}

function renderGroupOptions() {
  if (!dom || !bs.def) return;
  const keys = (bs.schema && bs.schema.keys) || [];
  const options = ['<option value="">不分组</option>'];
  for (const key of keys) {
    if (!key || key.builtin && !['tags'].includes(key.key)) continue;
    const selected = bs.def.group_by === key.key ? ' selected' : '';
    options.push(`<option value="${escapeHtml(key.key)}"${selected}>按 ${escapeHtml(key.label || key.key)}</option>`);
  }
  dom.group.innerHTML = options.join('');
  dom.group.value = bs.def.group_by || '';
}

/* ------------------------------------------------------------------ 字段显示 / 列菜单 */
/** 当前可见列（hide 只影响本会话显示，不改视图定义）。 */
function visibleColumns(cols) {
  const list = cols.filter((col) => !bs.hidden.has(col.key));
  // 至少保留一列，避免整张表变空
  return list.length ? list : cols.slice(0, 1);
}

function showFieldsMenu(anchor) {
  if (!bs.result) return;
  const cols = bs.result.columns || [];
  const rect = anchor.getBoundingClientRect();
  const items = cols.map((col) => {
    const hidden = bs.hidden.has(col.key);
    return {
      label: `${hidden ? '○' : '●'} ${col.label || col.key}`,
      hint: hidden ? '已隐藏' : '',
      run: () => {
        if (hidden) bs.hidden.delete(col.key);
        else bs.hidden.add(col.key);
        renderContent();
      },
    };
  });
  if (bs.hidden.size) {
    items.push({ sep: true });
    items.push({
      label: '显示全部字段',
      run: () => { bs.hidden.clear(); renderContent(); },
    });
  }
  showContextMenu(rect.left, rect.bottom + 4, items);
}

function showColumnMenu(anchor, key) {
  const rect = anchor.getBoundingClientRect();
  const col = (bs.result.columns || []).find((c) => c.key === key) || { key };
  const dir = ((bs.def.sort || []).find((s) => s.key === key) || {}).dir;
  const items = [
    { label: '升序排列', hint: dir === 'asc' ? '✓' : '', run: () => setSort(key, 'asc') },
    { label: '降序排列', hint: dir === 'desc' ? '✓' : '', run: () => setSort(key, 'desc') },
    { label: '清除排序', run: () => setSort(key, null) },
  ];
  if (key !== 'title') {
    items.push({ sep: true });
    items.push({
      label: `隐藏「${col.label || key}」`,
      run: () => { bs.hidden.add(key); renderContent(); },
    });
  }
  showContextMenu(rect.right - 190, rect.bottom + 4, items);
}

function setSort(key, dir) {
  if (!bs.def) return;
  bs.def.sort = dir ? [{ key, dir }] : [];
  persistDef().catch(reportError);
  query().catch(reportError);
}

/* ------------------------------------------------------------------ 筛选条 */
function colLabel(key) {
  const col = ((bs.result && bs.result.columns) || []).find((c) => c.key === key);
  return (col && (col.label || col.key)) || key;
}

function renderChips() {
  if (!dom || !dom.chips) return;
  if (!bs.def) { dom.chips.innerHTML = ''; return; }
  const chips = [];
  const search = (bs.def.search || '').trim();
  if (search) {
    chips.push(`<button class="bases-chip" type="button" data-chip="search" title="清除筛选">
      <span class="bases-chip__k">筛选</span>${escapeHtml(search)}<span class="bases-chip__x">×</span></button>`);
  }
  const sort = (bs.def.sort || [])[0];
  if (sort) {
    chips.push(`<button class="bases-chip" type="button" data-chip="sort" title="清除排序">
      <span class="bases-chip__k">排序</span>${escapeHtml(colLabel(sort.key))} ${sort.dir === 'desc' ? '↓' : '↑'}<span class="bases-chip__x">×</span></button>`);
  }
  if (bs.def.group_by) {
    chips.push(`<button class="bases-chip" type="button" data-chip="group" title="取消分组">
      <span class="bases-chip__k">分组</span>${escapeHtml(colLabel(bs.def.group_by))}<span class="bases-chip__x">×</span></button>`);
  }
  if ((bs.def.tags || []).length) {
    chips.push(`<span class="bases-chip bases-chip--static"><span class="bases-chip__k">标签</span>${bs.def.tags.map((t) => `#${escapeHtml(t)}`).join(' ')}</span>`);
  }
  if (bs.def.folder) {
    chips.push(`<span class="bases-chip bases-chip--static"><span class="bases-chip__k">目录</span>${escapeHtml(bs.def.folder)}</span>`);
  }
  dom.chips.innerHTML = chips.join('');
  dom.chips.classList.toggle('is-empty', !chips.length);
  dom.chips.style.display = chips.length ? '' : 'none';
  for (const btn of $all('[data-chip]', dom.chips)) {
    btn.addEventListener('click', () => {
      const kind = btn.dataset.chip;
      if (!bs.def) return;
      if (kind === 'search') { bs.def.search = ''; dom.search.value = ''; query().catch(reportError); }
      else if (kind === 'sort') { bs.def.sort = []; persistDef().catch(reportError); query().catch(reportError); }
      else if (kind === 'group') { bs.def.group_by = ''; dom.group.value = ''; persistDef().catch(reportError); query().catch(reportError); }
    });
  }
}

/* ------------------------------------------------------------------ 渲染：内容 */
function renderContent() {
  if (!dom) return;
  const result = bs.result;
  if (!result || !result.rows) { renderEmpty(); return; }
  if (!result.rows.length) { renderEmpty('没有匹配的笔记', true); return; }

  // 用 bs.def.mode（当前选择）而不是 result.mode（上次查询时的快照）：
  // 切模式只重渲染、不重查，读 result 会一直停在旧模式。
  const mode = bs.def?.mode || result.mode || 'table';
  if (mode === 'cards') return renderCards(result);
  if (mode === 'list') return renderListMode(result);
  renderTable(result);
}

function renderEmpty(message) {
  const actions = message ? '' : `
    <div class="bases-empty__actions">
      <button class="btn btn--mini btn--primary" data-act="ai">用一句话建视图</button>
      <button class="btn btn--mini" data-act="new">手动新建</button>
      <button class="btn btn--mini" data-act="template">从模板开始</button>
    </div>`;
  dom.content.innerHTML = `<div class="bases-empty">
    <h3>${escapeHtml(message || '还没有视图')}</h3>
    ${message ? '' : `<p>视图把笔记的 frontmatter 变成表格/卡片：按标签、目录、属性筛选，直接在格子里改值。
      也可以让 AI 听懂一句话——「这周要交的项目，按截止日期排」。</p>`}
    ${actions}
  </div>`;
  for (const btn of $all('[data-act]', dom.content)) {
    if (btn.dataset.act === 'ai') attachAiChip(btn, { mode: 'openai' });
    btn.addEventListener('click', () => {
      const act = btn.dataset.act;
      if (act === 'ai') openAiDialog();
      else if (act === 'new') openNewDialog();
      else createFromTemplate();
    });
  }
}

function renderLoading() {
  if (!dom) return;
  dom.content.innerHTML = `<div class="bases-skeleton" aria-hidden="true">
    ${'<span class="bases-skeleton__row"></span>'.repeat(6)}
  </div>`;
}

function renderTable(result) {
  const cols = visibleColumns(result.columns || []);
  const sortMap = new Map((bs.def.sort || []).map((s) => [s.key, s.dir]));
  const head = cols.map((col) => {
    const dir = sortMap.get(col.key);
    const mark = dir === 'asc' ? '↑' : dir === 'desc' ? '↓' : '';
    return `<th data-key="${escapeHtml(col.key)}" data-type="${escapeHtml(col.type || 'text')}" title="单击排序：升序 → 降序 → 取消">
      <div class="bases-th">
        <span>${escapeHtml(col.label || col.key)}</span>
        <span class="bases-th__type">${typeLabel(col.type)}</span>
        <span class="bases-th__sort">${mark}</span>
        <button class="bases-th__menu" type="button" data-menu-key="${escapeHtml(col.key)}"
                title="列菜单" aria-label="列菜单">⋯</button>
      </div></th>`;
  }).join('');

  const groups = groupRows(result);
  const body = groups.map((group) => {
    const headRow = group.label === null ? '' :
      `<tr class="is-group"><td colspan="${cols.length}"><div class="bases-group-head">${escapeHtml(group.label)} · ${group.rows.length}</div></td></tr>`;
    const rows = group.rows.map((row) => {
      const cells = cols.map((col) => {
        const cls = col.key === 'title' ? 'is-title' : '';
        return `<td class="${cls}" data-path="${escapeHtml(row.path)}" data-key="${escapeHtml(col.key)}"
          data-type="${escapeHtml(col.type || 'text')}">
          ${cellHtml(row, col)}</td>`;
      }).join('');
      return `<tr>${cells}</tr>`;
    }).join('');
    return headRow + rows;
  }).join('');

  dom.content.innerHTML = `<table class="bases-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>` +
    (result.returned < result.total ? `<div class="bases-more"><button class="btn btn--mini" id="bases-more">加载更多（还有 ${result.total - result.returned} 篇）</button></div>` : '');

  for (const th of $all('th[data-key]', dom.content)) {
    th.addEventListener('click', () => toggleSort(th.dataset.key));
  }
  for (const btn of $all('.bases-th__menu', dom.content)) {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();          // 不触发表头排序
      e.preventDefault();
      showColumnMenu(btn, btn.dataset.menuKey);
    });
  }
  for (const td of $all('td[data-path]', dom.content)) {
    td.addEventListener('click', (e) => onCellClick(td, e));
  }
  const more = $('#bases-more', dom.content);
  if (more) more.addEventListener('click', () => {
    bs.offset = bs.result.returned || 0;
    query(true).catch(reportError);
  });
}

function groupRows(result) {
  if (!result.group_by || !result.groups || !result.groups.length) {
    return [{ label: null, rows: result.rows }];
  }
  const buckets = new Map();
  for (const row of result.rows) {
    const raw = row.values[result.group_by];
    const label = raw === null || raw === undefined || raw === '' || (Array.isArray(raw) && !raw.length)
      ? '（空）'
      : Array.isArray(raw) ? raw.join(', ') : String(raw);
    if (!buckets.has(label)) buckets.set(label, []);
    buckets.get(label).push(row);
  }
  const order = new Map((result.groups || []).map((g, index) => [g.label, index]));
  return [...buckets.entries()]
    .sort((a, b) => (order.get(a[0]) ?? 99) - (order.get(b[0]) ?? 99))
    .map(([label, rows]) => ({ label, rows }));
}

function typeLabel(type) {
  return { number: '#', date: '📅', checkbox: '☑', list: '⋯', text: 'Aa' }[type] || '';
}

function formatValue(value, type) {
  if (value === null || value === undefined || value === '') return '';
  if (Array.isArray(value)) return value.join(', ');
  if (type === 'date' && typeof value === 'string') return value.slice(0, 16).replace('T', ' ');
  if (type === 'number' && typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000);
  }
  if (typeof value === 'boolean') return value ? '是' : '否';
  return String(value);
}

function cellHtml(row, col) {
  const value = row.values[col.key];
  const empty = value === null || value === undefined || value === '' || (Array.isArray(value) && !value.length);
  if (col.type === 'checkbox' && !empty) {
    return `<div class="bases-cell bases-cell--check ${value ? 'is-on' : ''}">${value ? '☑' : '☐'}</div>`;
  }
  if (Array.isArray(value)) {
    const tags = value.map((v) => `<span class="bases-tag">${escapeHtml(String(v))}</span>`).join('');
    return `<div class="bases-cell">${tags || '<span class="bases-cell is-empty">—</span>'}</div>`;
  }
  const text = formatValue(value, col.type);
  const cls = ['bases-cell', col.type === 'number' ? 'bases-cell--num' : '', empty ? 'is-empty' : '']
    .filter(Boolean).join(' ');
  return `<div class="${cls}">${empty ? '—' : escapeHtml(text)}</div>`;
}

function renderCards(result) {
  const cols = visibleColumns((result.columns || []).filter((c) => c.key !== 'title'));
  const html = result.rows.map((row) => {
    const props = cols.slice(0, 5).map((col) => {
      const text = formatValue(row.values[col.key], col.type);
      if (!text) return '';
      return `<span class="bases-card__prop">${escapeHtml(col.label || col.key)} <b>${escapeHtml(text)}</b></span>`;
    }).join('');
    return `<div class="bases-card" data-path="${escapeHtml(row.path)}">
      <div class="bases-card__title">${escapeHtml(row.title || row.path)}</div>
      <div class="bases-card__excerpt">${escapeHtml(row.excerpt || '（无正文）')}</div>
      <div class="bases-card__props">${props}</div>
    </div>`;
  }).join('');
  const more = result.returned < result.total
    ? `<div class="bases-more"><button class="btn btn--mini" id="bases-more">加载更多（还有 ${result.total - result.returned} 篇）</button></div>`
    : '';
  dom.content.innerHTML = `<div class="bases-cards">${html}</div>${more}`;
  for (const card of $all('.bases-card', dom.content)) {
    card.addEventListener('dblclick', () => openNote(card.dataset.path));
    card.addEventListener('click', () => openNote(card.dataset.path));
  }
  const btn = $('#bases-more', dom.content);
  if (btn) btn.addEventListener('click', () => { bs.offset = bs.result.returned; query(true).catch(reportError); });
}

function renderListMode(result) {
  const cols = visibleColumns((result.columns || []).filter((c) => c.key !== 'title')).slice(0, 3);
  const html = result.rows.map((row) => {
    const meta = cols.map((col) => formatValue(row.values[col.key], col.type)).filter(Boolean).join(' · ');
    return `<div class="bases-list__row" data-path="${escapeHtml(row.path)}">
      <span>${escapeHtml(row.title || row.path)}</span>
      <span class="bases-list__meta">${escapeHtml(meta)}</span>
    </div>`;
  }).join('');
  dom.content.innerHTML = `<div class="bases-listview">${html}</div>`;
  for (const row of $all('.bases-list__row', dom.content)) {
    row.addEventListener('click', () => openNote(row.dataset.path));
  }
}

function renderFoot() {
  if (!dom) return;
  const result = bs.result;
  if (!result) { dom.foot.innerHTML = ''; return; }
  const parts = [`命中 <b>${result.total}</b> 篇`, `显示 ${result.returned}`];
  const agg = result.aggregates || {};
  for (const col of result.columns || []) {
    const stats = agg[col.key];
    if (!stats || stats.sum === undefined) continue;
    parts.push(`${escapeHtml(col.label || col.key)} 合计 <b>${stats.sum}</b>`);
  }
  if (bs.def && bs.def.folder) parts.push(`目录 <code>${escapeHtml(bs.def.folder)}</code>`);
  if (bs.def && (bs.def.tags || []).length) parts.push(`标签 ${bs.def.tags.map((t) => `#${escapeHtml(t)}`).join(' ')}`);
  dom.toolbarMeta.textContent = bs.def && bs.def.mode === 'table' ? '单击表头排序' : '';
  dom.foot.innerHTML = parts.join(' <span class="bases-sep">·</span> ');
}

/* ------------------------------------------------------------------ 交互 */
function toggleSort(key) {
  if (!bs.def) return;
  const current = (bs.def.sort || []).find((s) => s.key === key);
  if (!current) bs.def.sort = [{ key, dir: 'asc' }];
  else if (current.dir === 'asc') bs.def.sort = [{ key, dir: 'desc' }];
  else bs.def.sort = [];
  persistDef().catch(reportError);
  query().catch(reportError);
}

function onCellClick(td, event) {
  if (td.classList.contains('is-title')) {
    openNote(td.dataset.path);
    return;
  }
  const key = td.dataset.key;
  const path = td.dataset.path;
  const col = (bs.result.columns || []).find((c) => c.key === key) || { key, type: 'text' };
  if (['path', 'folder', 'excerpt', 'mtime', 'size'].includes(key)) return;
  const row = bs.result.rows.find((r) => r.path === path);
  if (!row) return;

  if (col.type === 'checkbox') {
    commitCell(td, row, key, !row.values[key]);
    return;
  }
  if (td.querySelector('input')) return;

  const original = row.values[key];
  const text = Array.isArray(original) ? original.join(', ') : (original ?? '');
  const input = document.createElement('input');
  input.className = 'bases-cell-input';
  input.type = col.type === 'number' ? 'number' : col.type === 'date' ? 'date' : 'text';
  input.value = col.type === 'date' ? String(text).slice(0, 10) : String(text);
  const listId = `bases-suggest-${key.replace(/[^\w-]/g, '')}`;
  if (col.type === 'text' && bs.schema) {
    const meta = (bs.schema.keys || []).find((k) => k.key === key);
    if (meta && meta.values && meta.values.length) {
      input.setAttribute('list', listId);
      ensureDatalist(listId, meta.values.map((v) => v.value));
    }
  }
  td.innerHTML = '';
  td.appendChild(input);
  input.focus();
  input.select();

  let done = false;
  const finish = (commit) => {
    if (done) return;
    done = true;
    if (commit && input.value !== String(text)) {
      const value = col.type === 'number'
        ? (input.value === '' ? null : Number(input.value))
        : input.value;
      commitCell(td, row, key, value);
    } else {
      td.innerHTML = cellHtml(row, col);
    }
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  input.addEventListener('blur', () => finish(true));
}

function ensureDatalist(id, values) {
  let list = document.getElementById(id);
  if (!list) {
    list = document.createElement('datalist');
    list.id = id;
    document.body.appendChild(list);
  }
  list.innerHTML = values.map((v) => `<option value="${escapeHtml(String(v))}"></option>`).join('');
}

async function commitCell(td, row, key, value) {
  const col = (bs.result.columns || []).find((c) => c.key === key) || { key, type: 'text' };
  td.innerHTML = '<div class="bases-cell bases-cell--saving">保存中…</div>';
  try {
    const res = await api.put('/api/views/cell', { path: row.path, key, value });
    row.values[key] = res.value;
    td.innerHTML = cellHtml(row, col);
    td.classList.add('bases-cell--flash');
    setTimeout(() => { td.classList.remove('bases-cell--flash'); }, 720);
    renderFoot();
  } catch (err) {
    td.innerHTML = cellHtml(row, col);
    toast(`写入失败：${err.message}`, 'error');
  }
}

function openNote(path) {
  closeBases();
  emit('open-note', path);
}

async function persistDef() {
  if (!bs.def || !bs.slug) return;
  bs.dirty = false;
  try {
    const saved = await api.put(`/api/views/${encodeURIComponent(bs.slug)}`, { definition: bs.def });
    const item = bs.views.find((v) => v.slug === bs.slug);
    if (item) { item.definition = saved.definition; item.name = saved.definition.name; item.mode = saved.definition.mode; }
    renderHeadMeta();
  } catch (err) {
    toast(`视图保存失败：${err.message}`, 'error');
  }
}

/* ------------------------------------------------------------------ 弹窗 */
function hideModal() {
  if (dom) dom.modal.classList.add('hidden');
}

function showModal(html) {
  dom.modal.innerHTML = html;
  dom.modal.classList.remove('hidden');
  return dom.modal;
}

function openNewDialog() {
  const html = `<div class="bases-dialog">
    <h3>新建视图</h3>
    <div><label>名字</label><input id="bv-name" type="text" placeholder="项目进度" value=""></div>
    <div class="bases-dialog__grid">
      <div><label>目录（留空=全库）</label><input id="bv-folder" type="text" placeholder="projects"></div>
      <div><label>标签（逗号分隔）</label><input id="bv-tags" type="text" placeholder="project, 进行中"></div>
    </div>
    <div class="bases-dialog__grid">
      <div><label>展示方式</label>
        <select id="bv-mode"><option value="table">表格</option><option value="cards">卡片</option><option value="list">列表</option></select>
      </div>
      <div><label>每页条数</label><input id="bv-limit" type="number" min="1" max="2000" value="200"></div>
    </div>
    <div><label>列（逗号分隔，留空自动选）</label><input id="bv-columns" type="text" placeholder="title, status, due"></div>
    <div><label>筛选条件（可空）</label><input id="bv-where" type="text" placeholder="status != done and priority >= 2"></div>
    <div class="bases-dialog__hint">条件支持的运算符：= != &gt; &gt;= &lt; &lt;= contains in exists empty before after，用 and 连接。</div>
    <div class="bases-dialog__actions">
      <button class="btn btn--mini" data-close>取消</button>
      <button class="btn btn--primary btn--mini" id="bv-save">创建</button>
    </div>
  </div>`;
  showModal(html);
  const root = dom.modal;
  $('#bv-name', root).focus();
  $('[data-close]', root).addEventListener('click', hideModal);
  $('#bv-save', root).addEventListener('click', async () => {
    const name = $('#bv-name', root).value.trim();
    if (!name) { toast('请填视图名字', 'error'); return; }
    const definition = {
      name,
      folder: $('#bv-folder', root).value.trim(),
      tags: $('#bv-tags', root).value.split(/[,，]/).map((t) => t.trim().replace(/^#/, '')).filter(Boolean),
      mode: $('#bv-mode', root).value,
      limit: Number($('#bv-limit', root).value) || 200,
      columns: $('#bv-columns', root).value.split(/[,，]/).map((c) => c.trim()).filter(Boolean),
      where: $('#bv-where', root).value.trim(),
    };
    try {
      const saved = await api.post('/api/views', { definition });
      hideModal();
      await reloadList(saved.slug);
      toast('视图已创建', 'success');
    } catch (err) {
      toast(`创建失败：${err.message}`, 'error');
    }
  });
}

function openDefinitionDialog() {
  if (!bs.def) return;
  const json = JSON.stringify(bs.def, null, 2);
  showModal(`<div class="bases-dialog">
    <h3>视图定义（JSON）</h3>
    <div class="bases-dialog__hint">这是落盘到 <code>${escapeHtml(bs.slug)}.base</code> 的内容，可直接改。
      支持 key/op/value 条件、sort、group_by、columns。</div>
    <textarea id="bd-json" class="bases-dialog__json">${escapeHtml(json)}</textarea>
    <div class="bases-dialog__actions">
      <button class="btn btn--mini btn--danger" id="bd-delete">删除视图</button>
      <span class="bases-dialog__spacer"></span>
      <button class="btn btn--mini" data-close>取消</button>
      <button class="btn btn--primary btn--mini" id="bd-save">保存</button>
    </div>
  </div>`);
  const root = dom.modal;
  $('[data-close]', root).addEventListener('click', hideModal);
  $('#bd-save', root).addEventListener('click', async () => {
    let data;
    try { data = JSON.parse($('#bd-json', root).value); }
    catch (err) { toast(`JSON 不合法：${err.message}`, 'error'); return; }
    try {
      const saved = await api.put(`/api/views/${encodeURIComponent(bs.slug)}`, { definition: data });
      bs.def = saved.definition;
      hideModal();
      await reloadList(bs.slug);
      toast('定义已保存', 'success');
    } catch (err) { toast(`保存失败：${err.message}`, 'error'); }
  });
  $('#bd-delete', root).addEventListener('click', async () => {
    const ok = await askConfirm({ title: '删除视图', message: `确定删除「${bs.def.name}」？只删视图定义，笔记不受影响。`, confirmText: '删除', danger: true });
    if (!ok) return;
    try {
      await api.del(`/api/views/${encodeURIComponent(bs.slug)}`);
      hideModal();
      bs.slug = null;
      await reloadList();
      toast('已删除', 'success');
    } catch (err) { toast(`删除失败：${err.message}`, 'error'); }
  });
}

function openAiDialog() {
  showModal(`<div class="bases-dialog">
    <h3>用一句话建视图</h3>
    <div class="bases-dialog__hint">描述你想看的笔记，AI 会翻成筛选条件（只读取字段名，不会编造属性）。</div>
    <textarea id="ba-prompt" placeholder="例如：这周要交的项目，按截止日期排，只要没完成的"></textarea>
    <div id="ba-result"></div>
    <div class="bases-dialog__actions">
      <button class="btn btn--mini" data-close>取消</button>
      <button class="btn btn--primary btn--mini" id="ba-go">生成</button>
    </div>
  </div>`);
  const root = dom.modal;
  $('#ba-prompt', root).focus();
  $('[data-close]', root).addEventListener('click', hideModal);
  const btn = $('#ba-go', root);
  // 「生成」要填了描述才会请求模型
  attachAiChip(btn, { mode: 'openai', when: () => !!$('#ba-prompt', root).value.trim() });
  $('#ba-prompt', root).addEventListener('input', syncAiChips);
  btn.addEventListener('click', async () => {
    const prompt = $('#ba-prompt', root).value.trim();
    if (!prompt) { toast('先描述一下想看的笔记', 'error'); return; }
    btn.disabled = true;
    btn.textContent = '生成中…';
    try {
      const data = await api.post('/api/views/ai', { prompt });
      renderAiResult(root, data);
    } catch (err) {
      toast(`生成失败：${err.message}`, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = '生成';
    }
  });
}

function renderAiResult(root, data) {
  const def = data.definition;
  const preview = data.preview;
  const rows = (preview && preview.rows) || [];
  const previewHtml = rows.length
    ? `<div class="bases-preview">${rows.slice(0, 8).map((row) =>
        `<div class="bases-preview__row"><span>${escapeHtml(row.title)}</span>
         <span>${escapeHtml(row.path)}</span></div>`).join('')}</div>`
    : '<div class="bases-dialog__hint">预览为空——可能条件太严，或字段名不存在。</div>';
  $('#ba-result', root).innerHTML = `
    <div class="bases-dialog__explain">${escapeHtml(data.explain || '已生成视图定义')}</div>
    <div class="bases-dialog__hint">
      命中 <b>${preview ? preview.total : 0}</b> 篇 · 名字「${escapeHtml(def.name)}」
      · ${def.mode === 'cards' ? '卡片' : def.mode === 'list' ? '列表' : '表格'}
      · 条件 ${def.where.length} 条
    </div>
    ${previewHtml}
    <div class="bases-dialog__actions">
      <button class="btn btn--mini" data-close>放弃</button>
      <button class="btn btn--primary btn--mini" id="ba-save">保存并打开</button>
    </div>`;
  $('[data-close]', root).addEventListener('click', hideModal);
  $('#ba-save', root).addEventListener('click', async () => {
    try {
      const saved = await api.post('/api/views', { definition: def });
      hideModal();
      await reloadList(saved.slug);
      toast('视图已保存', 'success');
    } catch (err) { toast(`保存失败：${err.message}`, 'error'); }
  });
}

function createFromTemplate() {
  const templates = [
    { name: '全部笔记', mode: 'table', limit: 200 },
    { name: '最近修改', mode: 'table', sort: [{ key: 'mtime', dir: 'desc' }], limit: 50 },
    { name: '待办事项', mode: 'table', columns: ['title', 'status', 'due', 'priority'],
      where: [{ key: 'status', op: 'in', value: ['todo', 'doing', '进行中', '待办'] }],
      sort: [{ key: 'due', dir: 'asc' }] },
    { name: '未打标签', mode: 'list', tags: [], limit: 100 },
  ];
  // 选一个还没被占用的模板
  const exists = new Set(bs.views.map((v) => v.name));
  const pick = templates.find((t) => !exists.has(t.name)) || templates[0];
  api.post('/api/views', { definition: pick })
    .then((saved) => reloadList(saved.slug))
    .then(() => toast(`已创建「${pick.name}」`, 'success'))
    .catch(reportError);
}
