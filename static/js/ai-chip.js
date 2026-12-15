/* 「会调用模型」标识：给会请求生成模型的操作入口统一加的小标签。
 *
 * 只负责展示（图标 + 文字），全部用 createElement / textContent 创建。
 * 是否调用模型由各个入口自己判断后决定加不加：
 *   - 规则抽取、纯本地计算、不请求模型的操作不要加；
 *   - 「配置了模型才请求」的入口，用 attachAiChip 按当前配置自动判断：
 *     现在不会真的发请求，就不显示标识。
 * 样式见 modules.css 的 .ai-chip / .ai-chip-row。 */

import { api } from './api.js';
import { on } from './state.js';

export const AI_CHIP_TEXT = '会调用模型';

const SVG_NS = 'http://www.w3.org/2000/svg';
const ROW_CLASS = 'ai-chip-row';
const CONFIG_TTL_MS = 10000;

/** 返回一个小标签元素。note 是悬停说明；不传时用通用说明。 */
export function aiChip(note = '') {
  const chip = document.createElement('span');
  chip.className = 'ai-chip';
  chip.title = note || '这个操作会向已配置的模型服务发送内容，可能产生费用';

  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', '#i-spark');
  svg.appendChild(use);

  chip.appendChild(svg);
  chip.appendChild(document.createTextNode(AI_CHIP_TEXT));
  return chip;
}

/**
 * 按模型配置判断这个入口现在会不会真的请求模型（与后端的判断保持一致：
 * 「已配置」= 填了端点，本地模型服务可以不填密钥）。
 * mode='any'    ：配置了模型就请求（整理指令、编译预演走 provider.run，两种协议都发请求）。
 * mode='openai' ：还要求 openai 协议（对话、问答、收件箱建议、AI 建视图走 provider.chat；
 *                 http 协议下后端直接退回规则 / 检索结果或报错，不请求模型）。
 */
export function willCallModel(config, mode = 'any') {
  if (!config || !config.configured) return false;
  return mode === 'openai' ? String(config.protocol || 'openai') === 'openai' : true;
}

let cached = null;    // { config, at }：短时缓存，避免输入时每个字符都重新读取配置
let inflight = null;

/** 读取模型配置（GET /api/agent/provider-config）。读取失败按「不会请求模型」处理。 */
function modelConfig() {
  if (cached && Date.now() - cached.at < CONFIG_TTL_MS) return Promise.resolve(cached.config);
  if (!inflight) {
    inflight = api.get('/api/agent/provider-config')
      .then((cfg) => {
        const config = cfg && typeof cfg === 'object' ? cfg : null;
        cached = { config, at: Date.now() };
        return config;
      })
      .catch(() => null)
      .finally(() => { inflight = null; });
  }
  return inflight;
}

const entries = new Map();     // 入口元素 → 选项
const mounted = new WeakMap(); // 入口元素 → 当前挂着的标识

/** place='row'：入口在纵向排布的表单里，把标识和入口包进同一行；其余情况紧贴在入口前面。 */
function place(target, chip, placeMode) {
  if (placeMode !== 'row') {
    target.before(chip);
    return;
  }
  let row = target.parentElement;
  if (!row || !row.classList.contains(ROW_CLASS)) {
    row = document.createElement('span');
    row.className = ROW_CLASS;
    target.before(row);
    row.appendChild(target);
  }
  row.prepend(chip);
}

function unplace(target, chip, placeMode) {
  chip.remove();
  if (placeMode !== 'row') return;
  const row = target.parentElement;
  if (row && row.classList.contains(ROW_CLASS)) {
    row.before(target);
    row.remove();
  }
}

async function evaluate() {
  const config = await modelConfig();
  for (const [target, options] of Array.from(entries)) {
    if (!target.isConnected) continue;   // 入口已被重绘掉：下面的循环统一清理
    const active = (typeof options.when !== 'function' || options.when())
      && willCallModel(config, options.mode);
    const chip = mounted.get(target);
    if (!active) {
      if (chip) unplace(target, chip, options.place);
      mounted.delete(target);
      continue;
    }
    if (chip && chip.isConnected) continue;
    const next = aiChip(options.note);
    if (target.id) next.dataset.aiFor = target.id;
    place(target, next, options.place);
    mounted.set(target, next);
  }
  for (const target of Array.from(entries.keys())) {
    if (!target.isConnected) entries.delete(target);
  }
}

/**
 * 给一个入口元素（按钮或输入框）加「会调用模型」标识，放到它的前面。
 *   mode  'any' | 'openai'，见 willCallModel
 *   when  额外条件：返回 false 表示这个入口当前不会请求模型（例如还没填指令）
 *   place 'row' 表示与入口同行（纵向表单里的按钮）
 *   note  悬停说明
 * 元素必须已经在页面里。模型配置保存后会自动重新判断（监听 provider-changed）。
 */
export function attachAiChip(target, { mode = 'any', when = null, place: placeMode = 'before', note = '' } = {}) {
  if (!target) return;
  entries.set(target, { mode, when, place: placeMode, note });
  evaluate().catch(() => { /* 读取失败时保持现状 */ });
}

/** 入口的附加条件变化后（用户填了 / 清空了指令）调用，重新判断所有标识。 */
export function syncAiChips() {
  evaluate().catch(() => { /* 同上 */ });
}

on('provider-changed', () => {
  cached = null;
  evaluate().catch(() => { /* 同上 */ });
});
