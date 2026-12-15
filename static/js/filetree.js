/* 文件树：渲染 + 新建/改名/移动/删除（走 API，WS 事件即时同步，P0-7）。
 * 行内悬浮按钮与右键菜单共用同一组动作函数。 */

import { api, reportError, fetchAuthedBlobUrl } from './api.js';
import { state, emit, on } from './state.js';
import { toast, confirmDialog, copyPath, $, escapeHtml, placeBeside, animateHeight } from './utils.js';
import { askText } from './dialog.js';
import { showContextMenu } from './contextmenu.js';
import { scanUnreviewed, invalidate } from './provenance.js';
import { openVaultPicker } from './vaultswitch.js';

const expandedDirs = new Set();
let treeEl = null;
let lastTree = [];
let onlyUnreviewed = false;
let unreviewedPaths = new Set();
let scanning = false;
let scanMeta = null;
let scanSeq = 0;
let treeLoaded = false;   // 首次加载前展示骨架，避免空白闪一下

function icon(id) {
  return `<svg class="icon" aria-hidden="true"><use href="#${id}"/></svg>`;
}

function skeletonHtml(rows = 6) {
  return `<div class="panel-skeleton" aria-hidden="true">${
    '<span class="panel-skeleton__row"></span>'.repeat(rows)}</div>`;
}

/** 图片缩略图地址（服务端会做格式转换/消毒）。 */
function thumbUrl(path) {
  return '/api/preview/thumb?path=' + encodeURIComponent(path);
}

/* 被截断的文件名：悬停时用气泡显示完整路径，靠近窗口边缘时自动翻到另一侧。
   文件名显示完整时不弹气泡，沿用 name 上的原生 title。 */
let nameTip = null;
let nameTipTimer = null;

function hideNameTip() {
  clearTimeout(nameTipTimer);
  nameTipTimer = null;
  if (!nameTip) return;
  nameTip.remove();
  nameTip = null;
}

function initNameTips() {
  const entering = (e) => e.target.closest('.tree-row__name');
  const leaving = (el, e) => !el || el === e.relatedTarget || el.contains(e.relatedTarget);
  treeEl.addEventListener('pointerover', (e) => {
    const name = entering(e);
    if (leaving(name, e)) return;
    hideNameTip();
    if (name.scrollWidth <= name.clientWidth) return;  // 没有被截断：继续用原生 title
    // 气泡显示期间去掉原生 title，避免两个提示叠在一起；移开后在 pointerout 里恢复
    name.removeAttribute('title');
    nameTipTimer = setTimeout(() => {
      nameTipTimer = null;
      if (!name.isConnected || name.scrollWidth <= name.clientWidth) return;
      const tip = document.createElement('div');
      tip.className = 'tree-name-tip';
      tip.setAttribute('role', 'tooltip');
      tip.textContent = name.closest('.tree-row').dataset.path;
      document.body.appendChild(tip);
      placeBeside(tip, name, { side: 'bottom', align: 'start', gap: 4, pad: 8 });
      tip.classList.add('is-visible');
      nameTip = tip;
    }, 200);
  });
  treeEl.addEventListener('pointerout', (e) => {
    const name = entering(e);
    if (leaving(name, e)) return;
    hideNameTip();
    const path = name.closest('.tree-row')?.dataset.path;
    if (path && !name.title) name.title = path;
  });
  // 点击、滚动、窗口尺寸变化之后气泡会脱离它所指的那一行，直接收起
  treeEl.addEventListener('pointerdown', hideNameTip, true);
  document.addEventListener('scroll', hideNameTip, true);
  window.addEventListener('resize', hideNameTip);
}

export function initFiletree() {
  treeEl = $('#filetree');
  initNameTips();
  const filterBtn = $('#btn-unreviewed-filter');
  if (filterBtn) filterBtn.addEventListener('click', () => toggleUnreviewedFilter());
  on('provenance-updated', ({ path } = {}) => {
    if (!onlyUnreviewed) return;
    invalidate(path);
    refreshTree();
  });
  on('ws:updated', ({ path } = {}) => {
    if (!onlyUnreviewed) return;
    invalidate(path);
    refreshTree();
  });
  return refreshTree();
}

async function toggleUnreviewedFilter() {
  onlyUnreviewed = !onlyUnreviewed;
  if (!onlyUnreviewed) {
    scanSeq += 1;  // 丢弃仍在途的扫描结果
    scanning = false;
    unreviewedPaths = new Set();
    scanMeta = null;
    syncFilterButton();
    renderCurrentTree();
    return;
  }
  syncFilterButton();
  await applyUnreviewedScan(true);
  renderCurrentTree();
}

function collectNotePaths(nodes, out = []) {
  for (const node of nodes || []) {
    if (node.type === 'note') out.push(node.path);
    else if (node.children) collectNotePaths(node.children, out);
  }
  return out;
}

async function applyUnreviewedScan(force = false) {
  const seq = ++scanSeq;
  scanning = true;
  syncFilterButton();
  try {
    const result = await scanUnreviewed(collectNotePaths(lastTree), { force });
    if (seq !== scanSeq || !onlyUnreviewed) return;
    unreviewedPaths = result.paths;
    scanMeta = result;
    expandDirsFor(lastTree);
  } catch (err) {
    if (seq !== scanSeq) return;
    unreviewedPaths = new Set();
    scanMeta = null;
    reportError(err);
  } finally {
    if (seq === scanSeq) {
      scanning = false;
      syncFilterButton();
    }
  }
}

function syncFilterButton() {
  const btn = $('#btn-unreviewed-filter');
  if (!btn) return;
  btn.classList.toggle('btn--active', onlyUnreviewed);
  btn.setAttribute('aria-pressed', String(onlyUnreviewed));
  if (scanning) {
    btn.textContent = '筛选中…';
    btn.title = '正在读取各笔记的溯源状态';
    return;
  }
  btn.textContent = onlyUnreviewed ? `未审 ${unreviewedPaths.size}` : '未审';
  const parts = ['只看 Agent 改写且尚未审阅的笔记'];
  if (onlyUnreviewed && scanMeta) {
    parts.push(`已检查 ${scanMeta.scanned}/${scanMeta.total} 篇`);
    if (scanMeta.truncated) parts.push('超过上限，仅检查前 500 篇');
  }
  btn.title = parts.join('；');
}

/**
 * 展开祖先目录并滚动定位到某路径（智能体「打开文件夹 / 定位附件」用）。
 * 目录用 open-folder 事件触发，路径为 vault 相对路径。
 */
export async function revealPath(path) {
  const rel = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '');
  if (!rel || !treeEl) return;
  const parts = rel.split('/');
  for (let i = 1; i <= parts.length; i += 1) expandedDirs.add(parts.slice(0, i).join('/'));
  await refreshTree();
  const row = treeEl.querySelector(`.tree-row[data-path="${CSS.escape(rel)}"]`);
  if (!row) return;
  row.scrollIntoView({ block: 'center' });
  row.classList.add('tree-row--reveal');
  window.setTimeout(() => row.classList.remove('tree-row--reveal'), 2400);
}

export async function refreshTree() {
  if (!treeEl) return;
  if (!treeLoaded) treeEl.innerHTML = skeletonHtml();
  try {
    const tree = await api.get('/api/tree');
    lastTree = Array.isArray(tree) ? tree : [];
    treeLoaded = true;
    if (onlyUnreviewed) await applyUnreviewedScan();
    renderCurrentTree();
  } catch (err) {
    reportError(err);
    // 已有内容时保留旧树，只在首次加载失败时给面板内错误态（含重试）
    if (!treeLoaded) renderTreeError(err);
  }
}

function renderTreeError(err) {
  treeEl.innerHTML = `
    <div class="panel-empty panel-empty--block">
      <span>文件树加载失败：${escapeHtml(err && err.message ? err.message : String(err))}</span>
      <button type="button" class="btn btn--mini" data-act="retry">重试</button>
    </div>`;
  treeEl.querySelector('[data-act="retry"]')?.addEventListener('click', () => {
    refreshTree();
  });
}

function renderCurrentTree() {
  if (!treeEl) return;
  hideNameTip();
  treeEl.innerHTML = '';
  if (!lastTree.length) {
    treeEl.innerHTML = `
      <div class="panel-empty panel-empty--block panel-empty--action">
        <span>该文件夹为空。它已是知识库根目录，Kwey 只在其内部读写。</span>
        <button id="btn-switch-vault" class="btn btn--mini" type="button">选择其他文件夹…</button>
      </div>`;
    treeEl.querySelector('#btn-switch-vault')?.addEventListener('click', () => {
      openVaultPicker().catch(reportError);
    });
    return;
  }
  const rendered = renderNodes(lastTree, treeEl, onlyUnreviewed);
  if (onlyUnreviewed && rendered === 0) {
    treeEl.innerHTML = '<div class="panel-empty panel-empty--block">没有 Agent 改写未审的笔记</div>';
  }
}

/** 过滤模式下自动展开含未审笔记的目录，避免结果藏在折叠目录里。 */
function expandDirsFor(nodes) {
  let has = false;
  for (const node of nodes || []) {
    if (node.type === 'note') {
      if (unreviewedPaths.has(node.path)) has = true;
    } else if (node.children && expandDirsFor(node.children)) {
      expandedDirs.add(node.path);
      has = true;
    }
  }
  return has;
}

function renderNodes(nodes, container, filtered = false) {
  let rendered = 0;
  for (const node of nodes) {
    if (filtered && node.type !== 'dir' && !unreviewedPaths.has(node.path)) continue;

    const wrap = document.createElement('div');
    wrap.className = 'tree-node';
    const row = document.createElement('div');
    row.className = `tree-row${node.path === state.activePath ? ' tree-row--active' : ''}`;
    // 筛选态下给待审笔记加标记类（左侧告警色指示条）
    if (filtered && unreviewedPaths.has(node.path)) row.classList.add('tree-row--unreviewed');
    row.dataset.path = node.path;
    row.dataset.type = node.type;

    const iconEl = document.createElement('span');
    iconEl.className = 'tree-row__icon';
    if (node.type === 'image') {
      // 图片行用缩略图代替通用文件图标；加载失败（无解码器）时回退文件图标
      iconEl.classList.add('tree-row__icon--thumb');
      const thumb = document.createElement('img');
      thumb.className = 'tree-row__thumb';
      thumb.loading = 'lazy';
      thumb.alt = '';
      const fallbackIcon = () => {
        iconEl.classList.remove('tree-row__icon--thumb');
        iconEl.innerHTML = icon('i-file');
      };
      thumb.addEventListener('error', fallbackIcon, { once: true });
      fetchAuthedBlobUrl(thumbUrl(node.path)).then((url) => {
        if (!thumb.isConnected) { URL.revokeObjectURL(url); return; }
        thumb.addEventListener('load', () => URL.revokeObjectURL(url), { once: true });
        thumb.src = url;
      }).catch(fallbackIcon);
      iconEl.appendChild(thumb);
    } else {
      iconEl.innerHTML = icon(node.type === 'dir'
        ? (expandedDirs.has(node.path) ? 'i-folder-open' : 'i-folder')
        : (node.type === 'note' ? 'i-file' : 'i-download'));
    }
    const name = document.createElement('span');
    name.className = 'tree-row__name';
    name.textContent = node.name;
    name.title = node.path;
    const actions = document.createElement('span');
    actions.className = 'tree-row__actions';
    buildActions(actions, node);
    row.appendChild(iconEl);
    row.appendChild(name);
    if (node.type !== 'note' && node.type !== 'image' && node.index_state) {
      const badge = document.createElement('span');
      badge.className = 'tree-row__badge';
      badge.textContent = '未全索引';
      badge.title = node.index_detail || '该文件未被完整索引；仍可预览与下载';
      row.appendChild(badge);
    }
    row.appendChild(actions);
    wrap.appendChild(row);

    row.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      showContextMenu(e.clientX, e.clientY, nodeMenuItems(node));
    });

    if (node.type === 'dir') {
      const children = document.createElement('div');
      children.className = `tree-children${expandedDirs.has(node.path) ? '' : ' collapsed'}`;
      const childCount = node.children && node.children.length
        ? renderNodes(node.children, children, filtered)
        : 0;
      if (filtered && childCount === 0) continue;  // 无未审后代：整目录隐藏
      rendered += childCount;
      wrap.appendChild(children);
      row.addEventListener('click', (e) => {
        if (e.target.closest('.tree-row__actions')) return;
        toggleDir(node.path, children, iconEl);
      });
      // 拖放目标：目录（移动）
      row.addEventListener('dragover', (e) => { e.preventDefault(); row.style.outline = '1px dashed var(--accent)'; });
      row.addEventListener('dragleave', () => { row.style.outline = ''; });
      row.addEventListener('drop', async (e) => {
        e.preventDefault();
        row.style.outline = '';
        const src = e.dataTransfer.getData('text/kwey-path');
        if (!src || src === node.path) return;  // 根级笔记同样可拖入目录
        try {
          const res = await api.post('/api/files/move', { path: src, new_dir: node.path });
          toast(`已移动到 ${res.new_path}（重写链接 ${res.rewritten_links} 处）`, 'success');
          emit('tree-refresh');
        } catch (err) { reportError(err); }
      });
    } else {
      rendered += 1;
      row.addEventListener('click', (e) => {
        if (e.target.closest('.tree-row__actions')) return;
        if (node.type === 'note') emit('open-note', node.path);
        else emit('open-file', node.path);
      });
      row.draggable = true;
      row.addEventListener('dragstart', (e) => {
        e.dataTransfer.setData('text/kwey-path', node.path);
      });
    }
    container.appendChild(wrap);
  }
  return rendered;
}

function toggleDir(path, childrenEl, iconEl) {
  const open = !expandedDirs.has(path);
  if (open) expandedDirs.add(path);
  else expandedDirs.delete(path);
  // 高度过渡：收起时等过渡结束再加回 .collapsed（折叠的目录仍然不占布局）
  animateHeight(childrenEl, open, () => childrenEl.classList.toggle('collapsed', !open));
  // 展开时的淡入只由 toggle 触发，整树重绘时不闪
  childrenEl.classList.remove('is-expanding');
  if (open) {
    void childrenEl.offsetWidth;
    childrenEl.classList.add('is-expanding');
  }
  iconEl.innerHTML = icon(open ? 'i-folder-open' : 'i-folder');
}

/* ------------------------------------------------------------------ 共享动作（悬浮按钮 + 右键菜单） */
async function createNoteIn(dir) {
  const name = await askText({
    title: '新建笔记',
    label: dir ? `在「${dir}」下创建（名称可含子目录）` : '笔记名称（可含子目录，如 notes/读书/随笔）',
    placeholder: '未命名',
    confirmText: '创建',
  });
  if (!name) return;
  try {
    const res = await api.post('/api/files/create-note', { dir, name });
    if (dir) expandedDirs.add(dir);
    emit('tree-refresh');
    emit('open-note', res.path);
  } catch (err) { reportError(err); }
}

async function createDirIn(dir) {
  const name = await askText({
    title: '新建目录',
    label: dir ? `在「${dir}」下创建子目录` : '目录名称（可含父目录）',
    confirmText: '创建',
  });
  if (!name) return;
  try {
    await api.post('/api/files/create-dir', { dir, name });
    if (dir) expandedDirs.add(dir);
    emit('tree-refresh');
  } catch (err) { reportError(err); }
}

/** 在系统资源管理器中打开文件夹，或选中文件（reveal=true）。 */
async function revealInExplorer(node, reveal) {
  try {
    await api.post('/api/system/open-external', { path: node.path, reveal: Boolean(reveal) });
    toast(reveal ? '已在资源管理器中定位该文件' : '已在资源管理器中打开文件夹', 'success');
  } catch (err) { reportError(err); }
}

async function renameNode(node) {  const newName = await askText({
    title: '改名',
    label: `将「${node.name}」改名为`,
    value: node.name,
    confirmText: '改名',
  });
  if (!newName || newName === node.name) return;
  try {
    const res = await api.post('/api/files/rename', { path: node.path, new_name: newName });
    toast(`已改名（重写链接 ${res.rewritten_links} 处）`, 'success');
    emit('tree-refresh');
    if (node.type === 'note') emit('note-moved-locally', { old: node.path, newPath: res.new_path });
  } catch (err) { reportError(err); }
}

async function deleteNode(node) {
  const ok = await confirmDialog(`「${node.name}」将移入 .trash/ 回收站，可随时恢复。`, {
    title: '删除', danger: true, confirmText: '移入回收站',
  });
  if (!ok) return;
  try {
    if (node.type === 'note') await api.del('/api/note', { path: node.path });
    else await api.del('/api/files/dir', { path: node.path, confirm: 1 });
    toast('已移入回收站 .trash/', 'success');
    emit('tree-refresh');
    if (node.type === 'note') emit('note-deleted', { path: node.path });
  } catch (err) { reportError(err); }
}

function buildActions(box, node) {
  const mk = (iconId, title, fn) => {
    const b = document.createElement('button');
    b.className = 'btn btn--mini';
    b.innerHTML = icon(iconId);
    b.title = title;
    b.setAttribute('aria-label', title);
    b.addEventListener('click', (e) => { e.stopPropagation(); fn(); });
    box.appendChild(b);
  };
  if (node.type === 'dir') {
    mk('i-plus', '新建笔记', () => createNoteIn(node.path));
    mk('i-folder-plus', '新建子目录', () => createDirIn(node.path));
  }
  mk('i-edit', '改名', () => renameNode(node));
  mk('i-trash', '删除', () => deleteNode(node));
}

function nodeMenuItems(node) {
  if (node.type === 'dir') {
    return [
      { label: '新建笔记', icon: 'i-plus', run: () => createNoteIn(node.path) },
      { label: '新建子目录', icon: 'i-folder-plus', run: () => createDirIn(node.path) },
      { sep: true },
      { label: '在资源管理器中打开', icon: 'i-external', run: () => revealInExplorer(node, false) },
      { sep: true },
      { label: '作为对话上下文', icon: 'i-spark', run: () => emit('chat-context', { path: node.path, kind: 'dir' }) },
      { sep: true },
      { label: '改名', icon: 'i-edit', run: () => renameNode(node) },
      { label: '删除', icon: 'i-trash', danger: true, run: () => deleteNode(node) },
    ];
  }
  const items = [
    node.type === 'note'
      ? { label: '打开', icon: 'i-file', run: () => emit('open-note', node.path) }
      : { label: '预览', icon: 'i-file', run: () => emit('open-file', node.path) },
    { label: '在资源管理器中打开', icon: 'i-external', run: () => revealInExplorer(node, true) },
    { label: '作为对话上下文', icon: 'i-spark', run: () => emit('chat-context', { path: node.path, kind: 'note' }) },
  ];
  if (node.type === 'note') {
    items.push({ label: '在右屏打开', icon: 'i-panel-right', run: () => emit('open-in-pane', { pane: 'secondary', path: node.path }) });
  } else {
    items.push({
      label: '下载',
      icon: 'i-download',
      run: () => {
        const url = '/file/' + node.path.split('/').map(encodeURIComponent).join('/');
        const a = document.createElement('a');
        a.href = url;
        a.download = node.name;
        document.body.appendChild(a);
        a.click();
        a.remove();
      },
    });
  }
  items.push(
    { sep: true },
    { label: '改名', icon: 'i-edit', run: () => renameNode(node) },
    { label: '复制路径', icon: 'i-copy', run: () => copyPath(node.path) },
    { sep: true },
    { label: '删除', icon: 'i-trash', danger: true, run: () => deleteNode(node) },
  );
  return items;
}
