/* Phase 4：核心内核 / 可插拔扩展的前端执行层。
 *
 * 清单以后端 /api/extensions 为唯一真源，这里只负责：
 *   1. 按命令 id 反查所属扩展，给命令面板提供可见性判定；
 *   2. 在设置页挂一张「扩展与精简模式」卡，管理 core_only 与分组开关。
 * 默认全部启用（零回归）；关闭只收起入口，不删数据、不动后端路由。
 */

import { api } from './api.js';
import { emit } from './state.js';
import { registerSection } from './settings/registry.js';

let catalog = [];
let coreOnly = false;
let disabled = new Set();
let commandMap = new Map();
let prefixes = [];
let mountEl = null;
let ready = false;

function rebuildLookup() {
  commandMap = new Map();
  prefixes = [];
  for (const ext of catalog) {
    if (ext.tier === 'core') continue;
    for (const id of ext.commands || []) commandMap.set(id, ext.id);
    for (const p of ext.command_prefixes || []) prefixes.push([p, ext.id]);
  }
}

export function isEnabled(extId) {
  return !coreOnly && !disabled.has(extId);
}

/** 核心命令（清单里查不到）永远可见；扩展命令按开关过滤。 */
export function isCommandVisible(commandId) {
  if (!commandId) return true;
  const direct = commandMap.get(commandId);
  if (direct) return isEnabled(direct);
  for (const [prefix, extId] of prefixes) {
    if (commandId.startsWith(prefix)) return isEnabled(extId);
  }
  return true;
}

export function getState() {
  return { catalog, coreOnly, disabled: [...disabled], ready };
}

export async function refreshExtensions() {
  try {
    const data = await api.get('/api/extensions');
    catalog = Array.isArray(data.catalog) ? data.catalog : [];
    coreOnly = Boolean(data.core_only);
    disabled = new Set(Array.isArray(data.disabled) ? data.disabled : []);
    ready = true;
  } catch {
    // 未打开 vault / token 尚未就绪：保持默认全启用，核心功能不受影响
  }
  rebuildLookup();
  if (mountEl) renderCard(mountEl);
  emit('extensions-changed');
  return getState();
}

export async function setCoreOnly(value) {
  await api.put('/api/extensions', { core_only: Boolean(value) });
  return refreshExtensions();
}

export async function setEnabled(id, value) {
  const next = new Set(disabled);
  if (value) next.delete(id);
  else next.add(id);
  await api.put('/api/extensions', { disabled: [...next] });
  return refreshExtensions();
}

/* ---------------------------------------------------------------- 设置页卡片 */
function checkRow(labelText, checked, onChange, description, inputId) {
  const wrap = document.createElement('label');
  wrap.className = 'ext-item';
  const input = document.createElement('input');
  input.type = 'checkbox';
  if (inputId) input.id = inputId;
  input.checked = checked;
  input.addEventListener('change', () => {
    Promise.resolve(onChange(input.checked)).catch(() => {});
  });
  const name = document.createElement('span');
  name.textContent = labelText;
  wrap.append(input, name);
  if (description) {
    const small = document.createElement('small');
    small.textContent = description;
    wrap.appendChild(small);
  }
  return wrap;
}

function renderCard(el) {
  el.textContent = '';
  const panel = document.createElement('div');
  panel.className = 'ext-panel';

  const hint = document.createElement('p');
  hint.className = 'ext-hint';
  hint.textContent = '核心内核始终启用。开启精简模式或关闭分组只会收起命令面板入口，不影响笔记与数据。';
  panel.appendChild(hint);
  panel.appendChild(checkRow('精简模式：只显示核心命令', coreOnly, setCoreOnly, '', 'ext-core-only'));

  const list = document.createElement('div');
  list.className = 'ext-list';
  for (const ext of catalog) {
    if (ext.tier !== 'extension') continue;
    list.appendChild(checkRow(ext.name, isEnabled(ext.id), (v) => setEnabled(ext.id, v), ext.description));
  }
  panel.appendChild(list);

  const status = document.createElement('p');
  status.className = 'ext-status';
  const count = catalog.filter((c) => c.tier === 'extension').length;
  status.textContent = !ready
    ? '打开知识库后可调整扩展开关'
    : (coreOnly ? `精简模式已开启：${count} 组扩展入口已收起` : `全部 ${count} 组扩展入口可见`);
  panel.appendChild(status);
  el.appendChild(panel);
}

export async function initExtensions() {
  registerSection({
    id: 'extensions',
    group: 'general',
    domId: 'extensions-section',
    order: 5,
    title: '扩展与精简模式',
    description: '把实验性能力收进可选边界，保持日常写作界面聚焦',
    mount: (el) => { mountEl = el; renderCard(el); },
    refresh: () => refreshExtensions(),
  });
  await refreshExtensions();
}
