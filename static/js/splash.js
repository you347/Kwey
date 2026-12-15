/* ============ Kwey 开屏：交互式拉链 + 选择知识库 ============
   设计意图：拉链 = 解压知识库。品牌字标入场后拉头停在起点"呼吸"引导，
   用户按住拉头沿右上→左下对角线拖动，链齿按进度实时分离；
   拖到末端（≥97%）触发揭幕，中途松手整条回弹；「跳过」按钮、回车或 Esc 可直接揭幕。
   揭幕后：已恢复知识库则直达工作区，否则展示「选择知识库」层（首次启动向导的第 1 步，
   后两步见 wizard.js）。
   动效只操作 transform/opacity；prefers-reduced-motion 下整段跳过；
   同一次使用内（sessionStorage）只出现一次，重新打开后再次出现。
   ================================================================ */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { $, bindFolderPicker, confirmDialog, escapeHtml } from './utils.js';

const TOOTH_MS = 280;       // 单颗齿分离过渡时长
const SLIDE_MS = 620;       // 两半遮罩滑出时长
const BRAND_HOLD = 350;     // 字标停留后才允许交互
const TOOTH_PITCH = 30;     // 齿距 px
const OPEN_AT = 0.97;       // 拉到该进度即揭幕
const START_AT = 0.035;     // 拉头初始进度：保证在视口内可抓取
const DRAG_GAIN = 1 / 0.78; // 拖动增益：拖屏宽 78% 的位移即可拉满
const LS_KEY = 'kwey-last-vault';
const SEEN_KEY = 'kwey.splash.seen'; // 本次使用内已经出现过开屏

const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* ---------------------------------------------------------------- 拉链构建 */

/** 沿"右上→左下"对角线布置齿排与拉头，返回几何信息。 */
function buildZip() {
  const W = innerWidth;
  const H = innerHeight;
  const len = Math.hypot(W, H) + 90;
  const zip = $('#splash-zip');
  const glow = $('#splash-glow');

  // 容器原点放在右上角，旋转后 +x 轴指向左下角
  const angle = Math.atan2(H, -W); // 屏幕坐标系（y 向下）
  zip.style.left = `${W}px`;
  zip.style.top = '0px';
  zip.style.transform = `rotate(${angle}rad)`;
  zip.style.marginTop = '-38px';   // 中线贴合裂缝

  glow.style.width = `${len}px`;
  glow.style.transform = `rotate(${angle}rad)`;

  const svg = zip.querySelector('svg');
  // 金属质感用主题 token 上色：三套皮肤 × 明暗下都与裂缝光晕协调
  const defs = `
    <defs>
      <linearGradient id="zip-metal" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" style="stop-color: var(--text)"/>
        <stop offset="0.45" style="stop-color: var(--text-secondary)"/>
        <stop offset="1" style="stop-color: var(--text-dim)"/>
      </linearGradient>
    </defs>`;
  const teethTop = [];
  const teethBottom = [];
  const count = Math.ceil(len / TOOTH_PITCH) + 2;
  for (let i = 0; i < count; i += 1) {
    const x = i * TOOTH_PITCH;
    teethTop.push(`<rect data-i="${i}" x="${x}" y="20" width="13" height="9" rx="2.2"
      fill="url(#zip-metal)" style="opacity: .82"/>`);
    teethBottom.push(`<rect data-i="${i}" x="${x + TOOTH_PITCH / 2}" y="38" width="13" height="9" rx="2.2"
      fill="url(#zip-metal)" style="opacity: .82"/>`);
  }
  // 拉头 + 加大命中区（透明 rect，桌面/触屏都易抓取）
  const slider = `
    <g id="zip-slider" transform="translate(-34, 23)">
      <rect x="-24" y="-26" width="96" height="84" fill="transparent" style="pointer-events:all;cursor:grab"/>
      <path d="M0 8 L14 0 L34 6 L34 24 L14 30 L0 22 Z" fill="url(#zip-metal)"/>
      <path d="M13 9 L22 12 M13 15 L24 15 M13 21 L22 18"
        style="stroke: var(--bg); stroke-width: 1.6; fill: none; opacity: .5" stroke-linecap="round"/>
      <rect x="30" y="12" width="4" height="8" rx="1.5" style="fill: var(--bg)"/>
      <path d="M36 15 h14 a3 3 0 0 1 3 3 v10 a3 3 0 0 1 -3 3 h-8 a3 3 0 0 1 -3 -3 Z"
            fill="none" style="stroke: var(--text-secondary)" stroke-width="3.4" stroke-linejoin="round"/>
    </g>`;
  svg.innerHTML = `${defs}
    <g id="teeth-top">${teethTop.join('')}</g>
    <g id="teeth-bottom">${teethBottom.join('')}</g>
    ${slider}`;

  return {
    len, count, angle,
    sliderEl: svg.querySelector('#zip-slider'),
    hitEl: svg.querySelector('#zip-slider rect'),
    topTeeth: [...svg.querySelectorAll('#teeth-top rect')],
    bottomTeeth: [...svg.querySelectorAll('#teeth-bottom rect')],
    glowEl: glow,
    tipEl: $('#splash-tip'),
    meterEl: ensureMeter(),
  };
}

/** 底部进度条（首次构建）：只做视觉反馈，不影响揭幕判定。 */
function ensureMeter() {
  const splash = $('#splash');
  if (!splash) return null;
  let meter = splash.querySelector('.splash__meter');
  if (!meter) {
    meter = document.createElement('div');
    meter.className = 'splash__meter';
    meter.setAttribute('aria-hidden', 'true');
    meter.innerHTML = '<span class="splash__meter-fill"></span>';
    splash.appendChild(meter);
  }
  return meter.querySelector('.splash__meter-fill');
}

/* ---------------------------------------------------------------- 交互编排 */

/** 交互式拉开：按住拉头拖动；齿按进度分离；松手回弹；拉满揭幕。 */
function enableInteractiveZip(zip) {
  const { len, count, angle, sliderEl, hitEl, topTeeth, bottomTeeth, glowEl, tipEl, meterEl } = zip;
  const splash = $('#splash');
  const dirX = Math.cos(angle);
  const dirY = Math.sin(angle);
  const easing = 'cubic-bezier(0.16, 1, 0.3, 1)';
  let progress = START_AT;
  let dragging = false;
  let originX = 0;
  let originY = 0;
  let dragBase = START_AT;
  let settled = false; // 已揭幕，忽略后续指针事件

  // 拉头定位（START_AT 进度确保在视口内）
  const placeSlider = (p, immediate) => {
    sliderEl.style.transition = immediate ? 'none' : `transform 0.3s ${easing}`;
    sliderEl.style.transform = `translate(${p * len - 34}px, 23px)`;
  };
  placeSlider(START_AT, true);

  // 呼吸引导：拉头微微前探，提示可拖（拖动开始时取消）
  const breathe = sliderEl.animate(
    [
      { transform: `translate(${START_AT * len - 34}px, 23px)` },
      { transform: `translate(${START_AT * len - 22}px, 23px)` },
      { transform: `translate(${START_AT * len - 34}px, 23px)` },
    ],
    { duration: 1600, delay: BRAND_HOLD, iterations: Infinity, easing: 'ease-in-out' },
  );

  // 齿状态切换：CSS transition 负责平滑，每帧只翻转个别齿
  const toothOpen = (el, open, row) => {
    if (open) {
      el.style.opacity = '0.3';
      el.style.transform = row === 'top'
        ? 'translateY(-16px) rotate(-6deg)'
        : 'translateY(16px) rotate(6deg)';
    } else {
      el.style.opacity = '';
      el.style.transform = '';
    }
  };
  const applyTeeth = (p) => {
    const n = Math.round(p * count);
    for (let i = 0; i < count; i += 1) {
      toothOpen(topTeeth[i], i < n, 'top');
      toothOpen(bottomTeeth[i], i < n, 'bottom');
    }
  };
  applyTeeth(START_AT); // 起点处最前几颗齿呈已开状态

  const setProgress = (p) => {
    progress = Math.min(1, Math.max(START_AT * 0.5, p));
    placeSlider(progress, true);
    applyTeeth(progress);
    glowEl.style.opacity = String(0.15 + progress * 0.75);
    if (meterEl) meterEl.style.width = `${Math.round(progress * 100)}%`;
    if (progress > 0.05 && tipEl) tipEl.classList.add('is-read');
  };

  const onDown = (e) => {
    if (settled || performance.now() < BRAND_HOLD) return;
    dragging = true;
    breathe.cancel();
    hitEl.style.cursor = 'grabbing';
    splash?.classList.add('is-dragging');
    originX = e.clientX;
    originY = e.clientY;
    dragBase = progress;
    try { hitEl.setPointerCapture(e.pointerId); } catch { /* 指针已离开等情况：捕获不到也不中断拖动 */ }
    e.preventDefault();
  };
  const onMove = (e) => {
    if (!dragging || settled) return;
    const proj = (e.clientX - originX) * dirX + (e.clientY - originY) * dirY;
    setProgress(dragBase + (proj / len) * DRAG_GAIN);
    if (progress >= OPEN_AT) settleOpen();
  };
  const onUp = (e) => {
    if (!dragging) return;
    dragging = false;
    splash?.classList.remove('is-dragging');
    try { hitEl.releasePointerCapture(e.pointerId); } catch { /* noop */ }
    if (settled) return;
    // 未拉满 → 回弹：拉头滑回起点，齿复位
    placeSlider(START_AT, false);
    applyTeeth(START_AT);
    glowEl.style.opacity = '';
    progress = START_AT;
    if (meterEl) meterEl.style.width = `${Math.round(START_AT * 100)}%`;
    hitEl.style.cursor = 'grab';
  };

  function settleOpen() {
    settled = true;
    dragging = false;
    splash?.classList.remove('is-dragging');
    placeSlider(1, false);
    applyTeeth(1);
    if (meterEl) meterEl.style.width = '100%';
    if (tipEl) tipEl.classList.add('is-read');
    window.removeEventListener('keydown', onKeydown, true);
    skipBtn?.blur();
    // 拉头坠落实场
    sliderEl.animate(
      [
        { transform: `translate(${len - 34}px, 23px)`, opacity: 1 },
        { transform: `translate(${len - 10}px, 62px) rotate(26deg)`, opacity: 0 },
      ],
      { duration: 420, easing, fill: 'forwards' },
    );
    setTimeout(() => finishSplash(splashTarget), 160);
  }

  hitEl.addEventListener('pointerdown', onDown);
  hitEl.addEventListener('pointermove', onMove);
  hitEl.addEventListener('pointerup', onUp);
  hitEl.addEventListener('pointercancel', onUp);

  // 不拖动也能揭幕：「跳过」按钮与回车 / Esc，和拉满走同一套揭幕动画。
  // 监听挂在 window 的捕获阶段，先于主界面的全局快捷键（hotkeys.js）收到按键。
  const skipBtn = splash?.querySelector('.splash__skip');
  const skip = () => { if (!settled) settleOpen(); };
  const onKeydown = (e) => {
    if (e.key === 'Tab') {
      // 开屏是模态的：Tab 不进入被盖住的主界面，停留在「跳过」按钮上
      e.preventDefault();
      skipBtn?.focus();
    } else if (e.key === 'Enter' || e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      skip();
    }
  };
  window.addEventListener('keydown', onKeydown, true);
  skipBtn?.addEventListener('click', skip);
  skipBtn?.focus({ preventScroll: true });
}

/* ---------------------------------------------------------------- 揭幕流程 */

function finishSplash(openTarget) {
  const splash = $('#splash');
  if (!splash) return;
  markSplashSeen();
  splash.classList.add('is-open');
  setTimeout(() => {
    if (openTarget === 'picker') showPicker();
  }, 140);
  setTimeout(() => splash.remove(), SLIDE_MS + 160);
}

function initSplash() {
  const splash = $('#splash');
  if (splash) {
    // 开屏可交互（拖动拉头、跳过）期间不能对辅助技术隐藏：按模态对话框暴露；
    // 页面里的 aria-hidden="true" 是不播放时的初始状态，纯装饰的遮罩与拉链仍在无障碍树之外
    splash.removeAttribute('aria-hidden');
    splash.setAttribute('role', 'dialog');
    splash.setAttribute('aria-modal', 'true');
    splash.setAttribute('aria-label', 'Kwey 开屏');
    splash.querySelectorAll('.splash__half, .splash__glow, .splash__zip').forEach((el) => {
      el.setAttribute('aria-hidden', 'true');
    });
  }
  const zip = buildZip();
  enableInteractiveZip(zip);
}

/** 本次使用内是否已经出现过开屏；禁用站点数据时读不到，按「没出现过」处理。 */
function splashSeen() {
  try { return sessionStorage.getItem(SEEN_KEY) === '1'; } catch { return false; }
}

function markSplashSeen() {
  try { sessionStorage.setItem(SEEN_KEY, '1'); } catch { /* 记不住就下次仍出现，不影响使用 */ }
}

/* ---------------------------------------------------------------- 选择知识库 */

let splashTarget = 'picker'; // 'picker' | 'app'
let switching = false;
let takeOverOpen = null;     // 向导注册的接管函数：返回 true 表示打开成功后选择层先不收起

/** 注册「打开知识库成功后」的接管函数（首次启动向导使用）；传 null 取消。 */
export function setPickerTakeOver(fn) {
  takeOverOpen = typeof fn === 'function' ? fn : null;
}

/** 显示选择知识库层（首次揭开，或从欢迎屏重新进入向导）：回到第 1 步并刷新最近列表。 */
export function showPicker() {
  const picker = $('#picker');
  if (!picker) return;
  picker.classList.remove('hidden', 'is-done');
  requestAnimationFrame(() => picker.classList.add('in'));
  renderPicker();
  setTimeout(() => $('#picker-path')?.focus(), 450);
}

/** 格式化最近打开时间为本地 YYYY-MM-DD HH:mm；解析失败返回原串。 */
function formatTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 渲染最近知识库列表；失败时显示错误文案，手动输入路径仍可用。 */
async function renderPicker() {
  const box = $('#picker-recent');
  if (!box) return;
  box.innerHTML = '<div class="panel-empty">正在加载最近知识库…</div>';
  let data;
  try {
    data = await api.get('/api/vaults/recent');
  } catch (err) {
    const msg = err && err.message ? err.message : '最近知识库加载失败';
    box.innerHTML = `<div class="panel-empty">${escapeHtml(msg)}</div>`;
    return;
  }
  const items = (data && Array.isArray(data.items) ? data.items : []).slice(0, 20);
  if (!items.length) {
    box.innerHTML = '<div class="panel-empty">（还没有知识库，选择文件夹创建第一个）</div>';
    return;
  }
  box.innerHTML = items.map((item) => {
    const missing = !item.exists;
    const cls = `picker__item${missing ? ' picker__item--missing' : ''}`;
    const disabled = missing ? ' disabled aria-disabled="true"' : '';
    const path = escapeHtml(item.path);
    return `<button type="button" class="${cls}" data-path="${path}"${disabled}>
      <span class="picker__item-name">${escapeHtml(item.name || item.path)}</span>
      <span class="picker__item-path">${path}</span>
      <span class="picker__item-time">${missing ? '目录缺失 · ' : ''}${escapeHtml(formatTime(item.last_opened))}</span>
    </button>`;
  }).join('');
}

function setBusy(busy) {
  const btn = $('#picker-submit');
  if (!btn) return;
  btn.disabled = busy;
  btn.textContent = busy ? '正在打开…' : '打开 / 注册知识库';
}

/** 打开/注册知识库：409 时二次确认后带 force 重试一次。 */
async function openVault(path) {
  const target = String(path || '').trim();
  const status = $('#picker-status');
  if (!target) {
    if (status) status.textContent = '请选择文件夹，或输入绝对路径';
    $('#picker-path')?.focus();
    return;
  }
  if (switching) return;
  switching = true;
  setBusy(true);
  if (status) status.textContent = '';
  try {
    let info;
    try {
      info = await api.post('/api/vault/open', { path: target });
    } catch (err) {
      if (err && err.code === 409) {
        const ok = await confirmDialog(`${err.message}\n\n仍然打开吗？`, {
          title: '选择知识库根文件夹', danger: true, confirmText: '仍然打开',
        });
        if (!ok) {
          if (status) status.textContent = err.message || '打开失败';
          return;
        }
        info = await api.post('/api/vault/open', { path: target, force: true });
      } else {
        throw err;
      }
    }
    localStorage.setItem(LS_KEY, target);
    // 首次启动向导接管后续步骤时，选择层先不收起，由向导在结束时收起
    if (!(takeOverOpen && takeOverOpen(info))) hidePicker();
    emit('vault-opened', info);
  } catch (err) {
    if (status) status.textContent = err && err.message ? err.message : '打开失败';
  } finally {
    switching = false;
    setBusy(false);
  }
}

/** 收起选择层：淡出后仍留在页面里，欢迎屏的按钮可以再次进入。 */
export function hidePicker() {
  $('#picker')?.classList.add('is-done');
}

/** 跳过选择：收起选择层，进入应用欢迎屏。 */
function skipPicker() {
  hidePicker();
}

function bindPicker() {
  const recent = $('#picker-recent');
  if (recent) {
    recent.addEventListener('click', (e) => {
      const item = e.target.closest('.picker__item');
      if (!item || item.disabled || item.classList.contains('picker__item--missing')) return;
      openVault(item.dataset.path);
    });
    recent.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const item = e.target.closest('.picker__item');
      if (!item) return;
      e.preventDefault();
      if (item.disabled || item.classList.contains('picker__item--missing')) return;
      openVault(item.dataset.path);
    });
  }
  $('#picker-submit')?.addEventListener('click', () => openVault($('#picker-path')?.value));
  const input = $('#picker-path');
  input?.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    openVault(input.value);
  });
  // 系统文件夹选择（仅桌面模式 pywebview 桥可用时显示按钮）
  bindFolderPicker('picker-pick', 'picker-path');
  $('#picker-skip')?.addEventListener('click', skipPicker);
}

/* ---------------------------------------------------------------- 入口 */

async function boot() {
  bindPicker();
  if (reduceMotion || splashSeen()) {
    // 降级：减少动效，或本次使用内已经出现过——跳过整段动画，直接揭示目标界面
    $('#splash')?.remove();
    await revealWithoutSplash();
    return;
  }
  try {
    const health = await api.get('/api/health');
    splashTarget = health && health.vault ? 'app' : 'picker';
  } catch {
    splashTarget = 'picker';
  }
  if (splashTarget === 'app') $('#picker')?.remove();
  initSplash();
}

async function revealWithoutSplash() {
  let hasVault = false;
  try {
    const health = await api.get('/api/health');
    hasVault = Boolean(health && health.vault);
  } catch { /* 视作未打开，进入选择层 */ }
  if (hasVault) {
    $('#picker')?.remove();
    return;
  }
  const picker = $('#picker');
  if (!picker) return;
  picker.classList.remove('hidden');
  picker.classList.add('in');
  renderPicker();
  $('#picker-path')?.focus();
}

boot().catch((err) => {
  // 兜底：开屏任何异常都不能挡住主界面，仍展示选择知识库层
  document.getElementById('splash')?.remove();
  const picker = document.getElementById('picker');
  if (picker) {
    picker.classList.remove('hidden');
    picker.classList.add('in');
  }
  reportError(err);
});