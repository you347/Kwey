/* 设置模块出口：对外只暴露 initSettings / openSettings / closeSettings / saveSettings / saveAttachmentDir。
 * 数据流：openSettings 拉 /api/settings → state.settings → syncControls()；
 *         控件只派发 action → 本文件 HANDLERS → API → 事件总线（theme-changed / vault-opened）。
 * 渲染过程不读 API，只有 openSettings 会取数，因此重复打开不会产生重复 DOM。
 */

import { api, reportError } from '../api.js';
import { state, emit, on } from '../state.js';
import { $, toast, copyText, bindFolderPicker, escapeHtml } from '../utils.js';
import { mountPixelToggle, destroyLeibox } from '../leibox/index.js';
import { APP_VERSION } from './schema.js';
import { initView, renderAll, syncControls, setGroup } from './render.js';
import { refreshSections } from './registry.js';
import { openCompile } from '../compile.js';

let initialized = false;

/* ------------------------------------------------------------------ 生命周期 */

export function initSettings() {
  if (initialized) return;
  if (!$('#settings-page')) return;
  initialized = true;

  initView({ handlers: HANDLERS, mounts: MOUNTS, getSettings: () => state.settings || {} });
  renderAll();

  $('#btn-settings')?.addEventListener('click', () => { openSettings(); });
  bindFolderPicker('settings-vault-pick', 'settings-vault-path');
  $('#settings-page').addEventListener('keydown', onPageKeydown);
  bindAppearance();
  syncAppearance();
  paintSkinSwatches();
  ensureThemeToggle();
}

/** 打开设置：进入指定分组（默认「常规」），可再滚动到其中的某个控件（anchor 为元素 id），并拉一次最新设置。 */
export async function openSettings(opts = {}) {
  const page = $('#settings-page');
  if (!page) return;
  cancelClosing(page);
  page.classList.remove('hidden');
  // 焦点移入设置页（tabindex=-1）：打开后按 Esc 由页面上的按键监听关闭
  if (!page.contains(document.activeElement)) page.focus({ preventScroll: true });
  setGroup(opts.group || 'general');
  try {
    state.settings = await api.get('/api/settings');
  } catch { /* 未打开 vault：沿用上次内存快照，控件用 fallback */ }
  syncControls();
  syncAppearance();
  paintSkinSwatches();
  ensureThemeToggle();
  refreshVaultInfo();
  refreshSections();
  // 各分组内容刷新完再滚动，位置不会被随后填充的状态行带偏
  revealAnchor(opts.anchor);
}

/** 滚动到当前分组里的某个控件（如快捷键列表）；减少动效时直接跳转。 */
function revealAnchor(anchor) {
  if (!anchor) return;
  requestAnimationFrame(() => {
    const el = document.getElementById(anchor);
    if (!el) return;
    const reduced = typeof matchMedia === 'function'
      && matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' });
  });
}

let closingTimer = null;

function cancelClosing(page) {
  if (closingTimer) { clearTimeout(closingTimer); closingTimer = null; }
  page.classList.remove('is-closing');
}

/** 关闭：先播 160ms 退场，再真正隐藏（reduced-motion 直接收起）。 */
export function closeSettings() {
  const page = $('#settings-page');
  if (!page || page.classList.contains('hidden') || closingTimer) return;
  if (page.contains(document.activeElement)) document.activeElement.blur();
  const finish = () => {
    closingTimer = null;
    page.classList.remove('is-closing');
    page.classList.add('hidden');
  };
  const reduced = typeof matchMedia === 'function'
    && matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced) { finish(); return; }
  page.classList.add('is-closing');
  closingTimer = setTimeout(finish, 160);
}

function onPageKeydown(e) {
  if (e.key === 'Escape') {
    e.stopPropagation();
    closeSettings();
  }
}

/* ------------------------------------------------------------------ 保存 */

/** 保存设置（部分字段）并同步内存 state；失败已提示，返回 null。 */
export async function saveSettings(partial) {
  try {
    state.settings = await api.put('/api/settings', partial);
    return state.settings;
  } catch (err) {
    reportError(err);
    return null;
  }
}

/** 保存附件目录（保留导出，app.js 之外的调用方仍可用）。 */
export async function saveAttachmentDir() {
  return saveDir($('#settings-attachment-dir'));
}

/** 目录类设置统一提交：空值回落默认值，保存成功后回写规范化后的值。 */
async function saveDir(el) {
  if (!el) return null;
  const key = el.dataset.setting;
  const fallback = el.dataset.fallback || '';
  const value = String(el.value || '').trim() || fallback;
  const saved = await saveSettings({ [key]: value });
  if (!saved) return null;
  el.value = value;
  toast(`${el.dataset.label || '目录'}已保存: ${value}`, 'success');
  return saved;
}

/* ------------------------------------------------------------------ 行为 */

async function openVault() {
  const input = $('#settings-vault-path');
  const path = (input?.value || '').trim();
  if (!path) { toast('请输入 vault 绝对路径', 'error'); return; }
  try {
    const info = await api.post('/api/vault/open', { path });
    toast(`Vault 已打开: ${info.name}（${info.note_count} 篇笔记）`, 'success');
    closeSettings();
    emit('vault-opened', info);
  } catch (err) { reportError(err); }
}

async function copyMcpCommand() {
  const text = $('#agent-mcp-cmd')?.textContent || '';
  const ok = await copyText(text);
  toast(ok ? '启动命令已复制' : '复制失败：剪贴板不可用', ok ? 'success' : 'error', 1800);
}

const HANDLERS = {
  'settings.close': () => closeSettings(),

  'editor.engine.change': async (value) => {
    const engine = value === 'cm5' ? 'cm5' : 'cm6';
    const saved = await saveSettings({ editor_engine: engine });
    if (saved) {
      toast(`编辑器内核已切换为 ${engine === 'cm5' ? 'CodeMirror 5' : 'CodeMirror 6'}，重新加载页面后生效`, 'info');
    }
  },
  'theme.change': async (value) => {
    const saved = await saveSettings({ theme: value });
    if (saved) emit('theme-changed', value);
  },

  'skin.change': async (value) => {
    const saved = await saveSettings({ skin: value });
    if (saved) emit('skin-changed', value);
  },

  'autosave.change': async (value) => {
    const ms = Number(value);
    const saved = await saveSettings({ autosave_delay_ms: ms });
    if (saved) toast(`自动保存延迟已保存: ${ms}ms`, 'success', 1800);
  },

  'fonts.change': async (value, el) => {
    const key = String((el && el.dataset.setting) || '').split('.')[1] || 'ui';
    const size = Number(value);
    if (!Number.isFinite(size)) return;
    const fonts = { ...(state.settings.fonts || {}), [key]: size };
    const saved = await saveSettings({ fonts });
    if (!saved) return;
    emit('fonts-changed', saved.fonts);
    toast(`${(el && el.dataset.label) || '字号'}已保存: ${size}px`, 'success', 1400);
  },

  'fonts.reset': async () => {
    const fonts = { ui: 13, sidebar: 13, editor: 15, chat: 13 };
    const saved = await saveSettings({ fonts });
    if (!saved) return;
    emit('fonts-changed', saved.fonts);
    syncControls();
    toast('字号已恢复默认', 'success', 1600);
  },

  'dir.change': (value, el) => saveDir(el),
  'vault.open': () => openVault(),
  'agent.copy-cmd': () => copyMcpCommand(),

  'goto.hotkeys': () => {
    setGroup('general');
    revealAnchor('hotkeys-list');
  },

  'compile.open': () => {
    closeSettings();
    openCompile();
  },

  'about.copy-doc': async () => {
    const ok = await copyText('docs/ARCHITECTURE.md');
    toast(ok ? '文档路径已复制：docs/ARCHITECTURE.md' : '复制失败：剪贴板不可用',
      ok ? 'success' : 'error', 2400);
  },
};

/* -------------------------------------------------- 外观（可视化选择器） */

const SKIN_ORDER = ['ink', 'slate', 'aurora'];
const SKIN_META = {
  ink: { name: '纸墨', en: 'Editorial Ink' },
  slate: { name: '石墨', en: 'Slate' },
  aurora: { name: '极光', en: 'Aurora' },
};
const THEME_META = { light: '亮色', dark: '暗色' };
/* 快照三套皮肤的关键 token（用当前明暗），色板才是真实配色而非手写色值 */
const SKIN_TOKENS = ['--bg', '--bg-alt', '--text', '--accent', '--accent-2', '--radius-md'];

const ICON = (name) => `<svg class="icon" aria-hidden="true"><use href="#${name}"></use></svg>`;

let themeToggle = null;
let themeToggleTask = null;
let skinPalettes = null;

const prefersReduced = () =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

function currentTheme() {
  const value = (state.settings || {}).theme;
  return value === 'light' ? 'light' : 'dark';
}

function currentSkin() {
  const value = (state.settings || {}).skin;
  return SKIN_ORDER.includes(value) ? value : 'ink';
}

/** 视觉控件 → 原生 select 派发 change，统一走 HANDLERS（单一写路径，settings 契约不变）。 */
function chooseTheme(theme) {
  const el = $('#settings-theme');
  if (!el || el.value === theme) return;
  el.value = theme;
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

function chooseSkin(skin) {
  const el = $('#settings-skin');
  if (!el || el.value === skin) return;
  el.value = skin;
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

/** 把 settings 状态同步到可视化控件（打开设置 / 外部切换后调用）。 */
function syncAppearance() {
  const theme = currentTheme();
  const skin = currentSkin();
  document.querySelectorAll('#settings-page [data-theme-choice]').forEach((btn) => {
    btn.setAttribute('aria-pressed', String(btn.dataset.themeChoice === theme));
  });
  document.querySelectorAll('#settings-page [data-skin-choice]').forEach((btn) => {
    btn.setAttribute('aria-pressed', String(btn.dataset.skinChoice === skin));
  });
  const caption = $('#appearance-theme-caption');
  if (caption) caption.textContent = `当前：${THEME_META[theme]} · 皮肤「${SKIN_META[skin].name}」`;
  const themeSelect = $('#settings-theme');
  if (themeSelect && themeSelect.value !== theme) themeSelect.value = theme;
  const skinSelect = $('#settings-skin');
  if (skinSelect && skinSelect.value !== skin) skinSelect.value = skin;
  if (themeToggle && typeof themeToggle.update === 'function') {
    try { themeToggle.update({ checked: theme === 'light' }); } catch { /* 组件已销毁 */ }
  }
}

/** 依次临时套用三套皮肤，读出各自 token（同一任务内还原，不产生肉眼闪烁）。 */
function snapshotSkinPalettes() {
  const root = document.documentElement;
  const prev = root.dataset.skin;
  const map = {};
  try {
    for (const skin of SKIN_ORDER) {
      root.dataset.skin = skin;
      const cs = getComputedStyle(root);
      const tokens = {};
      for (const name of SKIN_TOKENS) tokens[name] = cs.getPropertyValue(name).trim();
      map[skin] = tokens;
    }
  } finally {
    if (prev) root.dataset.skin = prev;
    else root.removeAttribute('data-skin');
  }
  return map;
}

function paintSkinSwatches() {
  const previews = document.querySelectorAll('#settings-page .appearance-swatch__preview');
  if (!previews.length) return;
  if (!skinPalettes) skinPalettes = snapshotSkinPalettes();
  previews.forEach((preview) => {
    const palette = skinPalettes[preview.dataset.preview];
    if (!palette) return;
    preview.style.setProperty('--sw-bg', palette['--bg']);
    preview.style.setProperty('--sw-text', palette['--text']);
    preview.style.setProperty('--sw-accent', palette['--accent']);
    preview.style.setProperty('--sw-accent-2', palette['--accent-2']);
    if (palette['--radius-md']) preview.style.setProperty('--sw-radius', palette['--radius-md']);
  });
}

/** 挂载像素日夜开关；失败时回退到分段按钮（设置项绝不消失）。 */
function ensureThemeToggle() {
  if (themeToggleTask) return themeToggleTask;
  const stage = $('#theme-toggle-stage');
  if (!stage) return Promise.resolve(null);
  themeToggleTask = (async () => {
    let handle = null;
    try {
      handle = await mountPixelToggle(stage, {
        /* 组件语义：checked = 白天（太阳），unchecked = 夜晚（月亮） */
        checked: currentTheme() === 'light',
        sound: false,
        width: 420,
        height: 232,
        reducedMotion: prefersReduced(),
        onCheckedChange: (value) => { chooseTheme(value ? 'light' : 'dark'); },
      });
    } catch (err) {
      console.warn('[kwey] 日夜开关挂载失败，回退为分段按钮', err);
    }
    themeToggle = handle || null;
    $('#settings-theme')?.closest('.appearance-theme')?.classList.toggle('is-fallback', !handle);
    return themeToggle;
  })();
  return themeToggleTask;
}

function remountThemeToggle() {
  destroyLeibox(themeToggle);
  themeToggle = null;
  themeToggleTask = null;
  const stage = $('#theme-toggle-stage');
  if (stage) stage.innerHTML = '';
  return ensureThemeToggle();
}

function bindAppearance() {
  const page = $('#settings-page');
  if (!page) return;
  page.addEventListener('click', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    const themeBtn = target.closest('[data-theme-choice]');
    if (themeBtn) { chooseTheme(themeBtn.dataset.themeChoice); return; }
    const skinBtn = target.closest('[data-skin-choice]');
    if (skinBtn) chooseSkin(skinBtn.dataset.skinChoice);
  });
  /* 标题栏 / 设置页切换都会走事件总线；皮肤变了要重新取色，故重挂开关 */
  on('theme-changed', () => {
    skinPalettes = null;
    syncAppearance();
    paintSkinSwatches();
  });
  on('skin-changed', () => {
    skinPalettes = null;
    paintSkinSwatches();
    syncAppearance();
    remountThemeToggle();
  });
}

/* ------------------------------------------------------- 复合行（escape hatch） */

const MOUNTS = {
  /** 外观 · 明暗：像素日夜开关（LeiBox）；原生 select 保留在无障碍层。 */
  'appearance-theme'(el) {
    el.innerHTML = `
      <span class="appearance-block__label">明暗</span>
      <div class="appearance-theme__stage" id="theme-toggle-stage"></div>
      <div class="appearance-theme__seg" role="group" aria-label="明暗模式">
        <button type="button" class="appearance-seg__btn" data-theme-choice="light" aria-pressed="false">
          ${ICON('i-sun')}<span>亮色</span>
        </button>
        <button type="button" class="appearance-seg__btn" data-theme-choice="dark" aria-pressed="false">
          ${ICON('i-moon')}<span>暗色</span>
        </button>
      </div>
      <p class="appearance-theme__caption" id="appearance-theme-caption"></p>
      <select id="settings-theme" class="settings-input settings-visually-hidden"
        data-setting="theme" data-fallback="light" data-action="theme.change"
        aria-label="主题" tabindex="-1">
        <option value="light">亮色</option>
        <option value="dark">暗色</option>
      </select>`;
  },

  /** 外观 · 皮肤：三张色板卡；原生 select 保留在无障碍层。 */
  'appearance-skin'(el) {
    const swatches = SKIN_ORDER.map((skin) => {
      const meta = SKIN_META[skin];
      const motif = skin === 'ink'
        ? '<span class="sw-rule sw-rule--1"></span><span class="sw-rule sw-rule--2"></span><span class="sw-rule sw-rule--3"></span>'
        : skin === 'slate'
          ? '<span class="sw-grid"></span>'
          : '<span class="sw-orb"></span><span class="sw-orb sw-orb--2"></span>';
      return `<button type="button" class="appearance-swatch" data-skin-choice="${skin}" aria-pressed="false">
        <span class="appearance-swatch__preview" data-preview="${skin}" aria-hidden="true">
          <span class="appearance-swatch__glyph">Aa</span>${motif}
        </span>
        <span class="appearance-swatch__name">${meta.name}</span>
        <span class="appearance-swatch__meta">${meta.en}</span>
      </button>`;
    }).join('');
    el.innerHTML = `
      <span class="appearance-block__label">皮肤</span>
      <div class="appearance-swatches" role="group" aria-label="皮肤">${swatches}</div>
      <select id="settings-skin" class="settings-input settings-visually-hidden"
        data-setting="skin" data-fallback="ink" data-action="skin.change"
        aria-label="皮肤" tabindex="-1">
        <option value="ink">纸墨 Editorial Ink</option>
        <option value="slate">石墨 Slate</option>
        <option value="aurora">极光 Aurora</option>
      </select>`;
  },

  /** vault 绝对路径 + 系统文件夹选择 + 打开。 */
  'vault-row'(el) {
    el.innerHTML = `
      <input id="settings-vault-path" class="settings-input" type="text" spellcheck="false"
        placeholder="D:/notes" aria-label="Vault 绝对路径"/>
      <button type="button" id="settings-vault-pick" class="btn btn--ghost btn--mini hidden"
        title="选择文件夹">选择文件夹</button>
      <button type="button" id="btn-vault-open" class="btn btn--primary" data-action="vault.open">打开</button>`;
  },

  /** MCP 启动命令：等宽代码块 + 复制。 */
  'mcp-cmd'(el) {
    el.innerHTML = `
      <div class="settings-code">
        <code id="agent-mcp-cmd" class="agent-cmd">python kwey_mcp.py --vault "&lt;vault 绝对路径&gt;"</code>
        <button type="button" class="btn btn--mini" data-action="agent.copy-cmd">复制</button>
      </div>`;
  },

  /** 访问 Token：只读展示 + 新 token 权限 + 生成（事件由 agentlink.js 绑定）。 */
  'token-issue'(el) {
    el.innerHTML = `
      <input id="agent-token" class="settings-input" type="text" readonly
        placeholder="首次点击「生成」创建 admin token" aria-label="当前访问 token"/>
      <select id="agent-token-role" class="settings-input" aria-label="新 token 权限">
        <option value="read">只读</option>
        <option value="write" selected>读写</option>
        <option value="admin">管理</option>
      </select>
      <button type="button" id="btn-agent-token" class="btn">生成</button>`;
  },

  /** 关于：版本 / 当前 vault / 索引规模（vault 信息由 refreshVaultInfo 回填）。 */
  'about-meta'(el) {
    el.innerHTML = `
      <dl class="settings-meta">
        <div><dt>版本</dt><dd>${escapeHtml(APP_VERSION)}</dd></div>
        <div><dt>当前 vault</dt><dd id="about-vault" class="is-mono">—</dd></div>
        <div><dt>索引规模</dt><dd id="about-index">—</dd></div>
      </dl>`;
  },
};

/* ------------------------------------------------------------------ vault 信息 */

async function refreshVaultInfo() {
  const info = $('#settings-vault-info');
  const input = $('#settings-vault-path');
  const vault = $('#about-vault');
  const index = $('#about-index');
  try {
    const data = await api.get('/api/vault/info');
    if (info) info.textContent = `当前 vault：${data.path}（${data.note_count} 篇笔记 / ${data.tag_count} 个标签）`;
    if (input && !input.value) input.value = data.path || '';
    if (vault) vault.textContent = data.path || '—';
    if (index) index.textContent = `${data.note_count} 篇笔记 · ${data.tag_count} 个标签`;
  } catch {
    if (info) info.textContent = '当前未打开 vault';
    if (vault) vault.textContent = '—';
    if (index) index.textContent = '—';
  }
}
