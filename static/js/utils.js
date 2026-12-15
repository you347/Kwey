/* 通用工具：防抖、模糊匹配、路径处理、HTML 转义、Toast。 */

import { askConfirm } from './dialog.js';

/** 防抖：返回带 flush/cancel 的新函数。 */
export function debounce(fn, wait = 250) {
  let timer = null;
  function wrapped(...args) {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; fn(...args); }, wait);
  }
  wrapped.cancel = () => { clearTimeout(timer); timer = null; };
  wrapped.flush = (...args) => { wrapped.cancel(); fn(...args); };
  return wrapped;
}

/** HTML 转义。 */
export function escapeHtml(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

/**
 * 空态 / 纯文本提示统一走 DOM builder：文本一律经 textContent 落地，
 * 不再为了一句静态文案使用 innerHTML（Phase 2-B 危险 sink 收口）。
 * @param {HTMLElement} container 容器
 * @param {string} text 纯文本（可含任意用户内容，不解释为 HTML）
 * @param {{className?: string, error?: boolean}} [opts]
 */
export function setEmpty(container, text, { className = 'panel-empty', error = false } = {}) {
  if (!container) return null;
  container.textContent = '';
  const el = document.createElement('div');
  el.className = error ? `${className} ${className}--error` : className;
  el.textContent = String(text == null ? '' : text);
  container.appendChild(el);
  return el;
}

/** vault 相对路径取文件名。 */
export function basename(p) {
  const parts = String(p || '').replace(/\\/g, '/').split('/');
  return parts[parts.length - 1] || '';
}

/** vault 相对路径取目录部分（无目录返回 ''）。 */
export function dirname(p) {
  const norm = String(p || '').replace(/\\/g, '/');
  const idx = norm.lastIndexOf('/');
  return idx === -1 ? '' : norm.slice(0, idx);
}

/** 去掉 .md 扩展名。 */
export function stripMd(name) {
  return String(name || '').replace(/\.(md|markdown)$/i, '');
}

/** 模糊匹配评分：query 为 text 的子序列则返回分数（越大越好），否则 -1。 */
export function fuzzyScore(query, text) {
  const q = String(query || '').toLowerCase();
  const t = String(text || '').toLowerCase();
  if (!q) return 0;
  if (!t.includes(q[0]) && t.indexOf(q[0]) === -1) return -1;
  let score = 0;
  let ti = 0;
  let streak = 0;
  for (const ch of q) {
    const found = t.indexOf(ch, ti);
    if (found === -1) return -1;
    streak = found === ti ? streak + 1 : 0;
    score += 1 + streak * 2;
    if (found === 0) score += 4;
    if (found > 0 && /[\s/\\-]/.test(t[found - 1])) score += 2;
    ti = found + 1;
  }
  return score - Math.floor(t.length / 20);
}

/** Toast 提示（退场带淡出动画）；返回元素，便于调用方提前移除。
 *  actions：可选的按钮列表 [{ label, primary, onClick }]，用于不打断输入的轻量询问；
 *  点任一按钮都会先收起这条提示，再调用该按钮的 onClick。 */
export function toast(message, type = 'info', duration = 3200, actions = null) {
  const box = document.getElementById('toasts');
  if (!box) return null;
  const kind = type === 'error' ? 'error' : (type === 'success' ? 'success' : 'info');
  const el = document.createElement('div');
  el.className = `toast toast--${kind}`;
  el.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  if (Array.isArray(actions) && actions.length) {
    const text = document.createElement('span');
    text.className = 'toast__text';
    text.textContent = message;
    el.appendChild(text);
    const bar = document.createElement('span');
    bar.className = 'toast__actions';
    for (const action of actions) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = action.primary ? 'btn btn--mini btn--primary' : 'btn btn--mini btn--ghost';
      btn.textContent = action.label;
      btn.addEventListener('click', () => { leave(); if (action.onClick) action.onClick(); });
      bar.appendChild(btn);
    }
    el.appendChild(bar);
  } else {
    el.textContent = message;
  }
  if (!box.hasAttribute('role')) {
    box.setAttribute('role', 'region');
    box.setAttribute('aria-live', 'polite');
    box.setAttribute('aria-label', '通知');
  }
  box.appendChild(el);
  let timer = setTimeout(leave, duration);
  function leave() {
    clearTimeout(timer);
    if (el.classList.contains('toast--out')) return;
    el.classList.add('toast--out');
    setTimeout(() => el.remove(), 200);
  }
  return el;
}

/** 打开浮层（移除 hidden，并清掉正在播的退场态）。 */
export function showOverlay(el) {
  if (!el) return;
  el.classList.remove('is-closing');
  el.classList.remove('hidden');
}

/** 关闭浮层：先播 is-closing 退场动画，动画结束（或兜底超时）后再隐藏。 */
export function hideOverlay(el) {
  if (!el || el.classList.contains('hidden')) return;
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    el.classList.add('hidden');
    return;
  }
  el.classList.add('is-closing');
  const done = () => {
    // 期间可能被重新打开（showOverlay 已清掉 is-closing），此时不要隐藏
    if (!el.classList.contains('is-closing')) return;
    el.classList.remove('is-closing');
    el.classList.add('hidden');
  };
  el.addEventListener('animationend', done, { once: true });
  setTimeout(done, 400);
}

/** 确认浮层（应用内样式化对话框，异步）。 */
export function confirmDialog(message, opts = {}) {
  return askConfirm({ title: opts.title || '请确认', message, ...opts });
}

/** 复制到剪贴板（Clipboard API 不可用时降级 execCommand）。 */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

/** 复制 vault 相对路径并提示结果（右键菜单/状态栏共用）。 */
export async function copyPath(path) {
  const ok = await copyText(path);
  toast(ok ? `路径已复制：${path}` : '复制失败：剪贴板不可用', ok ? 'success' : 'error', 1800);
}

/** 保存状态文案 → 语义 kind（状态圆点着色用）。 */
export function saveStateKind(text) {
  if (!text) return '';
  if (text.startsWith('已保存')) return 'saved';
  if (text === '保存失败') return 'error';
  return 'editing';
}

/** 字数统计（中文按字、英文按词）。 */
export function wordCount(text) {
  if (!text) return 0;
  const cjk = (text.match(/[\u4e00-\u9fff\u3400-\u4dbf]/g) || []).length;
  const words = (text.replace(/[\u4e00-\u9fff\u3400-\u4dbf]/g, ' ').match(/[A-Za-z0-9_]+/g) || []).length;
  return cjk + words;
}

/**
 * 把一个固定定位的浮层贴着锚点摆放：先试首选方向，放不下就翻到对侧，再不行换到另一条轴；
 * 四个方向都放不下时留在首选方向并夹到窗口内。写入 left / top，并把最终方向记在 data-side 上
 * （样式据此调整进场位移的方向）。调用前浮层必须已经渲染，可以先用 visibility: hidden 量尺寸。
 * @param {HTMLElement} tip position: fixed 的浮层
 * @param {HTMLElement} anchor 锚点
 * @param {{ side?: 'right'|'left'|'bottom'|'top', align?: 'start'|'center'|'end', gap?: number, pad?: number }} [opts]
 *   side 首选方向；align 浮层在另一条轴上与锚点的对齐方式；gap 与锚点的间距；pad 与窗口边缘的最小间距
 * @returns {{ side: string, left: number, top: number }} 最终的方向与位置
 */
export function placeBeside(tip, anchor, { side = 'bottom', align = 'start', gap = 6, pad = 8 } = {}) {
  const a = anchor.getBoundingClientRect();
  const width = tip.offsetWidth;
  const height = tip.offsetHeight;
  const vw = document.documentElement.clientWidth;
  const vh = window.innerHeight;
  const opposite = { right: 'left', left: 'right', bottom: 'top', top: 'bottom' };
  const sideways = side === 'left' || side === 'right';
  const candidates = [side, opposite[side], ...(sideways ? ['bottom', 'top'] : ['right', 'left'])];
  const place = (s) => {
    const onSide = s === 'left' || s === 'right';
    const main = { right: a.right + gap, left: a.left - gap - width, bottom: a.bottom + gap, top: a.top - gap - height }[s];
    const span = onSide ? a.height : a.width;
    const size = onSide ? height : width;
    const start = onSide ? a.top : a.left;
    const shift = align === 'center' ? (span - size) / 2 : (align === 'end' ? span - size : 0);
    const cross = start + shift;
    return onSide ? { side: s, left: main, top: cross } : { side: s, left: cross, top: main };
  };
  const inside = (p) => p.left >= pad && p.top >= pad && p.left + width <= vw - pad && p.top + height <= vh - pad;
  const options = candidates.map(place);
  const pick = options.find(inside) || options[0];
  pick.left = Math.max(pad, Math.min(pick.left, vw - width - pad));
  pick.top = Math.max(pad, Math.min(pick.top, vh - height - pad));
  tip.style.left = `${Math.round(pick.left)}px`;
  tip.style.top = `${Math.round(pick.top)}px`;
  if (tip.dataset.side !== pick.side) tip.dataset.side = pick.side;
  return pick;
}
/* ---------------- 折叠 / 展开时的高度过渡 ---------------- */
const heightAnims = new WeakMap();

/**
 * 把一次折叠或展开变成一段高度过渡。折叠状态下元素仍用它原来的隐藏方式（例如 display: none），
 * 所以收起的内容不占布局、也不能被 Tab 聚焦；过渡只在切换的那一刻播放。
 * @param {HTMLElement} el 高度发生变化的外层元素
 * @param {boolean} open true = 展开，false = 收起
 * @param {() => void} sync 切换显示状态的函数：展开时在过渡开始前调用，收起时在过渡结束后调用
 * @param {{ animate?: boolean, floor?: number | (() => number) }} [opts]
 *   animate 为 false（或系统开启了「减少动效」）时不过渡，直接调用 sync；
 *   floor 是收起后仍然保留的高度（默认 0），可以传函数（在需要时才求值）。时长与缓动取自动效令牌。
 */
export function animateHeight(el, open, sync, { animate = true, floor = 0 } = {}) {
  const running = heightAnims.get(el);
  const current = running ? el.getBoundingClientRect().height : 0;
  if (running) {  // 过渡中途反向：从当前高度接着走，不从头播放
    running.onfinish = null;
    running.cancel();
    heightAnims.delete(el);
  }
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!animate || reduce || typeof el.animate !== 'function') { sync(); return; }
  const root = getComputedStyle(document.documentElement);
  const duration = parseFloat(root.getPropertyValue('--dur-2')) || 180;
  const easing = root.getPropertyValue('--ease-out').trim() || 'ease-out';
  const restHeight = () => (typeof floor === 'function' ? floor() : floor);
  // 过渡期间高度由动画接管：min-height 会让元素收不到目标高度，超出部分裁掉
  const frames = (from, to) => [
    { height: `${from}px`, minHeight: '0px', overflow: 'clip' },
    { height: `${to}px`, minHeight: '0px', overflow: 'clip' },
  ];
  if (open) {
    sync();
    const to = el.getBoundingClientRect().height;
    const from = running ? current : restHeight();
    if (to <= from + 0.5) return;
    const anim = el.animate(frames(from, to), { duration, easing });
    heightAnims.set(el, anim);
    anim.onfinish = () => { if (heightAnims.get(el) === anim) heightAnims.delete(el); };
  } else {
    const from = running ? current : el.getBoundingClientRect().height;
    const rest = restHeight();
    if (from <= rest + 0.5) { sync(); return; }
    const anim = el.animate(frames(from, rest), { duration, easing, fill: 'forwards' });
    heightAnims.set(el, anim);
    anim.onfinish = () => {
      if (heightAnims.get(el) !== anim) return;
      heightAnims.delete(el);
      sync();
      anim.cancel();
    };
  }
}

export function $(sel, root = document) { return root.querySelector(sel); }
export function $all(sel, root = document) { return Array.from(root.querySelectorAll(sel)); }

/**
 * 绑定"选择文件夹"按钮（仅 pywebview 桥可用时显示；纯浏览器拿不到绝对路径，保持隐藏）。
 * 选定后写入 inputId 对应输入框。
 */
export function bindFolderPicker(btnId, inputId) {
  let tries = 0;
  const tryBind = () => {
    const api = window.pywebview && window.pywebview.api;
    if (api && typeof api.pick_folder === 'function') {
      const btn = document.getElementById(btnId);
      const input = document.getElementById(inputId);
      if (!btn || !input) return;
      btn.classList.remove('hidden');
      btn.addEventListener('click', async () => {
        try {
          const path = await api.pick_folder();
          if (path) {
            input.value = path;
            input.dispatchEvent(new Event('change'));
            input.focus();
          }
        } catch { /* 用户取消或桥异常：忽略 */ }
      });
    } else if (tries++ < 12) {
      setTimeout(tryBind, 300);  // pywebview 桥异步注入，最多等 ~3.6s
    }
  };
  tryBind();
}
