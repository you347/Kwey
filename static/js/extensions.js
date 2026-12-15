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
let presets = [];
let coreOnly = false;
let disabled = new Set();
let commandMap = new Map();
let prefixes = [];
let mountEl = null;
let ready = false;
let vaultOpen = false; // 知识库打开后由 app.js 调用 markVaultOpen()，此后才向清单接口发请求
const TOKEN_KEY = 'kwey.agent.token'; // 与 api.js / app.js 共用的本地令牌键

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
  return { catalog, presets, coreOnly, disabled: [...disabled], ready };
}

/** 清单接口要求知识库已打开（否则 400）并带访问令牌（否则 401）：条件不具备时不发请求。 */
function canFetch() {
  if (!vaultOpen) return false;
  try { return Boolean(localStorage.getItem(TOKEN_KEY)); } catch { return false; }
}

/** 知识库已打开：由 app.js 在访问令牌就绪之后调用，随后拉取一次清单。切换知识库后可重复调用。 */
export function markVaultOpen() {
  vaultOpen = true;
  return refreshExtensions();
}

export async function refreshExtensions() {
  if (canFetch()) {
    try {
      const data = await api.get('/api/extensions');
      catalog = Array.isArray(data.catalog) ? data.catalog : [];
      presets = Array.isArray(data.presets) ? data.presets : [];
      coreOnly = Boolean(data.core_only);
      disabled = new Set(Array.isArray(data.disabled) ? data.disabled : []);
      ready = true;
    } catch {
      // 清单暂不可用：保持默认全启用，核心功能不受影响
    }
  }
  rebuildLookup();
  if (mountEl) renderCard(mountEl);
  emit('extensions-changed');
  return getState();
}

export async function setCoreOnly(value) {
  if (!canFetch()) return getState();
  await api.put('/api/extensions', { core_only: Boolean(value) });
  return refreshExtensions();
}

/** 应用一键预设（focused / writer / researcher / agent / full）。 */
export async function applyPreset(name) {
  if (!canFetch()) return getState();
  await api.post('/api/extensions/preset', { preset: name });
  return refreshExtensions();
}

export async function setEnabled(id, value) {
  if (!canFetch()) return getState();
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
  input.disabled = !ready; // 清单还没取到（未打开知识库）时开关不可用，避免点了却没有效果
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
  hint.textContent = '核心内核始终启用。开启精简模式或关闭某个分组，只会收起命令面板（Ctrl+P）里对应的入口；'
    + '顶部功能区的图标和左侧面板保持不变，笔记与数据不受影响。';
  panel.appendChild(hint);
  panel.appendChild(checkRow('精简模式：命令面板只显示核心命令', coreOnly, setCoreOnly, '', 'ext-core-only'));

  if (presets.length) {
    const quick = document.createElement('div');
    quick.className = 'ext-presets';
    const label = document.createElement('span');
    label.className = 'ext-presets__label';
    label.textContent = '一键预设';
    quick.appendChild(label);
    presets.forEach((preset) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn--mini';
      btn.dataset.extPreset = preset.id;
      btn.textContent = preset.label || preset.id;
      btn.title = preset.description || '';
      btn.disabled = !ready;
      btn.addEventListener('click', () => {
        Promise.resolve(applyPreset(preset.id)).then(() => {
          // 卡片重渲染会替换按钮：焦点放回同一个预设按钮，键盘 Esc 仍能关闭设置页
          const fresh = mountEl && mountEl.querySelector(`[data-ext-preset="${preset.id}"]`);
          if (fresh && typeof fresh.focus === 'function') fresh.focus({ preventScroll: true });
        }).catch((err) => {
          console.error('[kwey] 应用扩展预设失败', err);
        });
      });
      quick.appendChild(btn);
    });
    panel.appendChild(quick);
  }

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
  const hidden = coreOnly ? count : [...disabled].filter((id) => id !== 'core').length;
  status.textContent = !ready
    ? '打开知识库后可调整扩展开关'
    : (coreOnly
      ? `精简模式已开启：命令面板里已收起 ${count} 组扩展入口`
      : (hidden ? `命令面板里显示 ${Math.max(0, count - hidden)}/${count} 组扩展入口` : `命令面板里显示全部 ${count} 组扩展入口`));
  panel.appendChild(status);
  el.appendChild(panel);
}

export function initExtensions() {
  registerSection({
    id: 'extensions',
    group: 'general',
    domId: 'extensions-section',
    order: 5,
    title: '扩展与精简模式',
    description: '收起命令面板里的扩展入口，让日常写作界面保持聚焦',
    mount: (el) => { mountEl = el; renderCard(el); },
    refresh: () => refreshExtensions(),
  });
  // 这里不拉清单：启动时知识库可能还没打开、令牌也未必签发，请求会得到 400 / 401。
  // 清单改由 app.js 在两者就绪后调用 markVaultOpen() 获取；打开设置页时也会经 refresh 刷新。
}
