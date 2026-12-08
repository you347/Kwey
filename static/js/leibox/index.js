/* LeiBox 组件统一入口（Kwey 侧适配层）。
 *
 * 组件源码在 tools/leibox/src/<slug>/（含原始署名与许可声明），经 tools/leibox/build.mjs
 * 用 esbuild 打成无依赖 ESM 产物 static/js/leibox/<slug>.js（提交进仓库，运行时零构建）。
 *
 * 约定：
 * - 任何挂载都必须容忍失败：bundle 缺失 / WebGL 不可用 / 目标节点不存在时返回 null，
 *   调用方不得依赖组件必然存在（调用处必须保留原有 DOM 语义与可访问性）。
 * - 组件只做「视觉增强」，不接管业务逻辑；所有回调由调用方提供。
 * - 卸载时必须调用返回对象的 destroy()（若存在），避免离屏动画与 WebGL 上下文泄漏。
 */

const LOADERS = {
  'ai-generating': () => import('./ai-generating.js'),
  'pixel-toggle': () => import('./pixel-toggle.js'),
  'tactile-push-button': () => import('./tactile-push-button.js'),
  'thinking-orbs': () => import('./thinking-orbs.js'),
  'liquid-metal': () => import('./liquid-metal.js'),
};

export const LEIBOX_KINDS = Object.keys(LOADERS);

/**
 * 挂载一个 LeiBox 组件。
 * @param {keyof typeof LOADERS} kind 组件标识
 * @param {HTMLElement|null} target 挂载目标（组件会接管其内容）
 * @param {object} [options] 组件原生参数
 * @returns {Promise<{destroy?: Function, update?: Function}|null>} 失败返回 null
 */
export async function mountLeibox(kind, target, options = {}) {
  const load = LOADERS[kind];
  if (!load || !target) return null;
  try {
    const mod = await load();
    const mount = mod.mount || mod.default;
    if (typeof mount !== 'function') return null;
    return mount(target, options) || null;
  } catch (err) {
    console.warn(`[leibox] ${kind} 挂载失败，已降级为原生样式`, err);
    return null;
  }
}

/** AI 等待反馈（点阵加载）：用于 chat / RAG / 整理 / 编译 / 主题生成等异步等待态。 */
export const mountAiGenerating = (target, options) => mountLeibox('ai-generating', target, options);

/** 思考粒子球：用于右侧「助手」面板的长任务思考态。 */
export const mountThinkingOrbs = (target, options) => mountLeibox('thinking-orbs', target, options);

/** 像素日夜开关：主题切换（onCheckedChange 交给宿主）。 */
export const mountPixelToggle = (target, options) => mountLeibox('pixel-toggle', target, options);

/** 立体按压按钮：主 CTA 的按压手感增强（不改变点击语义）。 */
export const mountTactileButton = (target, options) => mountLeibox('tactile-push-button', target, options);

/** 流体金属（WebGL2，不支持时组件自行降级）：品牌字标点缀。 */
export const mountLiquidMetal = (target, options) => mountLeibox('liquid-metal', target, options);

/** 统一销毁：容忍 null 与缺失 destroy。 */
export function destroyLeibox(handle) {
  try {
    if (handle && typeof handle.destroy === 'function') handle.destroy();
  } catch (err) {
    console.warn('[leibox] destroy 失败', err);
  }
}
