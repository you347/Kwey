/* 图谱：自研力导向布局（全局浮层 + 右栏本地图谱），无第三方依赖。
 *
 * 渲染分两档：
 *   - ≤300 节点：SVG + 精确 O(n²) 斥力，保持旧版观感与 DOM 悬停行为；
 *   - >300 节点：Canvas 2D + Barnes-Hut O(n log n) 斥力，不夹取坐标，按包围盒适配视图。
 * 两档共用同一套视角：滚轮缩放（0.2×–4×）、拖背景平移、双击复位。
 */

import { api, reportError } from './api.js';
import { state, on, emit } from './state.js';
import { $, escapeHtml, toast } from './utils.js';
import * as shell from './shell.js';

const SVG_NS = 'http://www.w3.org/2000/svg';
const DEPTH_KEY = 'kwey-graph-depth';
const CANVAS_THRESHOLD = 300;   // 超过该节点数切换 Canvas + Barnes-Hut
const ROOT_FOLDER = '__root__';
const ZOOM_MIN = 0.2;
const ZOOM_MAX = 4;

let initialized = false;
let overlayEl = null;
let globalEl = null;
let localEl = null;
let statsEl = null;
let currentPath = null;  // tab-activated 记录的当前笔记
let localDepth = clampDepth(Number(localStorage.getItem(DEPTH_KEY)) || 1);
let globalView = null;
let localView = null;

function clampDepth(d) {
  return Math.min(3, Math.max(1, Number.isFinite(d) ? d : 1));
}

/** 右栏「图谱」面板是否激活（供 tab / WS 联动判断）。 */
function isLocalActive() {
  return shell.currentPanel('right') === 'graph';
}

/** 全局图谱浮层是否可见。 */
function isGlobalVisible() {
  return !!overlayEl && !overlayEl.classList.contains('hidden');
}

/** 初始化一次：按钮、浮层关闭、事件订阅。 */
export function initGraph() {
  if (initialized) return;
  initialized = true;

  overlayEl = $('#overlay-graph');
  globalEl = $('#graph-global');
  localEl = $('#local-graph');
  statsEl = $('#graph-stats');

  const closeBtn = $('#btn-graph-close');
  if (closeBtn) closeBtn.addEventListener('click', closeGlobalGraph);
  const refreshBtn = $('#btn-graph-refresh');
  if (refreshBtn) refreshBtn.addEventListener('click', () => refreshLocalGraph());

  const depthBtns = Array.from(document.querySelectorAll('#panel-graph .graph-depth__btn'));
  const syncDepthUI = () => {
    for (const btn of depthBtns) {
      btn.classList.toggle('is-active', Number(btn.dataset.depth) === localDepth);
    }
  };
  for (const btn of depthBtns) {
    btn.addEventListener('click', () => {
      const d = clampDepth(Number(btn.dataset.depth));
      if (d === localDepth) return;
      localDepth = d;
      localStorage.setItem(DEPTH_KEY, String(d));
      syncDepthUI();
      refreshLocalGraph();
    });
  }
  syncDepthUI();

  if (overlayEl) {
    overlayEl.addEventListener('mousedown', (e) => {
      if (e.target === overlayEl) closeGlobalGraph();
    });
  }
  // Escape 仅在全局浮层可见时关闭，避免与其它浮层冲突
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && isGlobalVisible()) closeGlobalGraph();
  });

  on('tab-activated', (path) => {
    currentPath = path || null;
    if (isLocalActive()) refreshLocalGraph(path);
  });

  on('panel-activated', ({ side, name } = {}) => {
    if (side === 'right' && name === 'graph') refreshLocalGraph();
  });

  const onWs = () => {
    if (isGlobalVisible()) openGlobalGraph();
    if (isLocalActive()) refreshLocalGraph();
  };
  on('ws:links_changed', onWs);
  on('ws:created', onWs);
  on('ws:deleted', onWs);
  on('ws:moved', onWs);

  // 若图谱面板在初始化时已激活（例如从 settings 恢复），先渲染一次
  if (isLocalActive()) refreshLocalGraph();
}

/** 打开全库图谱浮层。 */
export async function openGlobalGraph() {
  if (!initialized) initGraph();
  if (!overlayEl || !globalEl) return;
  overlayEl.classList.remove('hidden');  // 先显示，才能读到容器真实尺寸
  if (!globalView) globalView = new GraphView(globalEl, { kind: 'global', statsEl });
  try {
    const data = await api.get('/api/graph/full');
    await globalView.setData(data, { focusPath: null });
  } catch (err) {
    reportError(err);
  }
}

/** 关闭全库图谱浮层。 */
export function closeGlobalGraph() {
  if (overlayEl) overlayEl.classList.add('hidden');
}

/** 刷新右栏本地图谱；无笔记时清空并显示提示。 */
export async function refreshLocalGraph(path) {
  if (!initialized) initGraph();
  if (!localEl) return;
  const target = path === undefined ? (state.activePath || currentPath) : path;
  if (!target) {
    localEl.innerHTML = '<div class="graph-empty">打开一篇笔记查看本地图谱</div>';
    return;
  }
  if (!localView) localView = new GraphView(localEl, { kind: 'local', statsEl: null });
  try {
    const data = await api.get('/api/graph/local', { path: target, depth: localDepth });
    await localView.setData(data, { focusPath: target });
  } catch (err) {
    localEl.innerHTML = `<div class="graph-empty">${escapeHtml(err.message)}</div>`;
  }
}

/* ------------------------------------------------------------------ 视图 */

/**
 * 一个容器一个 GraphView：持有原始数据、筛选条件、布局结果、视角与渲染器。
 * 重建（筛选/WS 刷新）会重新测量容器并重跑布局；小图沿用旧算法保证观感不变。
 */
class GraphView {
  constructor(container, { kind = 'global', statsEl: stats = null } = {}) {
    this.container = container;
    this.kind = kind;
    this.statsEl = stats;

    this.raw = { nodes: [], edges: [], unresolved: [] };
    this.focusPath = null;
    this.filters = { folder: '', tag: '', orphans: false };
    this.tagSet = null;
    this.tagTree = new Map();
    this.tagList = [];
    this.tagCache = new Map();
    this.tagsLoaded = false;

    this.nodes = [];
    this.links = [];
    this.W = 240;
    this.H = 240;
    this.base = { x: 0, y: 0, w: 240, h: 240 };
    this.view = { x: 0, y: 0, w: 240, h: 240 };
    this.zoom = 1;
    this.bounds = { x0: 0, y0: 0, x1: 240, y1: 240 };
    this.renderer = 'svg';
    this.svg = null;
    this.canvas = null;
    this.ctx = null;
    this.tip = null;
    this.hint = null;
    this.palette = null;
    this.dpr = 1;

    this.hovered = null;
    this.selectedPath = null;
    this.drag = null;
    this.pan = null;
    this.raf = 0;
    this.seq = 0;

    this.pins = new Map();       // path → 被 Shift 钉住的位置
    this.linkAdj = new Map();    // node → [{ node, link }]
    this.collisionCell = 40;
    this.metrics = null;
    this.elastic = null;         // 拖拽弹性状态

    this.toolbar = null;
    this.folderSelect = null;
    this.tagSelect = null;
    this.countEl = null;

    this._bindEvents();
    this._watchTheme();
    this._watchResize();

    // 只读快照：供自动化验收读取节点坐标/间距指标，不参与渲染逻辑
    this.container.graphSnapshot = () => this.snapshot();
    this.container.title = '拖拽节点松手回弹；按住 Shift 拖拽可钉住；滚轮缩放，拖空白平移，双击复位';
  }

  snapshot() {
    return {
      view: { ...this.view },
      zoom: this.zoom,
      renderer: this.renderer,
      metrics: this.metrics || null,
      dragging: this.drag ? { path: this.drag.node.path, x: this.drag.node.x, y: this.drag.node.y } : null,
      elastic: this.elastic ? { dragging: this.elastic.dragging, frames: this.elastic.frames, active: this.elastic.active.size } : null,
      links: this.links.map((l) => ({ a: l.a.path, b: l.b.path, broken: !!l.broken })),
      nodes: this.nodes.map((n) => ({
        path: n.path,
        title: n.title,
        x: round(n.x),
        y: round(n.y),
        r: n.r,
        collideR: n.collideR,
        broken: !!n.broken,
        orphan: !!n.isOrphan,
        pinned: !!n.pinned,
      })),
    };
  }

  /* ---------------- 数据 & 筛选 ---------------- */

  async setData(data, { focusPath = null } = {}) {
    this.seq += 1;
    const seq = this.seq;
    this.raw = {
      nodes: Array.isArray(data && data.nodes) ? data.nodes : [],
      edges: Array.isArray(data && data.edges) ? data.edges : [],
      unresolved: Array.isArray(data && data.unresolved) ? data.unresolved : [],
    };
    this.focusPath = focusPath;

    this.ensureToolbar();
    this.refreshFolderOptions();
    await this.loadTagsOnce();
    if (seq !== this.seq) return;
    this.refreshTagOptions();
    await this.syncTagSet();
    if (seq !== this.seq) return;
    this.build();
  }

  ensureToolbar() {
    if (this.toolbar) return;
    const parent = this.container.parentNode;
    if (!parent) return;

    const bar = document.createElement('div');
    bar.className = 'graph-toolbar';

    const folderField = document.createElement('label');
    folderField.className = 'graph-toolbar__field';
    folderField.appendChild(span('文件夹'));
    this.folderSelect = document.createElement('select');
    this.folderSelect.className = 'graph-toolbar__select';
    this.folderSelect.setAttribute('aria-label', '按文件夹筛选');
    folderField.appendChild(this.folderSelect);
    bar.appendChild(folderField);

    const tagField = document.createElement('label');
    tagField.className = 'graph-toolbar__field';
    tagField.appendChild(span('标签'));
    this.tagSelect = document.createElement('select');
    this.tagSelect.className = 'graph-toolbar__select';
    this.tagSelect.setAttribute('aria-label', '按标签筛选');
    tagField.appendChild(this.tagSelect);
    bar.appendChild(tagField);

    const orphanField = document.createElement('label');
    orphanField.className = 'graph-toolbar__check';
    this.orphanInput = document.createElement('input');
    this.orphanInput.type = 'checkbox';
    this.orphanInput.setAttribute('aria-label', '只看孤立节点');
    orphanField.appendChild(this.orphanInput);
    orphanField.appendChild(span('仅孤立'));
    bar.appendChild(orphanField);

    this.countEl = document.createElement('span');
    this.countEl.className = 'graph-toolbar__count';
    bar.appendChild(this.countEl);

    const resetBtn = document.createElement('button');
    resetBtn.type = 'button';
    resetBtn.className = 'btn btn--mini';
    resetBtn.textContent = '重置视图';
    resetBtn.title = '双击空白处也可复位';
    resetBtn.addEventListener('click', () => this.resetView());
    bar.appendChild(resetBtn);

    parent.insertBefore(bar, this.container);
    this.toolbar = bar;

    this.folderSelect.addEventListener('change', () => {
      this.filters.folder = this.folderSelect.value;
      this.build();
    });
    this.tagSelect.addEventListener('change', () => {
      this.onTagChange(this.tagSelect.value).catch(reportError);
    });
    this.orphanInput.addEventListener('change', () => {
      this.filters.orphans = this.orphanInput.checked;
      this.build();
    });
  }

  refreshFolderOptions() {
    if (!this.folderSelect) return;
    const counts = new Map();
    for (const node of this.raw.nodes) {
      const f = topFolder(node.path);
      counts.set(f, (counts.get(f) || 0) + 1);
    }
    const folders = Array.from(counts.keys()).sort((a, b) => {
      if (a === ROOT_FOLDER) return -1;
      if (b === ROOT_FOLDER) return 1;
      return a.localeCompare(b);
    });
    if (this.filters.folder && !counts.has(this.filters.folder)) this.filters.folder = '';

    const frag = document.createDocumentFragment();
    frag.appendChild(option('', `全部文件夹（${this.raw.nodes.length}）`));
    for (const f of folders) {
      const label = f === ROOT_FOLDER ? '根目录' : f;
      frag.appendChild(option(f, `${label}（${counts.get(f)}）`));
    }
    this.folderSelect.replaceChildren(frag);
    this.folderSelect.value = this.filters.folder;
  }

  async loadTagsOnce() {
    if (this.tagsLoaded) return;
    this.tagsLoaded = true;
    try {
      const tree = await api.get('/api/graph/tags');
      const flat = [];
      const walk = (list) => {
        for (const t of list || []) {
          const children = Array.isArray(t.children) ? t.children : [];
          flat.push({ name: t.name, count: t.count || 0, children: children.map((c) => c.name) });
          walk(children);
        }
      };
      walk(tree);
      flat.sort((a, b) => (b.count - a.count) || a.name.localeCompare(b.name));
      this.tagList = flat;
      this.tagTree = new Map(flat.map((t) => [t.name, t]));
    } catch {
      this.tagList = [];
      this.tagTree = new Map();
    }
  }

  refreshTagOptions() {
    if (!this.tagSelect) return;
    const frag = document.createDocumentFragment();
    frag.appendChild(option('', this.tagList.length ? '全部标签' : '全部标签（无）'));
    const seen = new Set();
    for (const t of this.tagList) {
      if (seen.has(t.name)) continue;
      seen.add(t.name);
      frag.appendChild(option(t.name, `${t.name}（${t.count}）`));
    }
    if (this.filters.tag && !seen.has(this.filters.tag)) {
      frag.appendChild(option(this.filters.tag, this.filters.tag));
    }
    this.tagSelect.replaceChildren(frag);
    this.tagSelect.value = this.filters.tag;
    this.tagSelect.disabled = !this.tagList.length;
  }

  async onTagChange(value) {
    this.filters.tag = value;
    await this.syncTagSet();
    this.build();
  }

  /** 标签 → 笔记集合；父标签会向下合并子标签（与标签树计数口径一致）。 */
  async syncTagSet() {
    const tag = this.filters.tag;
    if (!tag) {
      this.tagSet = null;
      return;
    }
    if (this.tagCache.has(tag)) {
      this.tagSet = this.tagCache.get(tag);
      return;
    }
    if (this.tagSelect) this.tagSelect.disabled = true;
    try {
      const names = [];
      const collect = (name) => {
        if (names.length >= 60) return;
        names.push(name);
        const node = this.tagTree.get(name);
        if (node) for (const child of node.children) collect(child);
      };
      collect(tag);
      const results = await Promise.all(names.map((name) => (
        api.get('/api/graph/tag-notes', { tag: name }).catch(() => [])
      )));
      const paths = new Set();
      for (const rows of results) {
        for (const row of rows || []) {
          if (row && row.path) paths.add(row.path);
        }
      }
      this.tagCache.set(tag, paths);
      this.tagSet = paths;
    } catch (err) {
      this.filters.tag = '';
      this.tagSet = null;
      if (this.tagSelect) this.tagSelect.value = '';
      toast(`标签筛选失败：${err.message}`, 'error');
    } finally {
      if (this.tagSelect) this.tagSelect.disabled = !this.tagList.length;
    }
  }

  /* ---------------- 布局 ---------------- */

  build() {
    const raw = this.raw;
    const allNodes = raw.nodes;
    const allEdges = raw.edges;
    const allUnresolved = raw.unresolved;
    const W = Math.max(240, this.container.clientWidth || 240);
    const H = Math.max(240, this.container.clientHeight || 240);
    this.W = W;
    this.H = H;
    this.hovered = null;
    this.drag = null;
    this.pan = null;
    this.cancelElastic();

    // 孤立判定与文件夹归属都基于未筛选的全量数据，筛选之间互不影响。
    const degree = new Map();
    const bump = (p) => { if (p) degree.set(p, (degree.get(p) || 0) + 1); };
    for (const e of allEdges) { bump(e.source); bump(e.target); }
    for (const u of allUnresolved) bump(u.source);

    const folderFilter = this.filters.folder;
    const tagSet = this.tagSet;
    const orphansOnly = this.filters.orphans;
    const keep = (p) => {
      if (folderFilter && topFolder(p) !== folderFilter) return false;
      if (tagSet && !tagSet.has(p)) return false;
      if (orphansOnly && (degree.get(p) || 0) > 0) return false;
      return true;
    };

    const visibleNodes = allNodes.filter((n) => keep(n.path));
    const visibleSet = new Set(visibleNodes.map((n) => n.path));
    const totalLinks = allEdges.length;

    const n = visibleNodes.length;
    const large = n > CANVAS_THRESHOLD;
    const cx = W / 2;
    const cy = H / 2;
    const spread = large
      ? Math.min(W, H) * 0.36 * Math.sqrt(Math.max(1, n / 80))
      : Math.min(W, H) * 0.36;
    const focusPath = (this.focusPath && visibleSet.has(this.focusPath)) ? this.focusPath : null;
    this.effectiveFocus = focusPath;

    const GOLDEN = Math.PI * (3 - Math.sqrt(5));
    // 大图用 10px 圆点 + 更松的力；小图保持 16px 半径的视觉气质
    const nodeR = large ? 10 : BASE_R;
    const focusR = large ? 15 : FOCUS_R;
    const collideGap = large ? 12 : 16;
    const list = visibleNodes.map((node, i) => {
      const isFocus = !!focusPath && node.path === focusPath;
      const title = node.title == null ? node.path : node.title;
      const deg = degree.get(node.path) || 0;
      const isOrphan = deg === 0;
      // 标签宽度粗估：小图给文字留出额外呼吸位，大图标签只在放大后显示
      const labelPad = large ? 0 : Math.min(10, title.length * 0.4);
      let x;
      let y;
      if (large) {
        // 大图用向日葵盘均匀铺开，避免圆环初始分布让斥力只沿径向爆炸
        const angle = i * GOLDEN;
        const radius = spread * Math.sqrt((i + 0.5) / n);
        x = cx + Math.cos(angle) * radius + (pseudoRandom(i + 97) - 0.5) * 8;
        y = cy + Math.sin(angle) * radius + (pseudoRandom(i + 193) - 0.5) * 8;
      } else {
        // 小图保持旧版的圆周 + 确定性抖动，刷新不乱跳
        const angle = (i / n) * Math.PI * 2;
        const jitter = pseudoRandom(i);
        const radius = spread * (0.72 + jitter * 0.4);
        x = cx + Math.cos(angle) * radius + (pseudoRandom(i + 97) - 0.5) * 20;
        y = cy + Math.sin(angle) * radius + (pseudoRandom(i + 193) - 0.5) * 20;
      }
      return {
        path: node.path,
        title,
        x,
        y,
        vx: 0,
        vy: 0,
        r: isFocus ? focusR : nodeR,
        isFocus,
        isOrphan,
        deg,
        // 度数越高电荷越大 → 与其他高连接度节点互相排斥更强
        charge: isOrphan ? 1.8 : 1 + 0.06 * Math.min(deg, 10),
        collideR: (isFocus ? focusR : nodeR) + collideGap + labelPad,
        homeX: x,
        homeY: y,
        pinned: false,
        dragging: false,
        broken: false,
        el: null,
        circle: null,
        text: null,
      };
    });

    // edges 的端点可能不在 nodes（附件），跳过不存在的端点与自环
    const byPath = new Map(list.map((item) => [item.path, item]));
    const links = [];
    for (const edge of allEdges) {
      if (!visibleSet.has(edge.source) || !visibleSet.has(edge.target)) continue;
      const a = byPath.get(edge.source);
      const b = byPath.get(edge.target);
      if (!a || !b || a === b) continue;
      links.push({ a, b, broken: false, isFocus: isLinkFocus(a, b, focusPath), el: null });
    }

    // 断链幽灵节点只在没有标签/孤立筛选时保留（幽灵本身没有标签与度数）
    if (!tagSet && !orphansOnly) {
      const ghostByTarget = new Map();
      for (const u of allUnresolved) {
        const src = byPath.get(u.source);
        if (!src || !u.target) continue;
        let ghost = ghostByTarget.get(u.target);
        if (!ghost) {
          const gi = list.length;
          ghost = {
            path: null,
            target: u.target,
            title: u.target,
            x: src.x + (pseudoRandom(gi + 311) - 0.5) * 60,
            y: src.y + (pseudoRandom(gi + 419) - 0.5) * 60,
            vx: 0,
            vy: 0,
            r: nodeR,
            isFocus: false,
            isOrphan: false,
            deg: 0,
            charge: 1,
            collideR: nodeR + collideGap,
            homeX: src.x,
            homeY: src.y,
            pinned: false,
            dragging: false,
            broken: true,
            el: null,
            circle: null,
            text: null,
          };
          ghostByTarget.set(u.target, ghost);
          list.push(ghost);
        }
        links.push({ a: src, b: ghost, broken: true, isFocus: false, el: null });
      }
    }

    if (n > CANVAS_THRESHOLD) {
      simulateLarge(list, links, cx, cy);
      // 孤立节点不在中心挤着：等主体收敛后单独放到外环层
      placeOrphansOnRing(list);
      stretchToViewportAspect(list, W, H);
    } else {
      simulate(list, links, cx, cy, W, H);
    }

    this.applyPins(list);
    // 碰撞消解：多轮网格投影，保证静态平衡态不互相压住
    const smallPad = Math.max(28, Math.min(W, H) * 0.08);
    const clampBox = n > CANVAS_THRESHOLD
      ? null
      : { x0: smallPad, y0: smallPad, x1: W - smallPad, y1: H - smallPad };
    resolveCollisions(list, { iterations: large ? 18 : 8, bounds: clampBox });

    for (const node of list) {
      node.homeX = node.x;
      node.homeY = node.y;
    }

    this.nodes = list;
    this.links = links;
    this.linkAdj = buildLinkAdjacency(list, links);
    this.collisionCell = collisionCellSize(list);
    this.bounds = computeBounds(list, 0);
    this.base = this.makeBaseView(large, W, H);
    this.zoom = 1;
    this.view = { ...this.base };
    this.renderer = large ? 'canvas' : 'svg';
    if (this.selectedPath && !visibleSet.has(this.selectedPath)) this.selectedPath = null;

    this.metrics = measureLayout(list);
    this.container.dataset.layoutStats = JSON.stringify(this.metrics);

    this.render();
    this.updateStats(visibleNodes.length, links, totalLinks, allNodes.length);
  }

  applyPins(list) {
    for (const node of list) {
      const pin = node.path ? this.pins.get(node.path) : null;
      if (!pin) continue;
      node.pinned = true;
      node.x = pin.x;
      node.y = pin.y;
      node.vx = 0;
      node.vy = 0;
    }
  }

  makeBaseView(large, W, H) {
    if (!large) return { x: 0, y: 0, w: W, h: H };
    const b = this.bounds;
    let bw = Math.max(b.x1 - b.x0, 1);
    let bh = Math.max(b.y1 - b.y0, 1);
    const aspect = W / Math.max(1, H);
    if (bw / bh < aspect) bw = bh * aspect;
    else bh = bw / aspect;
    // 初始 viewBox 四周各留 8% 呼吸位
    bw *= 1.16;
    bh *= 1.16;
    return {
      x: (b.x0 + b.x1) / 2 - bw / 2,
      y: (b.y0 + b.y1) / 2 - bh / 2,
      w: bw,
      h: bh,
    };
  }

  updateStats(visibleCount, links, totalLinks, totalNodes) {
    const filtered = !!(this.filters.folder || this.filters.tag || this.filters.orphans);
    const text = filtered
      ? `${visibleCount} / ${totalNodes} 个节点 · ${links.filter((l) => !l.broken).length} 条连线`
      : `${totalNodes} 个节点 · ${totalLinks} 条连线`;
    if (this.statsEl) this.statsEl.textContent = text;
    if (this.countEl) {
      this.countEl.textContent = filtered ? `${visibleCount} / ${totalNodes} 个节点` : `${totalNodes} 个节点`;
    }
  }

  /* ---------------- 渲染 ---------------- */

  render() {
    this.container.innerHTML = '';
    this.svg = null;
    this.canvas = null;
    this.ctx = null;

    if (!this.nodes.length) {
      const empty = document.createElement('div');
      empty.className = 'graph-empty';
      empty.textContent = this.raw.nodes.length ? '没有符合筛选条件的节点' : '暂无图谱数据';
      this.container.appendChild(empty);
      return;
    }

    if (this.renderer === 'canvas') this.renderCanvas();
    else this.renderSVG();
    this.ensureTip();
    this.applyView();
  }

  renderSVG() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    this.svg = svg;

    for (const link of this.links) {
      const line = document.createElementNS(SVG_NS, 'line');
      let cls = 'graph-link';
      if (link.broken) cls += ' graph-link--broken';
      if (link.isFocus) cls += ' graph-link--focus';
      line.setAttribute('class', cls);
      setLine(line, link);
      svg.appendChild(line);
      link.el = line;
    }

    for (const node of this.nodes) {
      const g = document.createElementNS(SVG_NS, 'g');
      let cls = 'graph-node';
      if (node.broken) cls += ' graph-node--broken';
      else if (node.isFocus) cls += ' graph-node--focus';
      if (!node.broken && node.pinned) cls += ' graph-node--pinned';
      if (!node.broken && node.path === this.selectedPath) cls += ' graph-node--selected';
      g.setAttribute('class', cls);
      if (node.broken) g.setAttribute('data-target', node.target);
      else g.setAttribute('data-path', node.path);

      const tip = document.createElementNS(SVG_NS, 'title');
      tip.textContent = node.broken ? `断链：${node.target}` : `${node.title}\n${node.path}`;
      g.appendChild(tip);

      const circle = document.createElementNS(SVG_NS, 'circle');
      circle.setAttribute('r', node.r);
      circle.setAttribute('cx', node.x);
      circle.setAttribute('cy', node.y);

      const text = document.createElementNS(SVG_NS, 'text');
      text.setAttribute('x', node.x);
      text.setAttribute('y', node.y + node.r + 13);
      text.textContent = truncate(node.title, 12);

      g.appendChild(circle);
      g.appendChild(text);
      svg.appendChild(g);
      node.el = g;
      node.circle = circle;
      node.text = text;
      this.attachSvgNode(node);
    }

    this.container.appendChild(svg);
  }

  renderCanvas() {
    const canvas = document.createElement('canvas');
    canvas.className = 'graph-canvas__canvas';
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.palette = readPalette(this.container);
    this.container.appendChild(canvas);
    this.syncCanvasSize();
  }

  ensureTip() {
    if (this.tip && this.tip.parentNode === this.container) return;
    this.tip = document.createElement('div');
    this.tip.className = 'graph-tip';
    this.tip.hidden = true;
    this.container.appendChild(this.tip);
    this.ensureHint();
  }

  /** 本地图谱容器底部的操作提示（纯提示，不参与布局与命中）。 */
  ensureHint() {
    if (this.kind !== 'local') return;
    if (this.hint && this.hint.parentNode === this.container) return;
    this.hint = document.createElement('div');
    this.hint.className = 'graph-hint';
    this.hint.textContent = '滚轮缩放 · 拖空白平移 · 双击复位';
    this.container.appendChild(this.hint);
  }

  syncCanvasSize() {
    if (!this.canvas) return;
    const cw = Math.max(1, this.container.clientWidth || 1);
    const ch = Math.max(1, this.container.clientHeight || 1);
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    const pw = Math.round(cw * this.dpr);
    const ph = Math.round(ch * this.dpr);
    if (this.canvas.width !== pw) this.canvas.width = pw;
    if (this.canvas.height !== ph) this.canvas.height = ph;
    this.cssScale = cw / Math.max(1, this.view.w);
  }

  applyView() {
    // 视角同时写到 dataset，Canvas 模式没有 SVG viewBox 时也能被 UI/测试观察
    this.container.dataset.viewBox = `${round(this.view.x)} ${round(this.view.y)} ${round(this.view.w)} ${round(this.view.h)}`;
    if (this.svg) {
      this.svg.setAttribute('viewBox', `${this.view.x} ${this.view.y} ${this.view.w} ${this.view.h}`);
      return;
    }
    if (this.canvas) {
      this.syncCanvasSize();
      this.requestDraw();
    }
  }

  requestDraw() {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      this.draw();
    });
  }

  draw() {
    const ctx = this.ctx;
    const canvas = this.canvas;
    if (!ctx || !canvas) return;
    if (!this.palette) this.palette = readPalette(this.container);
    const p = this.palette;
    const cw = canvas.width;
    const ch = canvas.height;
    if (!cw || !ch) return;

    const view = this.view;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    ctx.fillStyle = p.bg;
    ctx.fillRect(0, 0, cw, ch);

    const sx = cw / Math.max(1, view.w);
    const sy = ch / Math.max(1, view.h);
    ctx.setTransform(sx, 0, 0, sy, -view.x * sx, -view.y * sy);

    const unit = view.w / Math.max(1, this.container.clientWidth);  // 1 CSS px 等于多少图坐标
    const lineW = 1.2 * unit;
    const hovered = this.hovered;
    const selectedPath = this.selectedPath;
    const elastic = this.elastic;
    const dragNode = elastic && elastic.dragging ? elastic.node : null;
    const dragLinks = dragNode
      ? new Set((this.linkAdj.get(dragNode) || []).map((edge) => edge.link))
      : null;

    // ---- 连线：普通 / 高亮 / 断链分三批，减少状态切换 ----
    ctx.lineCap = 'round';
    ctx.setLineDash([]);
    ctx.strokeStyle = p.border;
    ctx.lineWidth = lineW;
    ctx.beginPath();
    for (const link of this.links) {
      if (link.broken || link.isFocus) continue;
      if (dragLinks && dragLinks.has(link)) continue;
      if (hovered && (link.a === hovered || link.b === hovered)) continue;
      ctx.moveTo(link.a.x, link.a.y);
      ctx.lineTo(link.b.x, link.b.y);
    }
    ctx.stroke();

    ctx.strokeStyle = p.accent;
    ctx.lineWidth = 1.6 * unit;
    ctx.beginPath();
    for (const link of this.links) {
      const hot = link.isFocus || (hovered && (link.a === hovered || link.b === hovered));
      if (link.broken || !hot || (dragLinks && dragLinks.has(link))) continue;
      ctx.moveTo(link.a.x, link.a.y);
      ctx.lineTo(link.b.x, link.b.y);
    }
    ctx.stroke();

    ctx.strokeStyle = p.broken;
    ctx.lineWidth = 1.1 * unit;
    ctx.setLineDash([3 * unit, 3 * unit]);
    ctx.beginPath();
    for (const link of this.links) {
      if (!link.broken) continue;
      ctx.moveTo(link.a.x, link.a.y);
      ctx.lineTo(link.b.x, link.b.y);
    }
    ctx.stroke();
    ctx.setLineDash([]);

    // 拖动中：被拖节点与直连邻居之间画流动虚线，表达「弹性牵引」
    if (dragLinks && dragLinks.size) {
      ctx.strokeStyle = p.accent;
      ctx.lineWidth = 2 * unit;
      ctx.setLineDash([5 * unit, 4 * unit]);
      ctx.lineDashOffset = -((performance.now() / 45) % 9) * unit;
      ctx.beginPath();
      for (const link of dragLinks) {
        ctx.moveTo(link.a.x, link.a.y);
        ctx.lineTo(link.b.x, link.b.y);
      }
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.lineDashOffset = 0;
    }

    // ---- 节点 ----
    for (const node of this.nodes) {
      const isHover = node === hovered;
      const isSelected = !node.broken && node.path === selectedPath;
      const isDrag = node === dragNode;
      const isNeighbor = !!(elastic && elastic.neighbors.has(node));
      const rr = isDrag ? node.r * 1.22 : node.r;
      if (isDrag) {
        ctx.shadowColor = p.accent;
        ctx.shadowBlur = 16 * unit;
      }
      if (node.broken) {
        ctx.fillStyle = (isHover || isDrag) ? p.hover : 'transparent';
        ctx.strokeStyle = p.broken;
        ctx.lineWidth = 1.3 * unit;
        ctx.setLineDash([3 * unit, 3 * unit]);
      } else if (isDrag) {
        ctx.fillStyle = p.hover;
        ctx.strokeStyle = p.accent;
        ctx.lineWidth = 2.6 * unit;
      } else if (node.isFocus) {
        ctx.fillStyle = p.accentFaint;
        ctx.strokeStyle = p.accent;
        ctx.lineWidth = 2 * unit;
      } else if (isSelected || isHover) {
        ctx.fillStyle = isHover ? p.hover : p.nodeFill;
        ctx.strokeStyle = p.accent;
        ctx.lineWidth = 1.6 * unit;
      } else {
        ctx.fillStyle = p.nodeFill;
        ctx.strokeStyle = p.nodeStroke;
        ctx.lineWidth = 1.3 * unit;
      }
      ctx.beginPath();
      ctx.arc(node.x, node.y, rr, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.shadowBlur = 0;
      if (node.broken) ctx.setLineDash([]);
      if (isNeighbor && !isDrag) {
        ctx.strokeStyle = p.accent;
        ctx.lineWidth = 1.8 * unit;
        ctx.globalAlpha = 0.85;
        ctx.beginPath();
        ctx.arc(node.x, node.y, rr + 2 * unit, 0, Math.PI * 2);
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
      if (node.pinned) {
        ctx.strokeStyle = p.accent;
        ctx.lineWidth = 1.2 * unit;
        ctx.setLineDash([2 * unit, 2 * unit]);
        ctx.beginPath();
        ctx.arc(node.x, node.y, rr + 4 * unit, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    // ---- 标签：缩放过小时只标注焦点/悬停/选中，避免 600 节点首屏糊成一片 ----
    const showAll = this.cssScale >= 0.7;
    const fontPx = 11 * unit;
    ctx.font = `${fontPx}px ${p.font}`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (const node of this.nodes) {
      const hot = node.isFocus || node === hovered || node === dragNode
        || (elastic && elastic.neighbors.has(node))
        || (!node.broken && node.path === selectedPath);
      if (!showAll && !hot) continue;
      ctx.fillStyle = node.broken ? p.textDim : (hot ? p.textStrong : p.textSecondary);
      ctx.fillText(truncate(node.title, 12), node.x, node.y + node.r + 13 * unit);
    }
  }

  updateNodePosition(node) {
    if (this.renderer === 'canvas') {
      this.requestDraw();
      return;
    }
    if (!node.circle || !node.text) return;
    const rr = node.dragging ? node.r * 1.22 : node.r;
    node.circle.setAttribute('cx', node.x);
    node.circle.setAttribute('cy', node.y);
    node.circle.setAttribute('r', rr);
    node.text.setAttribute('x', node.x);
    node.text.setAttribute('y', node.y + rr + 13);
    for (const link of this.links) {
      if ((link.a === node || link.b === node) && link.el) setLine(link.el, link);
    }
  }

  selectNode(node) {
    this.selectedPath = node && !node.broken ? node.path : null;
    if (this.renderer === 'svg') {
      for (const item of this.nodes) {
        if (!item.el) continue;
        item.el.classList.toggle('graph-node--selected', !item.broken && item.path === this.selectedPath);
      }
    } else {
      this.requestDraw();
    }
  }

  /* ---------------- 视角 ---------------- */

  resetView() {
    this.zoom = 1;
    this.view = { ...this.base };
    this.applyView();
  }

  toGraph(e) {
    const rect = this.container.getBoundingClientRect();
    const w = rect.width || 1;
    const h = rect.height || 1;
    return {
      x: this.view.x + ((e.clientX - rect.left) / w) * this.view.w,
      y: this.view.y + ((e.clientY - rect.top) / h) * this.view.h,
    };
  }

  hitTest(x, y) {
    const unit = this.view.w / Math.max(1, this.container.clientWidth);
    const slack = 6 * unit;
    let best = null;
    let bestD = Infinity;
    for (const node of this.nodes) {
      const dx = x - node.x;
      const dy = y - node.y;
      const d = Math.hypot(dx, dy);
      const limit = Math.max(node.r, slack);
      if (d <= limit && d < bestD) {
        best = node;
        bestD = d;
      }
    }
    return best;
  }

  handleWheel(e) {
    if (!this.nodes.length) return;
    const rect = this.container.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    e.preventDefault();
    const factor = Math.exp(-e.deltaY * 0.0015);
    const zoom = clamp(this.zoom * factor, ZOOM_MIN, ZOOM_MAX);
    if (Math.abs(zoom - this.zoom) < 1e-6) return;
    const px = (e.clientX - rect.left) / rect.width;
    const py = (e.clientY - rect.top) / rect.height;
    const gx = this.view.x + px * this.view.w;
    const gy = this.view.y + py * this.view.h;
    const nw = this.base.w / zoom;
    const nh = this.base.h / zoom;
    this.view = { x: gx - px * nw, y: gy - py * nh, w: nw, h: nh };
    this.zoom = zoom;
    this.applyView();
  }

  /* ---------------- 交互 ---------------- */

  _bindEvents() {
    const el = this.container;
    el.addEventListener('wheel', (e) => this.handleWheel(e), { passive: false });
    el.addEventListener('pointerdown', (e) => this.onPointerDown(e));
    el.addEventListener('pointermove', (e) => this.onPointerMove(e));
    el.addEventListener('pointerup', (e) => this.onPointerUp(e));
    el.addEventListener('pointercancel', (e) => this.onPointerUp(e));
    el.addEventListener('pointerleave', () => {
      if (this.renderer === 'canvas' && this.hovered) {
        this.hovered = null;
        this.requestDraw();
      }
      this.hideTip();
    });
    el.addEventListener('dblclick', (e) => this.onDoubleClick(e));
  }

  _watchTheme() {
    if (typeof MutationObserver === 'undefined') return;
    const obs = new MutationObserver(() => {
      this.palette = readPalette(this.container);
      if (this.canvas) this.requestDraw();
    });
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style', 'data-theme', 'data-skin'] });
  }

  /** Canvas 的位图尺寸不会随 CSS 拉伸，容器尺寸变化后需要按包围盒重新适配。 */
  _watchResize() {
    if (typeof ResizeObserver === 'undefined') return;
    let timer = 0;
    this.resizeObs = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => this.handleResize(), 80);
    });
    this.resizeObs.observe(this.container);
  }

  handleResize() {
    if (this.renderer !== 'canvas' || !this.canvas || !this.nodes.length) return;
    const W = Math.max(240, this.container.clientWidth || 240);
    const H = Math.max(240, this.container.clientHeight || 240);
    if (Math.abs(W - this.W) < 2 && Math.abs(H - this.H) < 2) return;
    this.W = W;
    this.H = H;
    this.base = this.makeBaseView(true, W, H);
    this.zoom = 1;
    this.view = { ...this.base };
    this.applyView();
  }

  onPointerDown(e) {
    if (e.button != null && e.button !== 0) return;
    if (!this.nodes.length) return;
    if (this.renderer === 'svg' && e.target.closest && e.target.closest('.graph-node')) return;

    const point = this.toGraph(e);
    const node = this.renderer === 'canvas' ? this.hitTest(point.x, point.y) : null;
    if (node) {
      this.drag = {
        node,
        startX: e.clientX,
        startY: e.clientY,
        originX: node.x,
        originY: node.y,
        moved: false,
        shift: !!e.shiftKey,
      };
      this.startElastic(node, e.shiftKey);
    } else {
      this.pan = {
        startX: e.clientX,
        startY: e.clientY,
        viewX: this.view.x,
        viewY: this.view.y,
      };
      this.container.classList.add('is-panning');
    }
    try { this.container.setPointerCapture(e.pointerId); } catch { /* 某些 WebView 不支持 */ }
    this.hideTip();
    e.preventDefault();
  }

  onPointerMove(e) {
    if (this.drag) {
      const d = this.drag;
      const dx = e.clientX - d.startX;
      const dy = e.clientY - d.startY;
      if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
      const rect = this.container.getBoundingClientRect();
      const kx = this.view.w / (rect.width || 1);
      const ky = this.view.h / (rect.height || 1);
      const b = this.base;
      const node = d.node;
      node.x = clamp(d.originX + dx * kx, b.x + node.r, b.x + b.w - node.r);
      node.y = clamp(d.originY + dy * ky, b.y + node.r, b.y + b.h - node.r);
      this.updateNodePosition(node);
      return;
    }
    if (this.pan) {
      const rect = this.container.getBoundingClientRect();
      const dx = e.clientX - this.pan.startX;
      const dy = e.clientY - this.pan.startY;
      this.view.x = this.pan.viewX - dx * (this.view.w / (rect.width || 1));
      this.view.y = this.pan.viewY - dy * (this.view.h / (rect.height || 1));
      this.applyView();
      return;
    }
    if (this.renderer === 'canvas' && !this.elastic) {
      const point = this.toGraph(e);
      const node = this.hitTest(point.x, point.y);
      if (node !== this.hovered) {
        this.hovered = node;
        this.container.classList.toggle('is-hover-node', !!node);
        this.requestDraw();
      }
      this.showTip(node, e);
    }
  }

  onPointerUp(e) {
    const cancelled = e.type === 'pointercancel';
    if (this.drag) {
      const { node, moved, shift } = this.drag;
      this.drag = null;
      try { this.container.releasePointerCapture(e.pointerId); } catch { /* 忽略 */ }
      if (!moved && !cancelled) {
        this.cancelElastic();
        this.selectNode(node);
        if (node.broken) toast(`断链：${node.target}`);
        else emit('open-note', node.path);
      } else if (cancelled) {
        this.cancelElastic();
      } else {
        this.endElastic(shift);
      }
    }
    if (this.pan) {
      this.pan = null;
      this.container.classList.remove('is-panning');
      try { this.container.releasePointerCapture(e.pointerId); } catch { /* 忽略 */ }
    }
  }

  onDoubleClick(e) {
    if (this.renderer === 'svg' && e.target.closest && e.target.closest('.graph-node')) return;
    if (this.renderer === 'canvas') {
      const point = this.toGraph(e);
      if (this.hitTest(point.x, point.y)) return;
    }
    this.resetView();
  }

  showTip(node, e) {
    if (!this.tip) return;
    if (!node) {
      this.hideTip();
      return;
    }
    const rect = this.container.getBoundingClientRect();
    this.tip.textContent = node.broken ? `断链：${node.target}` : `${node.title} · ${node.path}`;
    this.tip.hidden = false;
    const tw = this.tip.offsetWidth;
    const th = this.tip.offsetHeight;
    const left = Math.min(Math.max(4, e.clientX - rect.left + 14), Math.max(4, rect.width - tw - 4));
    const top = Math.min(Math.max(4, e.clientY - rect.top + 14), Math.max(4, rect.height - th - 4));
    // 位置走 CSS 变量，颜色 / 圆角 / 阴影全部在 rightbar.css 里用 token 定义
    this.tip.style.setProperty('--tip-x', `${left}px`);
    this.tip.style.setProperty('--tip-y', `${top}px`);
  }

  hideTip() {
    if (this.tip) this.tip.hidden = true;
  }

  /* ---------------- 弹性拖拽 ---------------- */

  startElastic(node, shift) {
    this.cancelElastic();
    const neighbors = new Set();
    const rest = new Map();
    for (const edge of this.linkAdj.get(node) || []) {
      const nb = edge.node;
      neighbors.add(nb);
      rest.set(nb, Math.hypot(nb.x - node.x, nb.y - node.y));
    }
    const active = new Set([node, ...neighbors]);
    this.elastic = {
      node,
      neighbors,
      rest,
      active,
      dragging: true,
      shift: !!shift,
      frames: 0,
      raf: 0,
      last: 0,
    };
    this.setDragVisual(node, true);
    this.ensureElasticLoop();
  }

  /** 点击未拖动 / 重建时收起弹性状态，不做回弹。 */
  cancelElastic() {
    const e = this.elastic;
    if (!e) return;
    this.setDragVisual(e.node, false);
    if (e.raf) cancelAnimationFrame(e.raf);
    this.elastic = null;
    this.syncActive(e.active);
    if (this.renderer === 'canvas') this.requestDraw();
  }

  /** 松手：默认让整片区域阻尼回弹；Shift 则把节点钉在落点。 */
  endElastic(pin) {
    const e = this.elastic;
    if (!e || !e.dragging) return;
    e.dragging = false;
    e.frames = 0;
    const node = e.node;
    if (pin) {
      node.pinned = true;
      node.homeX = node.x;
      node.homeY = node.y;
      if (node.path) this.pins.set(node.path, { x: node.x, y: node.y });
      node.vx = 0;
      node.vy = 0;
      e.active.delete(node);
    }
    this.setDragVisual(node, false);
    if (this.renderer === 'svg' && node.el) node.el.classList.toggle('graph-node--pinned', !!node.pinned);
    if (this.renderer === 'canvas') this.requestDraw();
  }

  setDragVisual(node, on) {
    node.dragging = on;
    if (this.renderer === 'svg') {
      if (node.el) node.el.classList.toggle('graph-node--dragging', on);
      if (node.circle) node.circle.setAttribute('r', on ? node.r * 1.22 : node.r);
      if (node.text) node.text.setAttribute('y', node.y + (on ? node.r * 1.22 : node.r) + 13);
      for (const edge of this.linkAdj.get(node) || []) {
        if (edge.link.el) edge.link.el.classList.toggle('graph-link--drag', on);
        if (edge.node.el) edge.node.el.classList.toggle('graph-node--neighbor', on);
      }
    }
    if (this.renderer === 'canvas') this.requestDraw();
  }

  ensureElasticLoop() {
    const e = this.elastic;
    if (!e || e.raf) return;
    e.last = performance.now();
    const tick = (ts) => {
      const state = this.elastic;
      if (!state) return;
      state.raf = 0;
      const dt = Math.min(34, Math.max(8, ts - state.last));
      state.last = ts;
      this.stepElastic(dt);
      if (this.elastic === state && !state.raf) {
        state.raf = requestAnimationFrame(tick);
      }
    };
    e.raf = requestAnimationFrame(tick);
  }

  stepElastic(dt) {
    const e = this.elastic;
    if (!e) return;
    const k = Math.min(2, dt / 16.67);
    let maxSpeed = 0;
    if (e.dragging) {
      this.applyDragSprings(e);
      maxSpeed = this.integrateActive(e, k);
      this.collideFrame(e);
    } else {
      e.frames += 1;
      this.applySettleSprings(e);
      maxSpeed = this.integrateActive(e, k);
      // 回弹阶段只收紧弹簧，不再做碰撞分离：否则附近节点会把回位路径挡住，
      // 节点会卡在离平衡位十几像素的地方，违背「松手回位」的预期。
      if (e.frames > 90 || (e.frames > 10 && maxSpeed < 0.03)) {
        this.finishSettle(e);
        return;
      }
    }
    this.syncActive(e.active);
    if (this.renderer === 'canvas') this.requestDraw();
  }

  /** 拖动中：直连邻居被牵向被拖节点，其余被碰撞过的节点弱回原位。 */
  applyDragSprings(e) {
    const dragNode = e.node;
    for (const nb of e.neighbors) {
      if (nb === dragNode || nb.pinned) continue;
      const dx = dragNode.x - nb.x;
      const dy = dragNode.y - nb.y;
      const d = Math.hypot(dx, dy) || 0.001;
      const rest = e.rest.get(nb) || 80;
      const f = (d - rest) * 0.05;
      nb.vx += (dx / d) * f;
      nb.vy += (dy / d) * f;
    }
    for (const node of e.active) {
      if (node === dragNode || node.pinned) continue;
      const k = e.neighbors.has(node) ? 0.008 : 0.02;
      node.vx += (node.homeX - node.x) * k;
      node.vy += (node.homeY - node.y) * k;
    }
  }

  /** 松手后：整片区域一起往各自平衡位收缩。 */
  applySettleSprings(e) {
    for (const node of e.active) {
      if (node.pinned) continue;
      node.vx += (node.homeX - node.x) * 0.075;
      node.vy += (node.homeY - node.y) * 0.075;
    }
  }

  integrateActive(e, k) {
    let maxSpeed = 0;
    const b = this.base;
    for (const node of e.active) {
      if (node.pinned || (e.dragging && node === e.node)) {
        node.vx = 0;
        node.vy = 0;
        continue;
      }
      node.vx *= Math.pow(0.8, k);
      node.vy *= Math.pow(0.8, k);
      let speed = Math.hypot(node.vx, node.vy);
      if (speed > 18) {
        node.vx = (node.vx / speed) * 18;
        node.vy = (node.vy / speed) * 18;
        speed = 18;
      }
      node.x = clamp(node.x + node.vx * k, b.x + node.r, b.x + b.w - node.r);
      node.y = clamp(node.y + node.vy * k, b.y + node.r, b.y + b.h - node.r);
      if (speed > maxSpeed) maxSpeed = speed;
    }
    return maxSpeed;
  }

  /** 拖拽帧内的局部碰撞：被拖节点把挡路的节点沿径向推开，并进入可回弹集合。 */
  collideFrame(e) {
    if (!this.nodes.length) return;
    const grid = buildGrid(this.nodes, this.collisionCell);
    const cell = this.collisionCell;
    const near = (node) => {
      const gx = Math.floor(node.x / cell);
      const gy = Math.floor(node.y / cell);
      const out = [];
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(`${gx + ox}:${gy + oy}`);
          if (bucket) out.push(...bucket);
        }
      }
      return out;
    };

    const dragNode = e.dragging ? e.node : null;
    if (dragNode) {
      for (const other of near(dragNode)) {
        if (other === dragNode) continue;
        const dx = other.x - dragNode.x;
        const dy = other.y - dragNode.y;
        const d = Math.hypot(dx, dy);
        const min = dragNode.collideR + other.collideR;
        if (d >= min) continue;
        const ux = d < 0.001 ? 1 : dx / d;
        const uy = d < 0.001 ? 0 : dy / d;
        const overlap = Math.min(14, min - d);
        if (!other.pinned) {
          other.x += ux * overlap * 0.75;
          other.y += uy * overlap * 0.75;
          other.vx += ux * overlap * 0.45;
          other.vy += uy * overlap * 0.45;
        }
        if (!other.broken && !other.pinned) e.active.add(other);
      }
    }

    for (const node of Array.from(e.active)) {
      if (node === dragNode || node.pinned) continue;
      for (const other of near(node)) {
        if (other === node || other === dragNode) continue;
        const bothActive = e.active.has(other);
        if (bothActive && other._cid < node._cid) continue;
        const dx = node.x - other.x;
        const dy = node.y - other.y;
        const d = Math.hypot(dx, dy);
        const min = node.collideR + other.collideR;
        if (d >= min) continue;
        const ux = d < 0.001 ? 1 : dx / d;
        const uy = d < 0.001 ? 0 : dy / d;
        const overlap = Math.min(12, min - d);
        const own = bothActive ? 0.5 : 0.85;
        node.x += ux * overlap * own;
        node.y += uy * overlap * own;
        node.vx += ux * overlap * 0.25;
        node.vy += uy * overlap * 0.25;
        if (bothActive && !other.pinned) {
          other.x -= ux * overlap * 0.5;
          other.y -= uy * overlap * 0.5;
          other.vx -= ux * overlap * 0.25;
          other.vy -= uy * overlap * 0.25;
        }
      }
    }
  }

  syncActive(active) {
    if (!active || this.renderer !== 'svg') return;
    for (const node of active) {
      if (node.el) this.updateNodePosition(node);
    }
  }

  finishSettle(e) {
    for (const node of e.active) {
      if (node.pinned) continue;
      if (Math.hypot(node.x - node.homeX, node.y - node.homeY) < 3) {
        node.x = node.homeX;
        node.y = node.homeY;
      }
      node.vx = 0;
      node.vy = 0;
    }
    if (e.raf) cancelAnimationFrame(e.raf);
    this.elastic = null;
    this.syncActive(e.active);
    if (this.renderer === 'canvas') this.requestDraw();
  }

  /** SVG 节点拖拽：拖动只平移该节点，邻居/碰撞由弹性循环按帧处理。 */
  attachSvgNode(node) {
    let dragging = false;
    let moved = false;
    let startX = 0;
    let startY = 0;
    let originX = 0;
    let originY = 0;
    let shift = false;

    node.el.addEventListener('pointerdown', (e) => {
      if (e.button != null && e.button !== 0) return;
      dragging = true;
      moved = false;
      shift = !!e.shiftKey;
      startX = e.clientX;
      startY = e.clientY;
      originX = node.x;
      originY = node.y;
      this.startElastic(node, shift);
      try { node.el.setPointerCapture(e.pointerId); } catch { /* 某些 WebView 不支持 */ }
      e.preventDefault();
      e.stopPropagation();
    });

    node.el.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
      const rect = this.container.getBoundingClientRect();
      const kx = this.view.w / (rect.width || 1);
      const ky = this.view.h / (rect.height || 1);
      const b = this.base;
      node.x = clamp(originX + dx * kx, b.x + node.r, b.x + b.w - node.r);
      node.y = clamp(originY + dy * ky, b.y + node.r, b.y + b.h - node.r);
      this.updateNodePosition(node);
    });

    const finish = (e) => {
      if (!dragging) return;
      dragging = false;
      try { node.el.releasePointerCapture(e.pointerId); } catch { /* 忽略 */ }
      if (!moved) {
        this.cancelElastic();
        this.selectNode(node);
        if (node.broken) toast(`断链：${node.target}`);
        else emit('open-note', node.path);  // 未拖动则视为点击
      } else if (e.type === 'pointercancel') {
        this.cancelElastic();
      } else {
        this.endElastic(shift);
      }
    };
    node.el.addEventListener('pointerup', finish);
    node.el.addEventListener('pointercancel', finish);
  }
}

/* ------------------------------------------------------------------ 力导向 */

const BASE_R = 16;
const FOCUS_R = 22;
const SMALL_REPULSION = 4200;
const LARGE_REPULSION = 2600;

/**
 * 小图力导向迭代（180 步）：① 节点间斥力（带度数电荷） ② 有边节点间弹簧引力
 * ③ 向中心的弱向心力 ④ 速度衰减 + 边界约束。一次性算完，无逐帧动画。
 */
function simulate(list, links, cx, cy, W, H) {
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
function simulateLarge(list, links, cx, cy) {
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
function relaxOnce(list, links, cx, cy, large) {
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

function createCell(x, y, size) {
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

function buildQuadTree(list) {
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

function insertBody(cell, body) {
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

function subdivide(cell) {
  const h = cell.size / 2;
  cell.nw = createCell(cell.x, cell.y, h);
  cell.ne = createCell(cell.x + h, cell.y, h);
  cell.sw = createCell(cell.x, cell.y + h, h);
  cell.se = createCell(cell.x + h, cell.y + h, h);
}

function insertIntoChild(cell, body) {
  const half = cell.size / 2;
  const east = body.x >= cell.x + half;
  const south = body.y >= cell.y + half;
  const child = south ? (east ? cell.se : cell.sw) : (east ? cell.ne : cell.nw);
  insertBody(child, body);
}

function applyRepulsion(cell, node, theta, repulsion) {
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

function pushRepulsion(node, dx, dy, otherCharge, repulsion) {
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

function setLine(line, link) {
  line.setAttribute('x1', link.a.x);
  line.setAttribute('y1', link.a.y);
  line.setAttribute('x2', link.b.x);
  line.setAttribute('y2', link.b.y);
}

function isLinkFocus(a, b, focusPath) {
  if (!focusPath) return false;
  return a.path === focusPath || b.path === focusPath;
}

function computeBounds(list, pad) {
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
function measureLayout(list) {
  const nodes = list.filter((n) => Number.isFinite(n.x) && Number.isFinite(n.y));
  const n = nodes.length;
  if (n < 2) {
    return { nodes: n, minCenter: 0, minGap: 0, nearestAvg: 0, overlaps: 0 };
  }
  let minCenter = Infinity;
  let minGap = Infinity;
  let overlaps = 0;
  const nearest = new Array(n).fill(Infinity);
  for (let i = 0; i < n; i++) {
    const a = nodes[i];
    for (let j = i + 1; j < n; j++) {
      const b = nodes[j];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      if (d < nearest[i]) nearest[i] = d;
      if (d < nearest[j]) nearest[j] = d;
      if (d < minCenter) minCenter = d;
      const gap = d - a.r - b.r;
      if (gap < minGap) minGap = gap;
      if (d < a.r + b.r - 0.5) overlaps += 1;
    }
  }
  let nearestSum = 0;
  for (const value of nearest) {
    if (Number.isFinite(value)) nearestSum += value;
  }
  const gap = minGap === Infinity ? 0 : minGap;
  return {
    nodes: n,
    minCenter: round(minCenter === Infinity ? 0 : minCenter),
    minGap: round(gap),
    nearestAvg: round(nearestSum / n),
    overlaps,
  };
}

/** 大图的孤立节点放到外环层：按周长均分，人多时自动分多层，保证环上互不重叠。 */
function placeOrphansOnRing(list) {
  const linked = list.filter((n) => !n.isOrphan && !n.broken);
  const orphans = list.filter((n) => n.isOrphan && !n.broken);
  if (!linked.length || !orphans.length) return;
  let cx = 0;
  let cy = 0;
  for (const n of linked) { cx += n.x; cy += n.y; }
  cx /= linked.length;
  cy /= linked.length;
  let radius = 0;
  for (const n of linked) radius = Math.max(radius, Math.hypot(n.x - cx, n.y - cy));
  if (radius < 40) radius = 40;
  const maxCr = orphans.reduce((m, n) => Math.max(m, n.collideR), 0);
  const spacing = maxCr * 2 + 10;
  // 多层外环：优先就近排布，避免 93 个孤立点被摊成一个巨大单环把主体压小
  let ringR = radius + maxCr + 22;
  let index = 0;
  let layer = 0;
  while (index < orphans.length) {
    const capacity = Math.max(1, Math.floor((Math.PI * 2 * ringR) / spacing));
    const take = Math.min(capacity, orphans.length - index);
    for (let k = 0; k < take; k++) {
      const angle = (k / take) * Math.PI * 2 + 0.35 + layer * 0.61;
      const jitter = (pseudoRandom(index + 811) - 0.5) * 4;
      const node = orphans[index];
      node.x = cx + Math.cos(angle) * (ringR + jitter);
      node.y = cy + Math.sin(angle) * (ringR + jitter);
      node.vx = 0;
      node.vy = 0;
      index += 1;
    }
    layer += 1;
    ringR += spacing * 1.05;
  }
}

/** 面板通常是宽屏：把方形力导向结果沿 x 轻拉伸，避免左右空白、提高横向间隔。 */
function stretchToViewportAspect(list, W, H) {
  const b = computeBounds(list, 0);
  const bw = b.x1 - b.x0;
  const bh = b.y1 - b.y0;
  if (bw <= 1 || bh <= 1) return;
  const target = Math.min(2, W / Math.max(1, H));
  const stretch = target / (bw / bh);
  if (stretch <= 1.08) return;
  const cx = (b.x0 + b.x1) / 2;
  for (const node of list) {
    node.x = cx + (node.x - cx) * stretch;
  }
}

function buildLinkAdjacency(list, links) {
  const map = new Map();
  for (const node of list) map.set(node, []);
  for (const link of links) {
    if (map.has(link.a)) map.get(link.a).push({ node: link.b, link });
    if (map.has(link.b)) map.get(link.b).push({ node: link.a, link });
  }
  return map;
}

function collisionCellSize(list) {
  let max = 0;
  for (const node of list) max = Math.max(max, node.collideR);
  return Math.max(24, max * 2 + 4);
}

/** 网格哈希（O(n) 建表）；查询圆心周围 3×3 格即可。 */
function buildGrid(nodes, cellSize) {
  const grid = new Map();
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i];
    node._cid = i;
    const gx = Math.floor(node.x / cellSize);
    const gy = Math.floor(node.y / cellSize);
    const key = `${gx}:${gy}`;
    let bucket = grid.get(key);
    if (!bucket) {
      bucket = [];
      grid.set(key, bucket);
    }
    bucket.push(node);
  }
  return grid;
}

/**
 * 静态碰撞消解：每轮 O(n) 建网格 + 邻域投影，多轮后把圆心距推到 collideR 之和附近。
 * 节点只做小幅位置修正，不改变整体社区结构；18 轮 ≈ 20ms（600 节点）。
 */
function resolveCollisions(list, { iterations = 3, bounds = null } = {}) {
  const n = list.length;
  if (n < 2) return;
  const cellSize = collisionCellSize(list);
  for (let it = 0; it < iterations; it++) {
    const grid = buildGrid(list, cellSize);
    for (const node of list) {
      const gx = Math.floor(node.x / cellSize);
      const gy = Math.floor(node.y / cellSize);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(`${gx + ox}:${gy + oy}`);
          if (!bucket) continue;
          for (const other of bucket) {
            if (other._cid <= node._cid) continue;
            let dx = node.x - other.x;
            let dy = node.y - other.y;
            let d = Math.hypot(dx, dy);
            const min = node.collideR + other.collideR;
            if (d >= min) continue;
            if (d < 0.001) {
              dx = pseudoRandom(node._cid + other._cid * 3) - 0.5;
              dy = pseudoRandom(other._cid * 7 + node._cid) - 0.5;
              d = Math.hypot(dx, dy) || 1;
            }
            const overlap = min - d;
            const ux = dx / d;
            const uy = dy / d;
            if (!node.pinned && !other.pinned) {
              node.x += ux * overlap * 0.42;
              node.y += uy * overlap * 0.42;
              other.x -= ux * overlap * 0.42;
              other.y -= uy * overlap * 0.42;
            } else if (!other.pinned) {
              other.x -= ux * overlap * 0.9;
              other.y -= uy * overlap * 0.9;
            } else if (!node.pinned) {
              node.x += ux * overlap * 0.9;
              node.y += uy * overlap * 0.9;
            }
          }
        }
      }
    }
    if (bounds) {
      for (const node of list) {
        node.x = clamp(node.x, bounds.x0 + node.r, bounds.x1 - node.r);
        node.y = clamp(node.y, bounds.y0 + node.r, bounds.y1 - node.r);
      }
    }
  }
}

function readPalette(root) {
  const cs = getComputedStyle(root || document.documentElement);
  const v = (name) => cs.getPropertyValue(name).trim();
  // 背景取 --bg-panel：比 --bg 提亮一档，深色皮肤下不会死黑，与本地画布 CSS 背景一致。
  // 变量缺失时退回 CSS 系统色关键字，不写死任何十六进制 / rgba。
  return {
    bg: v('--bg-panel') || 'Canvas',
    nodeFill: v('--bg-elevated') || 'Canvas',
    nodeStroke: v('--text-dim') || 'GrayText',
    hover: v('--bg-hover') || 'Canvas',
    accent: v('--accent') || 'LinkText',
    accentFaint: v('--accent-faint') || 'transparent',
    border: v('--border-strong') || 'GrayText',
    broken: v('--broken') || 'CanvasText',
    textSecondary: v('--text-secondary') || 'CanvasText',
    textStrong: v('--text') || 'CanvasText',
    textDim: v('--text-dim') || 'GrayText',
    font: cs.fontFamily || 'system-ui, sans-serif',
  };
}

function topFolder(path) {
  const p = String(path || '').replace(/\\/g, '/');
  const idx = p.indexOf('/');
  return idx === -1 ? ROOT_FOLDER : p.slice(0, idx);
}

function option(value, label) {
  const el = document.createElement('option');
  el.value = value;
  el.textContent = label;
  return el;
}

function span(text) {
  const el = document.createElement('span');
  el.className = 'graph-toolbar__label';
  el.textContent = text;
  return el;
}

/** 基于种子的确定性伪随机 [0,1)，替代 Math.random 以免每次刷新位置乱跳。 */
function pseudoRandom(seed) {
  const v = Math.sin(seed * 12.9898 + 78.233) * 43758.5453;
  return v - Math.floor(v);
}

function clamp(v, lo, hi) {
  if (lo > hi) return (lo + hi) / 2;
  return Math.max(lo, Math.min(hi, v));
}

function round(v) {
  return Math.round(v * 100) / 100;
}

function truncate(text, max) {
  const s = String(text == null ? '' : text);
  return s.length > max ? `${s.slice(0, max)}…` : s;
}
