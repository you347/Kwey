/* 左栏「知识库」面板：最近 20 个知识库根目录，当前/缺失标记、点击切换、右键移除、注册新库。
 * 只消费 /api/vaults/recent 与 /api/vaults/forget，切换复用 vaultswitch 的 switchVault。 */

import { api } from './api.js';
import { on } from './state.js';
import { escapeHtml, toast } from './utils.js';
import { showContextMenu } from './contextmenu.js';
import { switchVault, openVaultPicker } from './vaultswitch.js';

let initialized = false;
let loaded = false;   // 首次加载前展示骨架

/** 时间格式化为本地 YYYY-MM-DD HH:mm；解析失败回退原串。 */
function formatTime(value) {
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

async function forgetVault(path) {
  try {
    await api.post('/api/vaults/forget', { path });
    await refreshVaultList();
  } catch (err) {
    toast(err && err.message ? err.message : '移除失败', 'error');
  }
}

/** 渲染一行的 DOM（含 data-path、当前/缺失徽标、时间、点击与右键）。 */
function renderItem(item, current) {
  const path = item.path || '';
  const isCurrent = path === current;
  const isMissing = item.exists === false;

  const el = document.createElement('div');
  el.className = 'panel-list__item vault-item';
  if (isCurrent) el.classList.add('vault-item--current');
  if (isMissing) el.classList.add('vault-item--missing');
  el.dataset.path = path;
  el.title = path;

  const badges = [
    isCurrent ? '<span class="vault-item__badge vault-item__badge--current">当前</span>' : '',
    isMissing ? '<span class="vault-item__badge vault-item__badge--missing">目录缺失</span>' : '',
  ].join('');
  el.innerHTML = `
    <span class="vault-item__body">
      <span class="vault-item__name">${escapeHtml(item.name || '')}</span>
      <span class="vault-item__path">${escapeHtml(path)}</span>
    </span>
    <span class="vault-item__side">
      ${badges}
      <span class="vault-item__time">${escapeHtml(formatTime(item.last_opened))}</span>
    </span>`;

  el.addEventListener('click', () => {
    if (isCurrent) { toast('已在当前知识库'); return; }
    if (isMissing) { toast('该知识库文件夹已不存在', 'error'); return; }
    switchVault(path).catch(() => {});
  });
  el.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    showContextMenu(e.clientX, e.clientY, [
      { label: '从最近列表移除', icon: 'i-close', danger: true, run: () => { forgetVault(path); } },
    ]);
  });
  return el;
}

/** 拉取并渲染最近知识库列表；DOM 缺失时静默返回。 */
export async function refreshVaultList() {
  const box = document.querySelector('#vault-list');
  if (!box) return;
  if (!loaded) {
    box.innerHTML = `<div class="panel-skeleton" aria-hidden="true">${
      '<span class="panel-skeleton__row"></span>'.repeat(4)}</div>`;
  }

  let data;
  try {
    data = await api.get('/api/vaults/recent', { limit: 20 });
  } catch (err) {
    box.innerHTML = `<div class="panel-empty panel-empty--block">${escapeHtml(err && err.message ? err.message : '加载最近知识库失败')}</div>`;
    return;
  }

  loaded = true;
  const items = data && Array.isArray(data.items) ? data.items : [];
  const current = data ? data.current : null;
  box.innerHTML = '';
  if (!items.length) {
    box.innerHTML = '<div class="panel-empty panel-empty--block">（暂无最近知识库）</div>';
    return;
  }
  for (const item of items) box.appendChild(renderItem(item, current));
}

/** 幂等初始化：绑定注册按钮与事件订阅；DOM 缺失时静默跳过。 */
export function initVaultPanel() {
  if (initialized) return;
  const list = document.querySelector('#vault-list');
  const registerBtn = document.querySelector('#btn-vault-register');
  if (!list && !registerBtn) return;
  initialized = true;

  if (registerBtn) {
    registerBtn.addEventListener('click', () => { openVaultPicker().catch(() => {}); });
  }
  on('vault-opened', () => { refreshVaultList().catch(() => {}); });
  on('panel-activated', ({ side, name }) => {
    if (side === 'left' && name === 'vaults') refreshVaultList().catch(() => {});
  });
}