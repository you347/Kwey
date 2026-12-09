/* ══════════ Kwey 宣传页 · 纸海引擎 ══════════ */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
const lerp = (a, b, t) => a + (b - a) * t;
const rnd = (a, b) => a + Math.random() * (b - a);
const easeOut = (t) => 1 - Math.pow(1 - t, 3);
const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const isMobile = matchMedia('(max-width: 700px)').matches;

let vw = innerWidth, vh = innerHeight;

/* ════════════════ 纸海 ════════════════ */
const sea = $('#sea');
const sctx = sea.getContext('2d');
let DPR = 1;

const SPR_W = 120, SPR_H = 170, PAD = 26;

function makeSprites() {
  const arr = [];
  for (let v = 0; v < 3; v++) {
    const c = document.createElement('canvas');
    c.width = SPR_W + PAD * 2; c.height = SPR_H + PAD * 2;
    const g = c.getContext('2d');
    g.translate(PAD, PAD);
    g.shadowColor = 'rgba(70,50,26,.38)'; g.shadowBlur = 16; g.shadowOffsetY = 9;
    g.fillStyle = '#FFFDF8'; g.fillRect(0, 0, SPR_W, SPR_H);
    g.shadowColor = 'transparent';
    g.fillStyle = 'rgba(34,30,24,.30)';
    g.fillRect(16, 18, SPR_W * (.28 + v * .07), 4);
    g.fillStyle = 'rgba(190,182,166,.46)';
    for (let i = 0; i < 9; i++) {
      const lw = SPR_W * (.38 + ((i * 7 + v * 3) % 5) * .1);
      g.fillRect(16, 38 + i * 13, lw, 2);
    }
    g.strokeStyle = 'rgba(34,30,24,.09)';
    g.strokeRect(.5, .5, SPR_W - 1, SPR_H - 1);
    arr.push(c);
  }
  return arr;
}
const SPR = makeSprites();

const N = isMobile ? 150 : 320;
const P = [];

function seed() {
  P.length = 0;
  const cx = vw / 2, cy = vh / 2;
  for (let i = 0; i < N; i++) {
    const sx = rnd(-.12, 1.12) * vw, sy = rnd(-.12, 1.12) * vh;
    P.push({
      sx, sy,
      x: cx + rnd(-30, 30), y: cy + rnd(-30, 30),
      vx: rnd(-2, 2), vy: rnd(-2, 2),
      a: rnd(-45, 45), va: 0,
      s: rnd(.26, 1.2), v: i % 3,
      ox: rnd(-1, 1), oy: rnd(-1, 1),
      th: rnd(0, Math.PI * 2), fr: rnd(.86, 1.14),   // 边框环的角度与半径抖动
      rr: Math.pow(Math.random(), .6),
      ph: rnd(0, 6.28),
      sp: rnd(.8, 1.25),          // 弹簧强度倍率，让炸开有先后
    });
  }
  P.sort((a, b) => a.s - b.s);
}

function fitSea() {
  DPR = Math.min(devicePixelRatio || 1, isMobile ? 1.5 : 2);
  vw = innerWidth; vh = innerHeight;
  sea.width = Math.round(vw * DPR);
  sea.height = Math.round(vh * DPR);
  sctx.setTransform(DPR, 0, 0, DPR, 0, 0);
}

/* ════════════════ 状态 ════════════════ */
const S = {
  stack: 0, stackT: 0,   // 散布 → 收拢
  frame: 0, frameT: 0,   // 收拢 → 边框
  dark: 0, darkT: 0,     // 深色段，纸海淡出
};
const mouse = { x: -9999, y: -9999 };
let heroRect = null;
let started = false;
let loaderDone = false;

const el = {};
function cacheLayout() {
  el.wrap = $('#stageWrap');
  el.hero = $('#hero');
  el.hint = $('#scrollHint');
  el.cap = $('#stageCaption');
  el.reveal = $('#reveal');
  el.dark = $('#featGraph');
  el.cursor = $('#cursor');
  const r = el.hero.getBoundingClientRect();
  heroRect = { x: r.left - 30, y: r.top - 30, w: r.width + 60, h: r.height + 60 };
}

function measure() {
  const y = scrollY;
  const total = el.wrap.offsetHeight - vh;
  S.stackT = clamp(-el.wrap.getBoundingClientRect().top / total / 0.7, 0, 1);
  const rv = el.reveal.offsetTop;
  S.frameT = clamp((y + vh * 0.55 - rv) / (vh * 0.7), 0, 1);
  const dt = el.dark.offsetTop, dh = el.dark.offsetHeight;
  S.darkT = clamp(Math.min((y + vh - dt) / (vh * 0.5), (dt + dh - y) / (vh * 0.5)), 0, 1);
}

/* ════════════════ 绘制 ════════════════ */
function drawSea(t) {
  sctx.clearRect(0, 0, vw, vh);

  // 背景
  const bg = sctx.createRadialGradient(vw * .5, vh * .5, 0, vw * .5, vh * .5, Math.max(vw, vh) * .72);
  bg.addColorStop(0, '#F8F3E9'); bg.addColorStop(1, '#EBE2D1');
  sctx.fillStyle = bg; sctx.fillRect(0, 0, vw, vh);

  if (!started) return;

  const e1 = easeInOut(S.stack), e2 = easeInOut(S.frame);
  const cx = vw / 2, cy = vh * .5;
  const K = .014, DAMP = .9, R = 190;
  const globalA = 1 - S.dark;

  if (globalA < 0.01) return;

  // 收拢后的朱砂光（画在纸下面）
  if (e1 > .3 && e2 < .8) {
    const la = (e1 - .3) * .32 * (1 - e2);
    const g = sctx.createRadialGradient(cx, cy * .86, 0, cx, cy * .86, 330);
    g.addColorStop(0, `rgba(181,69,44,${la.toFixed(3)})`);
    g.addColorStop(.55, `rgba(181,69,44,${(la * .32).toFixed(3)})`);
    g.addColorStop(1, 'rgba(181,69,44,0)');
    sctx.fillStyle = g; sctx.fillRect(cx - 330, cy * .86 - 330, 660, 660);
  }

  const heroF = 1 - e1;
  const hr = heroRect;

  for (let i = 0; i < N; i++) {
    const o = P[i];

    const dr = (1 - e1) * (1 - e2);
    const dx = Math.sin(t * .5 + o.ph) * 14 * dr;
    const dy = Math.cos(t * .42 + o.ph * 1.3) * 18 * dr;

    // 三个形态
    const sx = o.sx + dx, sy = o.sy + dy;
    const kx = cx + o.ox * (46 + o.rr * 112), ky = cy * .86 + o.oy * (64 + o.rr * 156);
    const fx = cx + Math.cos(o.th) * vw * .60 * o.fr;
    const fy = cy + Math.sin(o.th) * vh * .72 * o.fr;

    let tx = lerp(sx, kx, e1), ty = lerp(sy, ky, e1);
    tx = lerp(tx, fx, e2); ty = lerp(ty, fy, e2);

    const k = K * o.sp;
    o.vx += (tx - o.x) * k; o.vy += (ty - o.y) * k;

    // 鼠标斥力
    if (e2 < .9) {
      const mdx = o.x - mouse.x, mdy = o.y - mouse.y, md = Math.hypot(mdx, mdy);
      if (md < R && md > .01) {
        const f = (1 - md / R) * (1 - md / R) * 7 * (1 - e1 * .6) * (1 - e2);
        o.vx += mdx / md * f; o.vy += mdy / md * f; o.va += mdx / md * f * .25;
      }
    }

    // 文字避让：标题周围的纸被推开
    if (heroF > .05 && hr) {
      const nx = clamp(o.x, hr.x, hr.x + hr.w), ny = clamp(o.y, hr.y, hr.y + hr.h);
      let ddx = o.x - nx, ddy = o.y - ny;
      let dd = Math.hypot(ddx, ddy);
      if (dd < 120) {
        if (dd < .5) { // 在矩形内部：推向最近的边
          const l = o.x - hr.x, r2 = hr.x + hr.w - o.x, tp = o.y - hr.y, bt = hr.y + hr.h - o.y;
          const m = Math.min(l, r2, tp, bt);
          if (m === l) { ddx = -1; ddy = 0; } else if (m === r2) { ddx = 1; ddy = 0; }
          else if (m === tp) { ddx = 0; ddy = -1; } else { ddx = 0; ddy = 1; }
          dd = 1;
        }
        const f = (1 - dd / 120) * 5 * heroF;
        o.vx += ddx / dd * f; o.vy += ddy / dd * f;
      }
    }

    o.vx *= DAMP; o.vy *= DAMP;
    o.x += o.vx; o.y += o.vy;

    // 角度
    const ta = lerp(lerp(o.a, o.ox * 9, e1), o.a * 1.6 + t * 4, e2);
    o.va += (ta - o.a) * .06; o.va *= .88; o.a += o.va;

    const sc = o.s * lerp(1, .78, e1) * lerp(1, .5, e2);
    const a = lerp(1, .22, e2) * globalA;
    if (a < .01) continue;

    const spr = SPR[o.v], sw = SPR_W + PAD * 2, sh = SPR_H + PAD * 2;
    sctx.globalAlpha = a;
    sctx.save();
    sctx.translate(o.x, o.y);
    sctx.rotate(o.a * Math.PI / 180);
    sctx.scale(sc, sc);
    sctx.drawImage(spr, -sw / 2, -sh / 2);
    sctx.restore();
  }
  sctx.globalAlpha = 1;
}

/* ════════════════ 首屏文字 ════════════════ */
function renderHero() {
  const hp = clamp(S.stack / 0.5, 0, 1);
  el.hero.style.opacity = String(1 - hp);
  el.hero.style.transform = `translateY(${(-hp * 44).toFixed(1)}px)`;
  el.hero.style.filter = hp > .02 ? `blur(${(hp * 5).toFixed(2)}px)` : 'none';
  el.hint.style.opacity = String(loaderDone ? clamp(1 - S.stack / 0.14, 0, 1) : 0);
  const cp = clamp((S.stack - 0.68) / 0.26, 0, 1) * (1 - S.frame);
  el.cap.style.opacity = String(cp);
  el.cap.style.transform = `translateX(-50%) translateY(${((1 - cp) * 14).toFixed(1)}px)`;
}

/* ════════════════ 光标 ════════════════ */
let cx0 = vw / 2, cy0 = vh / 2, ctx0 = cx0, cty = cy0;
function initCursor() {
  if (isMobile) return;
  addEventListener('mousemove', (e) => {
    mouse.x = e.clientX; mouse.y = e.clientY;
    ctx0 = e.clientX; cty = e.clientY;
    el.cursor.classList.add('on');
  }, { passive: true });
  document.addEventListener('mouseleave', () => el.cursor.classList.remove('on'));
  const hov = 'a, button, .res, .btn, .app';
  document.addEventListener('mouseover', (e) => { if (e.target.closest(hov)) el.cursor.classList.add('big'); });
  document.addEventListener('mouseout', (e) => { if (e.target.closest(hov)) el.cursor.classList.remove('big'); });
}
function renderCursor() {
  if (isMobile) return;
  cx0 = lerp(cx0, ctx0, .22); cy0 = lerp(cy0, cty, .22);
  el.cursor.style.transform = `translate3d(${cx0.toFixed(1)}px,${cy0.toFixed(1)}px,0) translate(-50%,-50%)`;
}

/* ════════════════ 主循环 ════════════════ */
function loop(ms) {
  const t = ms / 1000;
  S.stack = lerp(S.stack, S.stackT, reduced ? 1 : .1);
  S.frame = lerp(S.frame, S.frameT, reduced ? 1 : .08);
  S.dark = lerp(S.dark, S.darkT, reduced ? 1 : .1);
  drawSea(t);
  renderHero();
  renderCursor();
  requestAnimationFrame(loop);
}

/* ════════════════ 入场动画 ════════════════ */
function splitTitle() {
  $$('.hero h1 .ln').forEach((ln, li) => {
    const text = ln.textContent;
    ln.textContent = '';
    Array.from(text).forEach((ch, i) => {
      const s = document.createElement('span');
      s.textContent = ch;
      s.style.transitionDelay = (0.55 + (li * 4 + i) * 0.062).toFixed(3) + 's';
      ln.appendChild(s);
    });
  });
}

function runLoader() {
  const num = $('#loaderNum'), box = $('#loader');
  const T = reduced ? 0 : 1150;
  const t0 = performance.now();
  (function step() {
    const k = clamp((performance.now() - t0) / T, 0, 1);
    num.textContent = String(Math.round(easeOut(k) * 100)).padStart(3, '0');
    if (k < 1) return requestAnimationFrame(step);
    box.classList.add('done');
    loaderDone = true;
    started = true;
    seed();
    document.body.classList.add('loaded');
  })();
}

/* ════════════════ 滚动观察 ════════════════ */
function initReveals() {
  const io = new IntersectionObserver((entries) => {
    entries.forEach((en) => {
      if (en.isIntersecting) {
        en.target.classList.add('in');
        startTypewriter(en.target);
      } else if (en.target.classList.contains('feat')) {
        en.target.classList.remove('in');
      }
    });
  }, { threshold: 0.35 });
  $$('.reveal, .feat, .tline').forEach((n) => io.observe(n));
}

let typedOnce = false;
function startTypewriter(scope) {
  if (scope.id !== 'featSearch' || typedOnce) return;
  typedOnce = true;
  const elT = $('#sbText'), text = '上次讲山的那篇';
  let i = 0;
  const step = () => { if (i > text.length) return; elT.textContent = text.slice(0, i++); setTimeout(step, 95); };
  setTimeout(step, 600);
}

/* ════════════════ 图谱 ════════════════ */
function buildGraph(svg, o) {
  const { cx, cy, r, n, nodeR, labels, cross } = o;
  const edges = svg.querySelector('#edges'), nodes = svg.querySelector('#nodes');
  if (!edges || !nodes) return;
  const NS = 'http://www.w3.org/2000/svg';
  const pts = [];
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 - Math.PI / 2;
    pts.push([cx + Math.cos(a) * r, cy + Math.sin(a) * r]);
  }
  const addLine = (x1, y1, x2, y2, delay, op) => {
    const l = document.createElementNS(NS, 'line');
    l.setAttribute('x1', x1); l.setAttribute('y1', y1);
    l.setAttribute('x2', x2); l.setAttribute('y2', y2);
    l.setAttribute('class', 'edge'); if (op) l.setAttribute('opacity', op);
    const len = Math.hypot(x2 - x1, y2 - y1);
    l.style.strokeDasharray = String(len); l.style.strokeDashoffset = String(len);
    l.style.transition = `stroke-dashoffset .95s cubic-bezier(.2,.8,.2,1) ${delay}s`;
    edges.appendChild(l);
  };
  pts.forEach(([x, y], i) => {
    addLine(cx, cy, x, y, .25 + i * .045);
    const c = document.createElementNS(NS, 'circle');
    c.setAttribute('cx', x); c.setAttribute('cy', y); c.setAttribute('r', nodeR);
    c.setAttribute('class', 'node');
    c.style.transformOrigin = `${x}px ${y}px`;
    c.style.transform = 'scale(0)';
    c.style.transition = `transform .55s cubic-bezier(.2,.8,.2,1) ${.2 + i * .045}s`;
    nodes.appendChild(c);
    if (labels && labels[i]) {
      const tx = document.createElementNS(NS, 'text');
      tx.setAttribute('x', x); tx.setAttribute('y', y + nodeR + 15);
      tx.setAttribute('text-anchor', 'middle'); tx.textContent = labels[i];
      tx.style.opacity = '0'; tx.style.transition = `opacity .6s ease ${.6 + i * .04}s`;
      nodes.appendChild(tx);
    }
  });
  (cross || []).forEach(([a, b], k) => addLine(pts[a][0], pts[a][1], pts[b][0], pts[b][1], .6 + k * .07, .3));
  const core = document.createElementNS(NS, 'circle');
  core.setAttribute('cx', cx); core.setAttribute('cy', cy); core.setAttribute('r', nodeR + 5);
  core.setAttribute('class', 'node-core');
  nodes.appendChild(core);
  requestAnimationFrame(() => setTimeout(() => {
    edges.querySelectorAll('.edge').forEach((l) => (l.style.strokeDashoffset = '0'));
    nodes.querySelectorAll('circle').forEach((c) => (c.style.transform = 'scale(1)'));
    nodes.querySelectorAll('text').forEach((x) => (x.style.opacity = '1'));
  }, 120));
}

function initGraphs() {
  const big = $('#bigGraph');
  if (big) buildGraph(big, {
    cx: 300, cy: 300, r: 198, n: 12, nodeR: 17,
    labels: { 0: '09 大语言模型', 3: '06 卷积神经网络', 6: '04 反向传播', 9: '12 前沿全景' },
    cross: [[1, 4], [4, 8], [2, 10], [7, 11], [0, 5]],
  });
  const mini = $('#miniGraph');
  if (mini) {
    mini.innerHTML = `<svg viewBox="0 0 160 210" style="width:100%;height:100%"><g id="edges"></g><g id="nodes"></g></svg>`;
    buildGraph(mini.querySelector('svg'), { cx: 80, cy: 104, r: 66, n: 8, nodeR: 7 });
  }
}

/* ════════════════ 启动 ════════════════ */
function init() {
  fitSea();
  cacheLayout();
  splitTitle();
  void document.body.offsetHeight;
  initCursor();
  initReveals();
  initGraphs();
  addEventListener('scroll', () => { if (el.wrap) measure(); }, { passive: true });
  addEventListener('resize', () => {
    fitSea(); cacheLayout(); measure();
    P.forEach((o) => { o.sx = clamp(o.sx, -50, vw + 50); o.sy = clamp(o.sy, -50, vh + 50); });
  });
  measure();
  requestAnimationFrame(loop);
  setTimeout(runLoader, 80);
  setTimeout(() => document.body.classList.add('loaded'), 2200); // 兜底
}

if (document.readyState === 'loading') addEventListener('DOMContentLoaded', init);
else init();
