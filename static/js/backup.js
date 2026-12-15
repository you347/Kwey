/* 整库备份与恢复：设置页「文件与目录」分组下的自注册卡片。
 *
 * - 备份：POST /api/backup 生成 zip（存用户数据目录，不进 vault）；
 * - 列表：GET /api/backup（清单元数据、时间、大小、合法性）；
 * - 恢复：二次确认后 POST /api/backup/restore {name, confirm:true}；
 * - 下载：带令牌 fetch 成 blob 再触发 <a download>（GET 需要令牌）；
 * - 从文件恢复：上传 zip → POST /api/backup/restore-upload（FormData + confirm）。
 * 恢复成功后整页 reload：整库内容已更换，编辑器缓冲、标签与搜索状态全部作废。
 */

import { api, fetchAuthedBlobUrl, authHeaders, renewToken } from './api.js';
import { toast } from './utils.js';
import { askConfirm } from './dialog.js';
import { registerSection } from './settings/registry.js';

export const SECTION_ID = 'backup-section';

let initialized = false;
let mountEl = null;
let listEl = null;
let dirEl = null;
let statusEl = null;
let fileInput = null;
let busy = false;
let items = [];
let backupDir = '';
let statusText = '读取中…';

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function formatSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function formatTime(text) {
  if (!text) return '—';
  const d = new Date(text);
  if (Number.isNaN(d.getTime())) return String(text);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const KIND_LABEL = { manual: '手动备份', 'pre-restore': '恢复前自动备份', uploaded: '导入的备份' };

function setStatus(text) {
  statusText = text;
  if (statusEl) statusEl.textContent = text;
}

function setBusy(next, text) {
  busy = Boolean(next);
  if (text !== undefined) setStatus(text);
  if (mountEl) {
    mountEl.querySelectorAll('button').forEach((btn) => { btn.disabled = busy; });
  }
  if (!busy) renderList();
}

/** 上传恢复：FormData 无法走 api.request 的 JSON 分支，这里手工带令牌并 401 续签重放。 */
async function uploadRestore(file) {
  const form = new FormData();
  form.append('file', file, file.name || 'backup.zip');
  form.append('confirm', 'true');
  const once = () => fetch('/api/backup/restore-upload', {
    method: 'POST', headers: authHeaders(), body: form,
  });
  let res = await once();
  if (res.status === 401 && await renewToken()) res = await once();
  let payload;
  try { payload = await res.json(); } catch { payload = null; }
  if (!res.ok || !payload || payload.code !== 0) {
    const message = (payload && (payload.message || payload.detail)) || `请求失败 (${res.status})`;
    throw new Error(message);
  }
  return payload.data;
}

function renderList() {
  if (!listEl) return;
  listEl.textContent = '';
  if (dirEl) dirEl.textContent = backupDir ? `备份目录：${backupDir}` : '';
  if (!items.length) {
    listEl.appendChild(el('p', 'backup-empty', '还没有备份。点击「立即备份」生成第一份整库备份。'));
    return;
  }
  items.forEach((item) => {
    const row = el('div', 'backup-item');
    row.dataset.name = item.name || '';
    row.dataset.kind = item.kind || 'manual';

    const main = el('div', 'backup-item__main');
    const title = el('div', 'backup-item__title');
    title.appendChild(el('span', 'backup-item__name', item.name || ''));
    title.appendChild(el('span', `backup-tag backup-tag--${item.kind || 'manual'}`, KIND_LABEL[item.kind] || item.kind || '备份'));
    if (item.valid === false) title.appendChild(el('span', 'backup-tag backup-tag--bad', '无效'));
    main.appendChild(title);

    const bits = [];
    bits.push(formatTime(item.created_at || item.modified_at));
    if (item.file_count != null) bits.push(`${item.file_count} 个文件`);
    if (item.size_bytes != null) bits.push(formatSize(item.size_bytes));
    if (item.app_version) bits.push(`v${item.app_version}`);
    main.appendChild(el('div', 'backup-item__meta', bits.join(' · ')));
    if (item.valid === false && item.error) {
      main.appendChild(el('div', 'backup-item__error', item.error));
    }
    row.appendChild(main);

    const actions = el('div', 'backup-item__actions');
    const restoreBtn = el('button', 'btn btn--ghost backup-item__btn', '恢复');
    restoreBtn.type = 'button';
    restoreBtn.dataset.action = 'restore';
    restoreBtn.disabled = busy || item.valid === false;
    restoreBtn.title = item.valid === false ? '备份文件无效，无法恢复' : '恢复前会自动备份当前状态';
    actions.appendChild(restoreBtn);

    const downloadBtn = el('button', 'btn btn--ghost backup-item__btn', '下载');
    downloadBtn.type = 'button';
    downloadBtn.dataset.action = 'download';
    downloadBtn.disabled = busy || item.valid === false;
    actions.appendChild(downloadBtn);
    row.appendChild(actions);
    listEl.appendChild(row);
  });
}

export async function refreshBackupList() {
  if (!mountEl) return;
  try {
    const data = await api.get('/api/backup');
    items = Array.isArray(data.items) ? data.items : [];
    backupDir = data.dir || '';
    if (!busy) setStatus(items.length ? `共 ${items.length} 份备份` : '还没有备份');
  } catch (err) {
    items = [];
    backupDir = '';
    if (!busy) setStatus(`读取备份列表失败：${err && err.message ? err.message : '未知错误'}`);
  }
  renderList();
}

async function createBackup() {
  if (busy) return;
  setBusy(true, '正在打包备份…');
  try {
    const item = await api.post('/api/backup', {});
    toast(`已创建备份：${item.name}`, 'success', 2200);
    await refreshBackupList();
    setBusy(false, `已创建备份：${item.name}（${item.file_count ?? '—'} 个文件，${formatSize(item.size_bytes)}）`);
  } catch (err) {
    const message = err && err.message ? err.message : '未知错误';
    setBusy(false, `备份失败：${message}`);
    toast(`备份失败：${message}`, 'error', 2600);
  }
}

async function restoreByName(item) {
  if (busy) return;
  const name = item.name;
  const ok = await askConfirm({
    title: '用这个备份恢复知识库？',
    message: `将用「${name}」替换当前知识库里的所有用户文件（笔记、附件、模板、视图等）。\n`
      + '恢复前会自动创建一份当前状态的「恢复前自动备份」；索引会重建，恢复完成后界面自动刷新。',
    confirmText: '确认恢复',
    danger: true,
  });
  if (!ok) return;
  setBusy(true, `正在恢复：${name}（先备份当前状态，再换入文件并重建索引）…`);
  try {
    const data = await api.post('/api/backup/restore', { name, confirm: true });
    const message = `恢复完成：${data.restored_files} 个文件，${data.note_count ?? '—'} 篇笔记；恢复前备份 ${data.backup}`;
    setStatus(message);
    toast('恢复完成，正在刷新界面…', 'success', 2000);
    setTimeout(() => window.location.reload(), 700);
  } catch (err) {
    const message = err && err.message ? err.message : '未知错误';
    setBusy(false, `恢复失败：${message}`);
    toast(`恢复失败：${message}`, 'error', 3000);
  }
}

async function downloadItem(item) {
  if (busy) return;
  try {
    const url = `/api/backup/file?name=${encodeURIComponent(item.name)}`;
    const blobUrl = await fetchAuthedBlobUrl(url);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = item.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(blobUrl), 4000);
  } catch (err) {
    toast(`下载失败：${err && err.message ? err.message : '未知错误'}`, 'error', 2600);
  }
}

async function restoreFromFile(file) {
  if (busy || !file) return;
  if (!/\.zip$/i.test(file.name || '')) {
    toast('请选择 .zip 格式的 Kwey 备份文件', 'error', 2400);
    return;
  }
  const ok = await askConfirm({
    title: '用这个文件恢复知识库？',
    message: `将用「${file.name}」替换当前知识库里的所有用户文件。\n`
      + '恢复前会自动创建一份当前状态的「恢复前自动备份」；索引会重建，恢复完成后界面自动刷新。',
    confirmText: '确认恢复',
    danger: true,
  });
  if (!ok) return;
  setBusy(true, `正在上传并恢复：${file.name}…`);
  try {
    const data = await uploadRestore(file);
    setStatus(`恢复完成：${data.restored_files} 个文件，${data.note_count ?? '—'} 篇笔记`);
    toast('恢复完成，正在刷新界面…', 'success', 2000);
    setTimeout(() => window.location.reload(), 700);
  } catch (err) {
    const message = err && err.message ? err.message : '未知错误';
    setBusy(false, `从文件恢复失败：${message}`);
    toast(`从文件恢复失败：${message}`, 'error', 3000);
  } finally {
    if (fileInput) fileInput.value = '';
  }
}

function mount(elBody) {
  mountEl = elBody;
  const panel = el('div', 'backup-panel');
  panel.appendChild(el(
    'p',
    'backup-hint',
    '把整个知识库打包成 zip 备份（包含笔记、附件、模板、视图等用户文件）；不含索引、回收站、git 快照历史与模型凭据。'
      + '恢复会先自动备份当前状态，再替换用户文件并重建索引。',
  ));

  const actions = el('div', 'backup-actions');
  const createBtn = el('button', 'btn btn--primary', '立即备份');
  createBtn.type = 'button';
  createBtn.id = 'btn-backup-create';
  createBtn.addEventListener('click', () => { createBackup(); });

  const uploadBtn = el('button', 'btn btn--ghost', '从文件恢复…');
  uploadBtn.type = 'button';
  uploadBtn.id = 'btn-backup-upload';
  uploadBtn.addEventListener('click', () => { if (fileInput && !busy) fileInput.click(); });

  fileInput = el('input');
  fileInput.type = 'file';
  fileInput.id = 'backup-file-input';
  fileInput.accept = '.zip,application/zip';
  fileInput.hidden = true;
  fileInput.addEventListener('change', () => {
    const file = fileInput && fileInput.files && fileInput.files[0];
    if (file) restoreFromFile(file);
  });

  actions.append(createBtn, uploadBtn, fileInput);
  panel.appendChild(actions);

  dirEl = el('p', 'backup-dir');
  panel.appendChild(dirEl);
  statusEl = el('p', 'backup-status');
  statusEl.id = 'backup-status';
  statusEl.setAttribute('role', 'status');
  statusEl.setAttribute('aria-live', 'polite');
  panel.appendChild(statusEl);

  listEl = el('div', 'backup-list');
  listEl.id = 'backup-list';
  listEl.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target) return;
    const row = target.closest('.backup-item');
    const name = row && row.dataset ? row.dataset.name : '';
    const item = items.find((x) => x.name === name);
    if (!item) return;
    if (target.dataset.action === 'restore') restoreByName(item);
    else if (target.dataset.action === 'download') downloadItem(item);
  });
  panel.appendChild(listEl);

  elBody.appendChild(panel);
  setStatus(statusText);
  renderList();
}

export function initBackup() {
  if (initialized) return;
  initialized = true;
  registerSection({
    id: 'backup',
    group: 'files',
    domId: SECTION_ID,
    order: 30,
    title: '整库备份与恢复',
    description: '手动打包备份到用户数据目录；恢复前自动保留当前状态',
    mount,
    refresh: () => refreshBackupList(),
  });
}
