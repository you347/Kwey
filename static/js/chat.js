/* 内置智能体聊天面板（卡B W2）：fetch 流式消费 POST /api/agent/chat SSE。
 * 服务端无状态：历史由 done.messages 回传、前端续带；危险操作弹 askConfirm，
 * 允许 → resume={"id"} 强制执行；拒绝 → 以 tool 消息回喂内核让模型作答。 */

import { api, authHeaders, renewToken } from './api.js';
import { state, on, emit } from './state.js';
import { activatePanel, currentPanel } from './shell.js';
import { $, toast, copyText, confirmDialog } from './utils.js';
import { askConfirm } from './dialog.js';
import { openSettings } from './settings/index.js';
import { attachAiChip, syncAiChips } from './ai-chip.js';

let initialized = false;
let history = [];
let streaming = false;
let aborter = null;
let providerReady = false;

const EMPTY_HINT = '<div class="panel-empty">让内置智能体替你读写、整理笔记；打开的笔记会自动成为对话上下文。</div>';

/* ------------------------------------------------------------------ LeiBox（按需加载）
 * 组件只做视觉增强：加载失败 / WebGL 不可用 / 返回 null 时一律退回纯文字状态。
 * 刻意用动态 import：thinking-orbs 约 350KB，只在聊天真正忙碌时才拉取。 */
let leiboxModule = null;
let leiboxLoading = null;
let busyHandle = null;
let busySeq = 0;
let typingHandle = null;
let typingSeq = 0;
let pendingEl = null;

function loadLeibox() {
  if (leiboxModule) return Promise.resolve(leiboxModule);
  if (!leiboxLoading) {
    leiboxLoading = import('./leibox/index.js')
      .then((mod) => { leiboxModule = mod; return mod; })
      .catch((err) => {
        console.warn('[chat] LeiBox 加载失败，已降级为原生忙碌态', err);
        return null;
      });
  }
  return leiboxLoading;
}

function prefersReducedMotion() {
  try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; }
}

/** 思考球的状态色跟随皮肤：纸墨暖橙、石墨蓝、极光紫；其它情况用默认 working。 */
function busyStateForSkin() {
  const skin = document.documentElement.dataset.skin || 'ink';
  if (skin === 'slate') return 'connecting';
  if (skin === 'aurora') return 'weaving';
  return 'solving';
}

/** 组件在 shadow DOM 内自带演示页白底 / 内边距；注入一小段样式让动画落在面板背景上。 */
function polishSurface(host, css) {
  try {
    const surface = host && host.querySelector('[data-motion-surface]');
    const root = surface && surface.shadowRoot;
    if (!root || root.querySelector('style[data-kwey-leibox]')) return;
    const style = document.createElement('style');
    style.dataset.kweyLeibox = '';
    style.textContent = css;
    root.appendChild(style);
  } catch { /* 无 shadowRoot / 被浏览器限制时忽略，组件原样显示 */ }
}

/** 忙碌条：#chat-busy 的文字始终留在 DOM 里，orb 只做视觉点缀。 */
async function mountBusyVisual() {
  const busy = $('#chat-busy');
  if (!busy || !streaming || currentPanel('right') !== 'chat') return;
  if (busyHandle || busy.dataset.leiboxState === 'pending') return;
  const host = busy.querySelector('.chat-busy__orb');
  if (!host) return;
  busy.dataset.leiboxState = 'pending';
  const seq = ++busySeq;
  const mod = await loadLeibox();
  if (seq !== busySeq || !streaming || currentPanel('right') !== 'chat') {
    busy.dataset.leiboxState = '';
    return;
  }
  if (!mod) {
    busy.dataset.leiboxState = '';
    busy.classList.add('chat-busy--native');
    return;
  }
  const handle = await mod.mountThinkingOrbs(host, {
    state: busyStateForSkin(),
    size: 20,
    locale: 'zh',
    showControls: false,
    reducedMotion: prefersReducedMotion(),
    height: 24,
  });
  if (seq !== busySeq || !streaming || currentPanel('right') !== 'chat') {
    mod.destroyLeibox(handle);
    host.textContent = '';
    return;
  }
  busy.dataset.leiboxState = handle ? 'mounted' : 'native';
  if (handle) {
    busyHandle = handle;
    busy.classList.add('chat-busy--leibox');
    busy.classList.remove('chat-busy--native');
    polishSurface(host, '.library-demo{background:transparent!important;color:inherit!important;padding:0!important;gap:0!important;min-height:0!important}.library-visual{display:grid!important;place-items:center!important;min-height:0!important}.orb-demo-panel{min-height:0!important;padding:0!important;gap:0!important}.orb-demo-well{width:20px!important;height:20px!important}.orb-demo-well canvas{transform:none!important}.orb-demo-status{display:none!important}');
  } else {
    busy.classList.add('chat-busy--native');
  }
}

function destroyBusyVisual() {
  busySeq += 1;
  const busy = $('#chat-busy');
  if (busy) {
    busy.dataset.leiboxState = '';
    busy.classList.remove('chat-busy--leibox', 'chat-busy--native');
  }
  if (busyHandle) {
    if (leiboxModule) leiboxModule.destroyLeibox(busyHandle);
    busyHandle = null;
  }
  const host = busy && busy.querySelector('.chat-busy__orb');
  if (host) host.textContent = '';
}

/** 助手气泡在等待首个 token 时的点阵占位。 */
async function mountTypingVisual(el) {
  if (!el || !el.isConnected || !el.classList.contains('chat-msg--pending')) return;
  const bubble = el.querySelector('.chat-msg__bubble');
  const host = bubble && bubble.querySelector('.chat-typing');
  if (!host || host.dataset.leiboxState) return;
  host.dataset.leiboxState = 'pending';
  const seq = ++typingSeq;
  const mod = await loadLeibox();
  if (seq !== typingSeq || !el.isConnected || !el.classList.contains('chat-msg--pending')) {
    if (host.isConnected) host.dataset.leiboxState = '';
    return;
  }
  if (!mod) {
    host.dataset.leiboxState = 'native';
    host.classList.add('chat-typing--native');
    return;
  }
  const handle = await mod.mountAiGenerating(host, {
    height: 96,
    reducedMotion: prefersReducedMotion(),
  });
  if (seq !== typingSeq || !el.isConnected || !el.classList.contains('chat-msg--pending')) {
    mod.destroyLeibox(handle);
    host.textContent = '';
    return;
  }
  host.dataset.leiboxState = handle ? 'mounted' : 'native';
  if (handle) {
    typingHandle = handle;
    host.classList.add('chat-typing--leibox');
    polishSurface(host, '.motion-body{--bg-primary:transparent;--surface-01:transparent;--text-secondary:var(--text-dim);--dot-base:color-mix(in srgb,var(--text) 16%,transparent);background:transparent!important}.title{display:none!important}.container{gap:0!important}.card{background:transparent!important;box-shadow:none!important;border-radius:0!important}');
  } else {
    host.classList.add('chat-typing--native');
  }
}

/** 面板切走 / 折叠时停掉离屏动画（保留 DOM 语义，回来再按需重挂）。 */
function destroyTypingVisual() {
  typingSeq += 1;
  if (typingHandle) {
    if (leiboxModule) leiboxModule.destroyLeibox(typingHandle);
    typingHandle = null;
  }
  document.querySelectorAll('#chat-messages .chat-typing').forEach((host) => {
    host.textContent = '';
    host.dataset.leiboxState = '';
    host.classList.remove('chat-typing--leibox', 'chat-typing--native');
  });
}

/** 首个 token 到达：销毁占位动画，气泡交给正文。 */
function finishTyping(el) {
  if (!el) return;
  typingSeq += 1;
  if (typingHandle) {
    if (leiboxModule) leiboxModule.destroyLeibox(typingHandle);
    typingHandle = null;
  }
  const host = el.querySelector('.chat-typing');
  if (host) host.remove();
  el.classList.remove('chat-msg--pending');
  const bubble = el.querySelector('.chat-msg__bubble');
  if (bubble) bubble.classList.remove('chat-msg__bubble--typing');
  if (pendingEl === el) pendingEl = null;
  // 占位气泡先占位时，工具步骤可能已经排在它后面；正文出现后挪到末尾保持对话顺序
  const box = $('#chat-messages');
  if (box && el.parentNode === box) box.appendChild(el);
  if (!el.querySelector('.chat-actions')) el.appendChild(buildActions('assistant'));
}

/** 补齐外部 HTML 没有的装饰节点（保留 #chat-busy 原文字，加 aria-live）。 */
function ensureChatDeco() {
  const busy = $('#chat-busy');
  if (busy && !busy.querySelector('.chat-busy__orb')) {
    busy.textContent = '';
    busy.setAttribute('role', 'status');
    busy.setAttribute('aria-live', 'polite');
    const orb = document.createElement('span');
    orb.className = 'chat-busy__orb';
    orb.setAttribute('aria-hidden', 'true');
    const text = document.createElement('span');
    text.className = 'chat-busy__text';
    text.textContent = '智能体工作中…';
    busy.append(orb, text);
  }
  const actions = $('.chat-input__actions');
  // 「发送」只在模型可用时才会请求模型：与发送按钮的可用状态保持一致
  if (actions) attachAiChip($('#btn-chat-send'), { mode: 'openai', when: () => providerReady });
  if (actions && !actions.querySelector('.chat-input__hint')) {
    const hint = document.createElement('span');
    hint.className = 'chat-input__hint';
    hint.textContent = 'Enter 发送 · Shift+Enter 换行';
    actions.prepend(hint);
  }
}

/** 右栏折叠 / 专注模式不会触发 panel-activated，这里补一次动画回收。 */
function watchRightbarVisibility() {
  const bar = $('#rightbar');
  if (!bar || typeof MutationObserver === 'undefined') return;
  new MutationObserver(() => {
    if (bar.classList.contains('collapsed')) {
      destroyBusyVisual();
      destroyTypingVisual();
      return;
    }
    if (currentPanel('right') !== 'chat') return;
    if (streaming) mountBusyVisual().catch(() => {});
    if (pendingEl && pendingEl.classList.contains('chat-msg--pending')) mountTypingVisual(pendingEl).catch(() => {});
  }).observe(bar, { attributes: true, attributeFilter: ['class'] });
}

/** 把输入区的实际高度写到 --chat-composer-h：聊天面板可见时，提示条据此上移到输入区上方，
 *  不再挡住发送按钮（样式见 overlays.css 的 .toasts 规则）。 */
function watchComposerHeight() {
  const composer = $('#panel-chat .chat-input');
  if (!composer || typeof ResizeObserver === 'undefined') return;
  const sync = () => {
    document.documentElement.style.setProperty(
      '--chat-composer-h', `${Math.round(composer.getBoundingClientRect().height)}px`);
  };
  sync();
  new ResizeObserver(sync).observe(composer);
}

/* ------------------------------------------------------------------ 工作区上下文 */
/* 跟随界面自动识别：打开笔记 → 本篇；切到「文件夹」→ 所在目录；智能体定位目录 /
   文件树右键「作为对话上下文」→ 直接钉住该目录。只随请求发送路径，权限仍由工具把关。 */
let ctx = { path: null, kind: 'note', scope: 'note', muted: false };
let lastSentContext = null;   // 上一条消息携带的上下文，用于在切换处插一条提示行
let activeContext = null;     // 本轮对话的上下文（危险操作 resume 时原样带回）

function parentDir(path) {
  const rel = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '');
  const i = rel.lastIndexOf('/');
  return i === -1 ? '' : rel.slice(0, i);
}

function baseName(path) {
  const rel = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '');
  return rel.slice(rel.lastIndexOf('/') + 1) || rel;
}

/** 按 scope 解析出真正要告诉模型的对象（根目录笔记没有「文件夹」范围）。 */
function resolveContext() {
  if (!ctx.path) return null;
  if (ctx.kind === 'dir') return { path: ctx.path, kind: 'dir' };
  if (ctx.scope === 'dir' && parentDir(ctx.path)) {
    return { path: parentDir(ctx.path), kind: 'dir' };
  }
  return { path: ctx.path, kind: 'note' };
}

function focusedPath() {
  const split = state.split;
  if (split && split.open && split.focused === 'secondary') {
    return (split.secondary && split.secondary.activePath) || null;
  }
  return state.activePath || null;
}

function effectiveContext() {
  if (ctx.muted) return null;
  return resolveContext();
}

/** 设置当前对象；跨目录时回到「本篇」，同目录内切换保留「文件夹」范围。 */
function setContext(path, kind = 'note') {
  if (!path) return;
  const prevDir = ctx.path ? parentDir(ctx.path) : null;
  let scope = 'note';
  if (kind === 'dir') scope = 'dir';
  else if (ctx.scope === 'dir' && prevDir && prevDir === parentDir(path)) scope = 'dir';
  ctx = { path, kind, scope, muted: false };
  renderContext();
}

function renderContext() {
  const bar = $('#chat-context');
  if (!bar) return;
  const target = resolveContext();
  bar.classList.toggle('hidden', !target);
  if (!target) return;

  const isDir = target.kind === 'dir';
  $('#chat-context-name').textContent = isDir ? `${baseName(target.path)}/` : baseName(target.path);
  $('#chat-context-dir').textContent = parentDir(target.path) ? `${parentDir(target.path)}/` : '';
  const use = $('#chat-context-open use');
  if (use) use.setAttribute('href', isDir ? '#i-folder' : '#i-file');
  $('#chat-context-open').title = isDir ? `在左栏定位 ${target.path}/` : `打开 ${target.path}`;
  bar.classList.toggle('chat-context--off', ctx.muted);

  // 范围：笔记可切「本篇 / 文件夹」；根目录笔记没有文件夹层级；钉住的目录只有「文件夹」
  const scopeEl = $('#chat-context-scope');
  const canDir = ctx.kind === 'dir' || !!parentDir(ctx.path);
  scopeEl.querySelector('option[value="note"]').disabled = ctx.kind === 'dir';
  scopeEl.querySelector('option[value="dir"]').disabled = !canDir;
  scopeEl.value = ctx.muted ? 'off' : (ctx.scope === 'dir' && canDir ? 'dir' : 'note');
  if (ctx.kind === 'dir') scopeEl.value = ctx.muted ? 'off' : 'dir';
}

export function initChat() {
  if (initialized) return;
  initialized = true;
  ensureChatDeco();
  initFollow();
  watchRightbarVisibility();
  watchComposerHeight();
  $('#btn-chat-send').addEventListener('click', () => send());
  $('#btn-chat-stop').addEventListener('click', () => { if (aborter) aborter.abort(); });
  $('#btn-chat-clear').addEventListener('click', clearChat);
  // 「去设置」直达模型接入分组（schema.js 里的 provider），不再停在「常规」
  $('#btn-chat-setup').addEventListener('click', () => openSettings({ group: 'provider' }));
  $('#chat-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  });
  $('#chat-messages').addEventListener('click', (e) => { onChatAction(e); });
  // 上下文条：切换范围（不使用 = 本条消息不带上下文）/ 点击路径直接打开
  $('#chat-context-scope').addEventListener('change', (e) => {
    const value = e.target.value;
    ctx.muted = value === 'off';
    if (!ctx.muted) ctx.scope = value === 'dir' ? 'dir' : 'note';
    lastSentContext = null;
    renderContext();
  });
  $('#chat-context-open').addEventListener('click', () => {
    const target = resolveContext();
    if (!target) return;
    if (target.kind === 'dir') emit('open-folder', { path: target.path, kind: 'dir' });
    else emit('open-note', target.path);
  });
  // 自动识别：焦点屏的激活标签 / 智能体定位目录 / 文件树右键
  on('tab-activated', (path) => {
    if (path && !(state.split && state.split.open && state.split.focused === 'secondary')) {
      setContext(path, 'note');
    }
  });
  on('secondary-tab-activated', (path) => {
    if (path && state.split && state.split.open && state.split.focused === 'secondary') {
      setContext(path, 'note');
    }
  });
  on('pane-focused', () => {
    const path = focusedPath();
    if (path) setContext(path, 'note');
  });
  on('open-folder', (payload) => {
    const path = typeof payload === 'string' ? payload : payload && payload.path;
    const kind = typeof payload === 'string' ? 'dir' : payload && payload.kind;
    if (path && kind === 'dir') setContext(path, 'dir');   // 附件等文件不在编辑器里，不当作上下文
  });
  on('chat-context', (payload = {}) => {
    const { path, kind, focus } = payload;
    if (!path) return;
    setContext(path, kind === 'dir' ? 'dir' : 'note');
    if (focus !== false) activatePanel('right', 'chat');
  });
  if (focusedPath()) setContext(focusedPath(), 'note');
  on('panel-activated', ({ side, name }) => {
    if (side !== 'right') return;
    if (name === 'chat') {
      if (streaming) {
        mountBusyVisual().catch(() => {});
        if (pendingEl && pendingEl.classList.contains('chat-msg--pending')) {
          mountTypingVisual(pendingEl).catch(() => {});
        }
      }
      refreshProvider()
        .then(() => { if (providerReady) $('#chat-input').focus(); })
        .catch(() => {});
      return;
    }
    // 切到其它面板：停掉离屏动画，回来再按需重挂
    destroyBusyVisual();
    destroyTypingVisual();
  });
  on('provider-changed', () => { refreshProvider().catch(() => {}); });
  refreshProvider().catch(() => {});
}

function clearChat() {
  if (streaming) { toast('回答进行中，请先停止', 'error'); return; }
  history = [];
  lastSentContext = null;
  destroyTypingVisual();
  pendingEl = null;
  $('#chat-messages').innerHTML = EMPTY_HINT;
  unread = false;
  syncJump();
}

/* ------------------------------------------------------------------ Provider 就绪态 */
async function refreshProvider() {
  const banner = $('#chat-setup');
  const text = $('#chat-setup-text');
  try {
    const cfg = await api.get('/api/agent/provider-config');
    if (!cfg.configured) {
      providerReady = false;
      text.textContent = '尚未配置 Agent Provider，内置智能体不可用。';
    } else if (cfg.protocol !== 'openai') {
      providerReady = false;
      text.textContent = '聊天需要 openai 协议的 Provider（当前为 http，仅支持整理指令）。';
    } else {
      providerReady = true;
    }
  } catch {
    providerReady = false;
    text.textContent = 'Provider 配置读取失败，请检查 vault 是否已打开。';
  }
  banner.classList.toggle('hidden', providerReady);
  syncButtons();
  syncAiChips();
}

function syncButtons() {
  $('#btn-chat-send').disabled = !providerReady || streaming;
  $('#btn-chat-stop').classList.toggle('hidden', !streaming);
  $('#chat-busy').classList.toggle('hidden', !streaming);
  if (streaming) mountBusyVisual().catch(() => {});
  else destroyBusyVisual();
}

/* ------------------------------------------------------------------ 渲染 */
function scrollBottom() {
  const box = $('#chat-messages');
  box.scrollTop = box.scrollHeight;
}

/** 用户是否仍贴着底部：异步渲染撑高气泡后，只在原本贴底时跟随滚动。 */
function isNearBottom() {
  const box = $('#chat-messages');
  return box.scrollHeight - box.scrollTop - box.clientHeight < 80;
}

/* ---- 自动跟随：贴着底部时跟随新内容；向上翻看时不打断，只显示「回到底部」 ---- */
let stick = true;      // 用户是否贴着底部
let unread = false;    // 向上翻看期间是否有新内容到达
let jumpBtn = null;

/** 消息区外面包一层定位容器：「回到底部」固定在消息区右下角，不受输入区 / 忙碌条高度影响。 */
function initFollow() {
  const box = $('#chat-messages');
  if (!box || !box.parentElement) return;
  const wrap = document.createElement('div');
  wrap.className = 'chat-follow';
  box.replaceWith(wrap);
  wrap.appendChild(box);

  jumpBtn = document.createElement('button');
  jumpBtn.type = 'button';
  jumpBtn.className = 'chat-jump hidden';
  jumpBtn.title = '回到底部';
  jumpBtn.setAttribute('aria-label', '回到底部');
  jumpBtn.appendChild(lineIcon(null, JUMP_DOWN_PATH));
  const dot = document.createElement('span');
  dot.className = 'chat-jump__dot';
  dot.setAttribute('aria-hidden', 'true');
  jumpBtn.appendChild(dot);
  jumpBtn.addEventListener('click', () => {
    box.scrollTo({ top: box.scrollHeight, behavior: prefersReducedMotion() ? 'auto' : 'smooth' });
  });
  wrap.appendChild(jumpBtn);

  box.addEventListener('scroll', () => {
    const near = isNearBottom();
    if (near) unread = false;
    stick = near;
    syncJump();
  }, { passive: true });
}

function syncJump() {
  if (!jumpBtn) return;
  jumpBtn.classList.toggle('hidden', stick);
  jumpBtn.classList.toggle('chat-jump--unread', !stick && unread);
}

/** 新内容到达：贴着底部就跟随滚动；用户正在向上翻看时不打断，只标记未读并显示「回到底部」。 */
function follow() {
  if (stick) {
    scrollBottom();
    return;
  }
  unread = true;
  syncJump();
}

function firstHintRemoved() {
  const box = $('#chat-messages');
  const hint = box.querySelector('.panel-empty');
  if (hint) hint.remove();
}

let msgSeq = 0;
function messageId() {
  if (globalThis.crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  msgSeq += 1;
  return `m${Date.now().toString(36)}-${msgSeq}`;
}

/** 消息操作条（复制 / 有用 / 没用 / 撤回），与消息气泡解耦便于占位气泡复用。 */
function buildActions(role) {
  const bar = document.createElement('div');
  bar.className = 'chat-actions';
  const action = (act, label, title) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chat-action';
    btn.dataset.act = act;
    btn.title = title;
    btn.textContent = label;
    if (act === 'like' || act === 'dislike') btn.setAttribute('aria-pressed', 'false');
    bar.appendChild(btn);
  };
  const copyBtn = buildCopyButton('chat-action', '复制');
  copyBtn.dataset.act = 'copy';
  copyBtn.title = '复制这条消息';
  bar.appendChild(copyBtn);
  if (role === 'user') {
    action('undo', '撤回', '撤回这条消息及其后的对话');
  } else if (role === 'assistant') {
    action('like', '有用', '这条回复有帮助（用于调整回复风格）');
    action('dislike', '没用', '这条回复没帮助（用于调整回复风格）');
  }
  return bar;
}

/** 消息 = 气泡 + 紧贴下方的操作条（复制 / 有用 / 没用 / 撤回）。 */
function buildMessage(role, text, cut) {
  firstHintRemoved();
  const el = document.createElement('div');
  el.className = `chat-msg chat-msg--${role}`;
  el.dataset.id = messageId();
  if (role === 'user' && Number.isFinite(cut)) el.dataset.cut = String(cut);

  const bubble = document.createElement('div');
  bubble.className = 'chat-msg__bubble';
  bubble.textContent = text;
  el.appendChild(bubble);
  el.appendChild(buildActions(role));

  $('#chat-messages').appendChild(el);
  follow();
  // 助手回复补一次 Markdown 渲染（同步先塞纯文本兜底；用户/报错气泡保持纯文本）
  if (role === 'assistant') renderAssistantMarkdown(bubble, text);
  return el;
}

/** 等待首个 token 的助手占位：气泡里先放 LeiBox 点阵，成功取到文字后销毁。 */
function addAssistantPending() {
  firstHintRemoved();
  const el = document.createElement('div');
  el.className = 'chat-msg chat-msg--assistant chat-msg--pending';
  el.dataset.id = messageId();

  const bubble = document.createElement('div');
  bubble.className = 'chat-msg__bubble chat-msg__bubble--typing';
  const host = document.createElement('div');
  host.className = 'chat-typing';
  host.setAttribute('aria-hidden', 'true');
  bubble.appendChild(host);
  el.appendChild(bubble);

  $('#chat-messages').appendChild(el);
  follow();
  return el;
}

/* ------------------------------------------------------------------ Markdown 渲染 */
const RENDER_LIMIT = 200_000;          // 与后端 RenderRequest.content 上限一致
const APPEND_RENDER_DELAY = 120;       // 追加片段的重渲染防抖：避免每个 fragment 打一次 /api/agent/render

/** 助手气泡异步升级为 Markdown；失败保持纯文本，聊天不因渲染失败而中断。 */
async function renderAssistantMarkdown(bubble, text) {
  if (!text || text.length > RENDER_LIMIT) return;
  // 同一气泡可能先后发起多次渲染（流式追加）：只认最后一次，过期结果直接丢弃
  const seq = String((Number(bubble.dataset.renderSeq) || 0) + 1);
  bubble.dataset.renderSeq = seq;
  try {
    const data = await postRender(text);
    if (!data || !bubble.isConnected) return;   // 已撤回 / 对话已清空：丢弃结果
    if (bubble.dataset.renderSeq !== seq) return;
    bubble.innerHTML = data.html;
    bubble.classList.add('chat-markdown');
    addCodeCopyButtons(bubble);
    markScrollableTables(bubble);
    if (stick) scrollBottom();
  } catch {
    // 渲染是增强项：失败退回纯文本兜底，后续 delta 仍能继续显示
    if (bubble.isConnected && bubble.dataset.renderSeq === seq) {
      bubble.classList.remove('chat-markdown');
      bubble.textContent = text;
    }
  }
}

async function postRender(text) {
  const doFetch = () => fetch('/api/agent/render', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ content: text }),
  });
  let res = await doFetch();
  if (res.status === 401 && await renewToken()) res = await doFetch();   // 同 stream() 策略
  if (!res.ok) return null;
  const payload = await res.json();
  return (payload && payload.data) || null;
}

/* ------------------------------------------------------------------ 复制按钮 */
const SVG_NS = 'http://www.w3.org/2000/svg';
const COPY_RESET_MS = 1500;      // 对勾 / 失败状态的停留时长
// 图标集里没有对勾与下箭头：按图标集同样的 24×24 线稿就地画，颜色跟随按钮文字
const COPY_CHECK_PATH = 'M5 12.5l4.5 4.5L19 7.5';
const COPY_FAIL_PATH = 'M6 6l12 12M18 6L6 18';
const JUMP_DOWN_PATH = 'M12 5v14M5 12l7 7 7-7';

function svgNode(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

/** 线条图标：useId 取图标集里的图标，d 是就地画的路径；两者至少给一个。 */
function lineIcon(useId, d) {
  const svg = svgNode('svg', { class: 'icon', viewBox: '0 0 24 24', 'aria-hidden': 'true' });
  if (useId) svg.appendChild(svgNode('use', { href: useId }));
  if (d) svg.appendChild(svgNode('path', { d }));
  return svg;
}

/** 复制按钮 = 图标 + 文字；复制后文字与可访问名称一起变化。 */
function buildCopyButton(className, text) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = className;
  btn.dataset.copyText = text;
  btn.title = text;
  btn.setAttribute('aria-label', text);
  btn.appendChild(lineIcon('#i-copy'));
  const label = document.createElement('span');
  label.className = 'copy-label';
  label.textContent = text;
  btn.appendChild(label);
  return btn;
}

/** 复制后的按钮反馈：成功 → 对勾，失败 → 叉与「复制失败」；约 1.5 秒后恢复。 */
function flashCopy(btn, ok) {
  if (!btn) return;
  const text = btn.dataset.copyText || '复制';
  const paint = (state) => {
    const svg = btn.querySelector('.icon');
    const label = btn.querySelector('.copy-label');
    if (svg) {
      svg.textContent = '';
      if (state === 'ok') svg.appendChild(svgNode('path', { d: COPY_CHECK_PATH }));
      else if (state === 'fail') svg.appendChild(svgNode('path', { d: COPY_FAIL_PATH }));
      else svg.appendChild(svgNode('use', { href: '#i-copy' }));
    }
    btn.classList.toggle('is-ok', state === 'ok');
    btn.classList.toggle('is-fail', state === 'fail');
    const word = state === 'ok' ? '已复制' : (state === 'fail' ? '复制失败' : text);
    if (label) label.textContent = word;
    btn.setAttribute('aria-label', word);
  };
  window.clearTimeout(Number(btn.dataset.copyTimer) || 0);
  paint(ok ? 'ok' : 'fail');
  btn.dataset.copyTimer = String(window.setTimeout(() => {
    if (btn.isConnected) paint('');
  }, COPY_RESET_MS));
}

/** 围栏代码块包一层外壳 .chat-code：顶栏放语言（识别不出就不显示）与复制按钮，
 *  代码区自己横向滚动。不做语法高亮；事件统一走 #chat-messages 的点击委托。 */
function addCodeCopyButtons(root) {
  root.querySelectorAll('pre').forEach((pre) => {
    const host = pre.parentElement && pre.parentElement.classList.contains('chat-code')
      ? pre.parentElement
      : null;
    if (host) return;   // 已包过：重复渲染兜底
    const wrap = document.createElement('div');
    wrap.className = 'chat-code chat-code--framed';
    pre.replaceWith(wrap);
    const bar = document.createElement('div');
    bar.className = 'chat-code__bar';
    const code = pre.querySelector('code');
    const langClass = code
      ? Array.from(code.classList).find((name) => name.startsWith('language-') && name.length > 'language-'.length)
      : null;
    if (langClass) {
      const lang = document.createElement('span');
      lang.className = 'chat-code__lang';
      lang.textContent = langClass.slice('language-'.length);
      bar.appendChild(lang);
    }
    const btn = buildCopyButton('chat-code-copy', '复制代码');
    btn.dataset.copyCode = '';
    bar.appendChild(btn);
    wrap.append(bar, pre);
  });
}

/** 宽表格在窄侧栏里只能横滚：给可滚动容器加类，由 CSS 在右缘做渐隐提示。 */
function markScrollableTables(root) {
  root.querySelectorAll('table').forEach((table) => {
    // table 自身是 display:block + overflow-x:auto 的滚动容器；
    // 父级是气泡本身，给父级加遮罩会连正文一起淡化，所以类加在 table 上。
    table.classList.toggle('is-scrollable', table.scrollWidth > table.clientWidth + 1);
  });
}

async function copyCodeBlock(btn) {
  const host = btn.closest('.chat-code');
  const code = host && host.querySelector('pre > code');
  if (!code) return;
  const ok = await copyText(code.textContent);
  flashCopy(btn, ok);
  toast(ok ? '已复制' : '复制失败：剪贴板不可用', ok ? 'success' : 'error', 1400);
}

/** 整条消息复制：Markdown 气泡要剔除代码块外壳的顶栏（语言名与复制按钮），避免把它们带进剪贴板。 */
function bubblePlainText(msg) {
  const bubble = msg.querySelector('.chat-msg__bubble');
  if (!bubble) return '';
  if (!bubble.classList.contains('chat-markdown')) return bubble.textContent || '';
  const clone = bubble.cloneNode(true);
  clone.querySelectorAll('.chat-code__bar, [data-copy-code]').forEach((n) => n.remove());
  return clone.textContent || '';
}

/** 上下文切换处的一条细提示，便于回看某轮回复基于哪个文件。 */
function addContextNote(context) {
  firstHintRemoved();
  const el = document.createElement('div');
  el.className = 'chat-context-note';
  el.textContent = `上下文 · ${context.kind === 'dir' ? `${context.path}/` : context.path}`;
  el.title = '本轮消息携带的当前工作区';
  $('#chat-messages').appendChild(el);
  follow();
}

function addUser(text, cut) { return buildMessage('user', text, cut); }
function addAssistant(text) { return buildMessage('assistant', text); }
function addError(text) { return buildMessage('error', text); }

/* ------------------------------------------------------------------ 消息操作 */
async function onChatAction(e) {
  const codeBtn = e.target.closest('[data-copy-code]');
  if (codeBtn) { await copyCodeBlock(codeBtn); return; }
  const btn = e.target.closest('.chat-action');
  if (!btn) return;
  const msg = btn.closest('.chat-msg');
  if (!msg) return;
  const text = bubblePlainText(msg);
  const act = btn.dataset.act;

  if (act === 'copy') {
    const ok = await copyText(text);
    flashCopy(btn, ok);
    toast(ok ? '已复制' : '复制失败：剪贴板不可用', ok ? 'success' : 'error', 1400);
    return;
  }
  if (act === 'like' || act === 'dislike') { await rateMessage(msg, act, text); return; }
  if (act === 'undo') await undoMessage(msg);
}

/** 点赞 / 点踩：同一条再点一次即取消（clear），落盘后用于系统提示调教。 */
async function rateMessage(msg, act, text) {
  const rating = act === 'like' ? 'up' : 'down';
  const current = msg.dataset.rating || '';
  const next = current === rating ? 'clear' : rating;
  try {
    await api.post('/api/agent/feedback', {
      id: msg.dataset.id, rating: next, content: text, role: 'assistant',
    });
    msg.dataset.rating = next === 'clear' ? '' : next;
    msg.querySelectorAll('.chat-action').forEach((b) => {
      const on = (b.dataset.act === 'like' && next === 'up')
        || (b.dataset.act === 'dislike' && next === 'down');
      if (b.dataset.act === 'like' || b.dataset.act === 'dislike') b.setAttribute('aria-pressed', String(on));
    });
    const word = next === 'clear' ? '已取消评价' : (next === 'up' ? '已记录：有用' : '已记录：没用');
    toast(word, 'success', 1400);
  } catch (err) {
    toast(err.message || '反馈保存失败', 'error');
  }
}

/** 撤回用户消息：移除该条及其后的全部对话（含工具步骤），history 同步截断。 */
async function undoMessage(msg) {
  const cut = Number(msg.dataset.cut);
  if (!Number.isFinite(cut)) return;
  const ok = await confirmDialog('撤回这条消息？其后的对话会一并移除。', {
    title: '撤回消息', confirmText: '撤回', danger: true,
  });
  if (!ok) return;
  history = history.slice(0, cut);
  let node = msg;
  while (node) {
    const next = node.nextElementSibling;
    node.remove();
    node = next;
  }
  if (pendingEl && !pendingEl.isConnected) {
    destroyTypingVisual();
    pendingEl = null;
  }
  if (!document.querySelector('#chat-messages .chat-msg')) {
    $('#chat-messages').innerHTML = EMPTY_HINT;
  }
  unread = false;
  syncJump();
  toast('已撤回', 'success', 1200);
}

function argsSummary(args) {
  const s = JSON.stringify(args || {});
  return s.length > 90 ? `${s.slice(0, 90)}…` : s;
}

const TOOL_RESULT_LIMIT = 4000;
const STEP_STATUS_TEXT = { run: '运行中', wait: '等待确认', ok: '已完成', err: '失败' };

function spanOf(className, text) {
  const node = document.createElement('span');
  node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

function setToolStepStatus(step, status) {
  step.classList.remove('chat-step--run', 'chat-step--wait', 'chat-step--ok', 'chat-step--err');
  step.classList.add(`chat-step--${status}`);
  const mark = step.querySelector('.chat-step__status');
  if (mark) mark.textContent = STEP_STATUS_TEXT[status] || status;
}

function stepBlock(label, text, modifier = '') {
  const block = document.createElement('div');
  block.className = modifier ? `chat-step__block chat-step__block--${modifier}` : 'chat-step__block';
  block.appendChild(spanOf('chat-step__label', label));
  const pre = document.createElement('pre');
  pre.className = 'chat-step__pre';
  pre.textContent = text;
  block.appendChild(pre);
  return block;
}

/** 工具返回值可能是任意 JSON：转成可读文本；过长的截断，避免一条结果撑爆面板。 */
function resultText(value) {
  let text = '';
  if (typeof value === 'string') text = value;
  else if (value != null) {
    try { text = JSON.stringify(value, null, 2); } catch { text = String(value); }
  }
  if (text.length <= TOOL_RESULT_LIMIT) return text || '（无返回内容）';
  return `${text.slice(0, TOOL_RESULT_LIMIT)}\n…（结果过长，已截断；共 ${text.length} 字符）`;
}

/** 工具步骤是一条可折叠的记录：运行中展开显示参数，结束后自动收起为摘要，点击可展开看结果。 */
function addToolStep(ev, status = 'run') {
  firstHintRemoved();
  let el = $(`.chat-step[data-id="${CSS.escape(ev.id)}"]`);
  if (el) {
    setToolStepStatus(el, status);
    follow();
    return;
  }
  el = document.createElement('details');
  el.className = `chat-step chat-step--${status}`;
  el.dataset.id = ev.id;
  el.open = true;

  const summary = document.createElement('summary');
  summary.className = 'chat-step__summary';
  summary.title = '展开 / 收起这一步';
  summary.appendChild(spanOf('chat-step__caret', '▸'));
  summary.appendChild(spanOf('chat-step__status', STEP_STATUS_TEXT[status] || status));
  summary.appendChild(spanOf('chat-step__name', ev.name));
  const brief = spanOf('chat-step__args', argsSummary(ev.arguments));
  brief.title = JSON.stringify(ev.arguments || {});
  summary.appendChild(brief);

  const detail = document.createElement('div');
  detail.className = 'chat-step__detail';
  detail.appendChild(stepBlock('参数', JSON.stringify(ev.arguments || {}, null, 2)));
  el.append(summary, detail);

  $('#chat-messages').appendChild(el);
  follow();
}

function updateToolStep(ev) {
  const el = $(`.chat-step[data-id="${CSS.escape(ev.id)}"]`);
  if (!el) return;
  const detail = el.querySelector('.chat-step__detail');
  if (detail) {
    // 同一步骤再次执行时只保留最近一次的结果
    detail.querySelectorAll('.chat-step__block--result, .chat-step__block--bad').forEach((node) => node.remove());
    if (!ev.ok && ev.error) detail.appendChild(stepBlock('错误', ev.error, 'bad'));
    else if (ev.data !== undefined) detail.appendChild(stepBlock('结果', resultText(ev.data), 'result'));
  }
  setToolStepStatus(el, ev.ok ? 'ok' : 'err');
  el.open = false;   // 结束后自动收起为一行摘要
  follow();
}

/* ------------------------------------------------------------------ 界面意图 */
/** 让结果落到产品里：笔记进中心编辑区，目录/附件在左栏定位。 */
function handleUiEvent(ev) {
  if (!ev || ev.action !== 'open' || !ev.path) return;
  if (ev.kind === 'dir' || ev.kind === 'file') emit('open-folder', { path: ev.path, kind: ev.kind });
  else emit('open-note', ev.path);
}

/* ------------------------------------------------------------------ SSE 流 */
async function stream(body, onEvent) {
  aborter = new AbortController();
  const payload = JSON.stringify(body);
  const doFetch = () => fetch('/api/agent/chat', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: payload,
    signal: aborter.signal,
  });
  let res = await doFetch();
  // 本地 token 可能被吊销/清空：重签一次并重放（与 api.js 的 401 自愈同策略）
  if (res.status === 401 && await renewToken()) res = await doFetch();
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try { detail = (await res.json()).detail || detail; } catch { /* 非 JSON 响应 */ }
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      const line = frame.split('\n').find((l) => l.startsWith('data: '));
      if (line) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

function setStreaming(on_) {
  streaming = on_;
  syncButtons();
}

async function send() {
  if (streaming) return;
  const input = $('#chat-input');
  const text = input.value.trim();
  if (!text) return;
  if (!providerReady) { toast('请先配置 openai 协议的 Agent Provider', 'error'); return; }
  input.value = '';
  const context = effectiveContext();
  if (context) {
    const key = `${context.kind}:${context.path}`;
    if (key !== lastSentContext) { addContextNote(context); lastSentContext = key; }
  } else {
    lastSentContext = null;
  }
  activeContext = context;
  const cut = history.length;
  addUser(text, cut);
  history = [...history, { role: 'user', content: text }];
  await run({ messages: history, context });
}

async function run(body) {
  setStreaming(true);
  let doneData = null;
  // 本轮回复共用的助手气泡：流式输出会把一条回复拆成多条 message，合并进同一气泡
  let assistantEl = null;
  let assistantText = '';
  let renderTimer = null;
  let sawDelta = false;   // 已收到增量片段：终态 message 作为「最终全文」覆盖而非追加

  // 先摆一个「等待首个 token」占位：LeiBox ai-generating，失败时纯文字圆点
  pendingEl = addAssistantPending();
  assistantEl = pendingEl;
  mountTypingVisual(pendingEl).catch(() => {});

  const flushAssistantRender = () => {
    renderTimer = null;
    if (!assistantEl || !assistantEl.isConnected) return;
    const bubble = assistantEl.querySelector('.chat-msg__bubble');
    if (bubble) renderAssistantMarkdown(bubble, assistantText);
  };

  /** 渐进渲染节流：连续 delta 时最多每 APPEND_RENDER_DELAY 重渲染一次，避免闪烁与请求风暴。 */
  const scheduleRender = () => {
    if (renderTimer) return;
    renderTimer = window.setTimeout(flushAssistantRender, APPEND_RENDER_DELAY);
  };

  /** 首条 message / delta 新建气泡（buildMessage 内已渲染一次）；后续片段追加文本。 */
  const appendAssistant = (text) => {
    if (!assistantEl || !assistantEl.isConnected) {
      assistantEl = addAssistant(text);
      assistantText = text;
      return;
    }
    if (assistantEl.classList.contains('chat-msg--pending')) finishTyping(assistantEl);
    assistantText += text;
    const bubble = assistantEl.querySelector('.chat-msg__bubble');
    // 已渲染为 Markdown 的气泡不在每个片段里回退成纯文本（避免闪烁），
    // 由 120ms 节流的重渲染递进；尚未渲染成功时先更新纯文本，保证不丢字。
    if (bubble) {
      bubble.classList.add('is-streaming');
      if (!bubble.classList.contains('chat-markdown')) bubble.textContent = assistantText;
    }
    follow();
    scheduleRender();
  };

  /** 终态 message：以完整正文覆盖（流式已显示的部分不重复拼接）。 */
  const replaceAssistant = (text) => {
    if (!assistantEl || !assistantEl.isConnected) {
      assistantEl = addAssistant(text);
      assistantText = text;
      return;
    }
    if (assistantEl.classList.contains('chat-msg--pending')) finishTyping(assistantEl);
    assistantText = text;
    const bubble = assistantEl.querySelector('.chat-msg__bubble');
    if (bubble && !bubble.classList.contains('chat-markdown')) bubble.textContent = text;
    follow();
    scheduleRender();
  };

  try {
    await stream(body, (ev) => {
      switch (ev.type) {
        case 'delta': if (ev.content) { sawDelta = true; appendAssistant(ev.content); } break;
        case 'tool_call': addToolStep(ev); break;
        case 'tool_result': updateToolStep(ev); break;
        case 'confirm_required': addToolStep(ev, 'wait'); break;
        case 'message':
          if (!ev.content) break;
          if (sawDelta) replaceAssistant(ev.content);
          else appendAssistant(ev.content);
          break;
        case 'ui': handleUiEvent(ev); break;
        case 'error': addError(ev.message || '未知错误'); break;
        case 'done': doneData = ev; break;
        default: break;
      }
    });
  } catch (err) {
    if (err.name === 'AbortError') addError('已停止本次回答');
    else addError(err.message || String(err));
  } finally {
    // 收尾：把待渲染的合并文本立刻补渲染，再结束本轮（done / error / AbortError 都走这里）
    if (renderTimer) {
      window.clearTimeout(renderTimer);
      flushAssistantRender();
    }
    if (assistantEl && assistantEl.isConnected) {
      const bubble = assistantEl.querySelector('.chat-msg__bubble');
      if (bubble) bubble.classList.remove('is-streaming');
    }
    // 一个 token 都没等到（报错 / 立即停止）：撤掉占位气泡，错误信息单独一条
    if (pendingEl && pendingEl.isConnected && pendingEl.classList.contains('chat-msg--pending')) {
      pendingEl.remove();
    }
    pendingEl = null;
    assistantEl = null;
    assistantText = '';
    sawDelta = false;
    setStreaming(false);
    aborter = null;
  }
  if (!doneData) return;
  history = doneData.messages || history;
  if (doneData.pending) {
    await handleConfirm(doneData);
  } else {
    emit('tree-refresh');
  }
}

/** 危险操作确认：允许 → resume 强制执行；拒绝 → tool 消息回喂，模型继续作答。 */
async function handleConfirm(done) {
  const p = done.pending;
  const allowed = await askConfirm({
    title: '智能体危险操作确认',
    message: `即将执行 ${p.name}，参数：${JSON.stringify(p.arguments || {})}`,
    danger: true,
    confirmText: '允许执行',
    cancelText: '拒绝',
  });
  if (allowed) {
    await run({ messages: done.messages, resume: { id: p.id }, context: activeContext });
    return;
  }
  addError(`已拒绝执行 ${p.name}`);
  const msgs = [...done.messages, {
    role: 'tool',
    tool_call_id: p.id,
    content: JSON.stringify({ code: 1, data: null, message: '用户拒绝了此操作' }),
  }];
  await run({ messages: msgs, context: activeContext });
}