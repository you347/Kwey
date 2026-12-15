/* 图谱力导向布局的纯计算（Phase 3 从 graph.js 抽出）。
 * 不触碰 DOM / 模块状态；调用方传入节点与连线数组，结果写回节点对象。
 */

const BASE_R = 16;
const FOCUS_R = 22;
const SMALL_REPULSION = 4200;
const LARGE_REPULSION = 2600;

export function pseudoRandom(seed) {
  const v = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return v - Math.floor(v);
}

export function clamp(v, lo, hi) {
  if (lo > hi) return (lo + hi) / 2;
  return Math.max(lo, Math.min(hi, v));
}

export function simulate(list, links, cx, cy, W, H) {
  const STEPS = 180;
  const padding = Math.max(28, Math.min(W, H) * 0.08);
  const N = list.length;

  for (let step = 0; step < STEPS; step++) {
    // ① 节点间斥力（O(n²)，节点 ≤300 时可接受）
    for (let i = 0; i < N; i++) {
      const a = list[i];
      for (let j = i + 1; j < N; j++) {
        const b = list[j];
        let dx = a.x - b.x;
        let dy = a.y - b.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 0.01) {
          // 完全重合时用确定性微扰拆开，避免除零
          dx = pseudoRandom(i * 7 + j) - 0.5;
          dy = pseudoRandom(i + j * 13) - 0.5;
          d2 = dx * dx + dy * dy + 0.01;
        }
        const d = Math.sqrt(d2);
        const f = (SMALL_REPULSION * a.charge * b.charge) / d2;
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }
    }
    relaxOnce(list, links, cx, cy, false);
    for (const node of list) {
      node.x = clamp(node.x + node.vx, padding + node.r, W - padding - node.r);
      node.y = clamp(node.y + node.vy, padding + node.r, H - padding - node.r);
    }
  }
}

/**
 * 大图力导向：Barnes-Hut 四叉树近似斥力，复杂度 O(n log n)，不夹取视口坐标，
 * 布局按真实包围盒展开（由 viewBox 适配），避免旧版把 600 节点压成一团。
 */
export function simulateLarge(list, links, cx, cy) {
  const STEPS = 220;
  const THETA = 0.9;

  for (let step = 0; step < STEPS; step++) {
    const root = buildQuadTree(list);
    for (const node of list) applyRepulsion(root, node, THETA, LARGE_REPULSION);
    relaxOnce(list, links, cx, cy, true);

    // 大图不夹取，让布局按真实包围盒展开，再由 viewBox 适配视图
    for (const node of list) {
      node.x += node.vx;
      node.y += node.vy;
    }
  }
}

/** 弹簧 + 向心力 + 阻尼限速；位置积分由调用方决定（小图夹取、大图自由）。 */
export function relaxOnce(list, links, cx, cy, large) {
  const SPRING_LEN = large ? 88 : 112;
  const SPRING_K = large ? 0.04 : 0.03;
  const CENTER_K = large ? 0.02 : 0.012;
  const DAMPING = 0.82;
  const MAX_SPEED = 14;

  // ② 有边节点间的弹簧引力
  for (const link of links) {
    const dx = link.b.x - link.a.x;
    const dy = link.b.y - link.a.y;
    const d = Math.sqrt(dx * dx + dy * dy) || 0.001;
    const f = (d - SPRING_LEN) * SPRING_K;
    const fx = (dx / d) * f;
    const fy = (dy / d) * f;
    link.a.vx += fx; link.a.vy += fy;
    link.b.vx -= fx; link.b.vy -= fy;
  }
  // ③ 向中心的弱向心力；小图的孤立节点减弱向心，让它们留在外围
  for (const node of list) {
    const k = node.isOrphan ? CENTER_K * (large ? 1 : 0.35) : CENTER_K;
    node.vx += (cx - node.x) * k;
    node.vy += (cy - node.y) * k;
  }
  // ④ 速度衰减 + 限速
  for (const node of list) {
    node.vx *= DAMPING;
    node.vy *= DAMPING;
    const speed = Math.sqrt(node.vx * node.vx + node.vy * node.vy);
    if (speed > MAX_SPEED) {
      node.vx = (node.vx / speed) * MAX_SPEED;
      node.vy = (node.vy / speed) * MAX_SPEED;
    }
  }
}

/* ------------------------------------------------------------------ 四叉树 */

export function createCell(x, y, size) {
  return {
    x, y, size,
    mass: 0,
    charge: 0,
    cx: 0,
    cy: 0,
    body: null,
    bucket: null,
    nw: null, ne: null, sw: null, se: null,
  };
}

export function buildQuadTree(list) {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of list) {
    if (node.x < minX) minX = node.x;
    if (node.x > maxX) maxX = node.x;
    if (node.y < minY) minY = node.y;
    if (node.y > maxY) maxY = node.y;
  }
  if (!Number.isFinite(minX)) return createCell(0, 0, 1);
  const pad = 1;
  const size = Math.max(maxX - minX, maxY - minY, 1) + pad * 2;
  const root = createCell(minX - pad, minY - pad, size);
  for (const node of list) insertBody(root, node);
  return root;
}

export function insertBody(cell, body) {
  const mass = cell.mass + 1;
  cell.cx = (cell.cx * cell.mass + body.x) / mass;
  cell.cy = (cell.cy * cell.mass + body.y) / mass;
  cell.mass = mass;
  cell.charge += body.charge;

  if (cell.bucket) {
    cell.bucket.push(body);
    return;
  }
  if (!cell.mass || cell.mass === 1) {
    cell.body = body;
    return;
  }
  if (!cell.nw) {
    const old = cell.body;
    cell.body = null;
    // 极端退化（大量节点完全重合）时停止细分，退化为小桶逐个计算
    if (cell.size < 0.05) {
      cell.bucket = [old, body];
      return;
    }
    subdivide(cell);
    if (old) insertIntoChild(cell, old);
  }
  insertIntoChild(cell, body);
}

export function subdivide(cell) {
  const h = cell.size / 2;
  cell.nw = createCell(cell.x, cell.y, h);
  cell.ne = createCell(cell.x + h, cell.y, h);
  cell.sw = createCell(cell.x, cell.y + h, h);
  cell.se = createCell(cell.x + h, cell.y + h, h);
}

export function insertIntoChild(cell, body) {
  const half = cell.size / 2;
  const east = body.x >= cell.x + half;
  const south = body.y >= cell.y + half;
  const child = south ? (east ? cell.se : cell.sw) : (east ? cell.ne : cell.nw);
  insertBody(child, body);
}

export function applyRepulsion(cell, node, theta, repulsion) {
  if (!cell || !cell.mass) return;
  if (cell.bucket) {
    for (const other of cell.bucket) {
      if (other === node) continue;
      pushRepulsion(node, node.x - other.x, node.y - other.y, other.charge, repulsion);
    }
    return;
  }
  if (!cell.nw) {
    if (!cell.body || cell.body === node) return;
    pushRepulsion(node, node.x - cell.cx, node.y - cell.cy, cell.charge, repulsion);
    return;
  }
  const dx = node.x - cell.cx;
  const dy = node.y - cell.cy;
  const d2 = dx * dx + dy * dy;
  if (cell.size * cell.size < theta * theta * d2) {
    pushRepulsion(node, dx, dy, cell.charge, repulsion);
    return;
  }
  applyRepulsion(cell.nw, node, theta, repulsion);
  applyRepulsion(cell.ne, node, theta, repulsion);
  applyRepulsion(cell.sw, node, theta, repulsion);
  applyRepulsion(cell.se, node, theta, repulsion);
}

export function pushRepulsion(node, dx, dy, otherCharge, repulsion) {
  let d2 = dx * dx + dy * dy;
  let ux = dx;
  let uy = dy;
  if (d2 < 1) {
    ux = pseudoRandom(node.x * 13.7 + node.y) - 0.5;
    uy = pseudoRandom(node.y * 7.3 - node.x) - 0.5;
    d2 = ux * ux + uy * uy + 0.5;
    if (d2 < 0.01) { ux = 1; uy = 0; d2 = 1; }
  }
  const d = Math.sqrt(d2);
  const f = (repulsion * node.charge * otherCharge) / d2;
  node.vx += (ux / d) * f;
  node.vy += (uy / d) * f;
}

/* ------------------------------------------------------------------ 工具 */

export function setLine(line, link) {
  line.setAttribute('x1', link.a.x);
  line.setAttribute('y1', link.a.y);
  line.setAttribute('x2', link.b.x);
  line.setAttribute('y2', link.b.y);
}

export function isLinkFocus(a, b, focusPath) {
  if (!focusPath) return false;
  return a.path === focusPath || b.path === focusPath;
}

export function computeBounds(list, pad) {
  if (!list.length) return { x0: 0, y0: 0, x1: 1, y1: 1 };
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const node of list) {
    const left = node.x - node.r;
    const right = node.x + node.r;
    const top = node.y - node.r;
    const bottom = node.y + node.r;
    if (left < x0) x0 = left;
    if (right > x1) x1 = right;
    if (top < y0) y0 = top;
    if (bottom > y1) y1 = bottom;
  }
  return { x0: x0 - pad, y0: y0 - pad, x1: x1 + pad, y1: y1 + pad };
}

/** 布局体检：最小圆心距、最小边缘间隙（负数即重叠）、重叠对数、平均最近邻距离。 */

/** 顶层目录名；无目录分隔符时落到根目录标记。 */
export function graphTopFolder(path, rootFolder = '__root__') {
  const p = String(path || '').replace(/\\/g, '/');
  const idx = p.indexOf('/');
  return idx === -1 ? rootFolder : p.slice(0, idx);
}

/** 截断过长文本并加省略号。 */
export function truncate(text, max) {
  const s = String(text == null ? '' : text);
  return s.length > max ? `${s.slice(0, max)}…` : s;
}
