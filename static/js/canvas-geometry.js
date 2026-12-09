/* Canvas 的坐标 / 缩放 / 框选纯几何（Phase 3 从 canvas.js 抽出）。
 *
 * 全部函数只依赖入参，不读写 dom / cv 等模块状态；canvas.js 负责把结果
 * 应用到视图状态。抽离后 fitView / zoomAtCenter / screenToWorld 只剩编排。
 */

export function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

export function round1(value) {
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(n * 10) / 10 : 0;
}

export function escapeHtml(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

export function escapeAttr(text) {
  return escapeHtml(text);
}

/** 节点包围盒；空数组返回单位盒，避免除零。 */
export function computeNodeBounds(nodes) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x);
    minY = Math.min(minY, node.y);
    maxX = Math.max(maxX, node.x + node.width);
    maxY = Math.max(maxY, node.y + node.height);
  }
  const w = Math.max(1, maxX - minX);
  const h = Math.max(1, maxY - minY);
  return { minX, minY, maxX, maxY, w, h };
}

/** 适应视图：按包围盒与内边距算缩放与平移；空画布回到默认位置。 */
export function computeFit(nodes, vw, vh, minScale, maxScale) {
  if (!nodes || !nodes.length) return { scale: 1, tx: 40, ty: 40 };
  const box = computeNodeBounds(nodes);
  const pad = 60;
  const scale = clamp(
    Math.min((vw - pad * 2) / box.w, (vh - pad * 2) / box.h, 1.25),
    minScale, maxScale,
  );
  return {
    scale,
    tx: (vw - box.w * scale) / 2 - box.minX * scale,
    ty: (vh - box.h * scale) / 2 - box.minY * scale,
  };
}

/** 以给定视口锚点缩放；缩放未变化返回 null（调用方无需重绘）。 */
export function zoomTransform(scale, tx, ty, factor, mx, my, minScale, maxScale) {
  const next = clamp(scale * factor, minScale, maxScale);
  if (next === scale) return null;
  const k = next / scale;
  return { scale: next, tx: mx - (mx - tx) * k, ty: my - (my - ty) * k };
}

export function screenToWorldPoint(clientX, clientY, rectLeft, rectTop, tx, ty, scale) {
  return {
    x: (clientX - rectLeft - tx) / scale,
    y: (clientY - rectTop - ty) / scale,
  };
}

/** 框选：两个轴对齐矩形是否相交（边界相接不算）。 */
export function rectsIntersect(a, b) {
  return a.x < b.x + b.w && a.x + a.w > b.x
    && a.y < b.y + b.h && a.y + a.h > b.y;
}
