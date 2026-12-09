/* ============================================================
   Kwey 产品站 · 交互层
   1. 主题切换（跟随系统 + 记忆）
   2. 滚动入场（IntersectionObserver）
   3. 删索引实验（真实路径叙事）
   4. 演示标签 / 代码标签 / 复制
   5. MCP 工具索引 + 控制台回放
   6. 命令面板（Ctrl+K / "/"）
   7. 当前章节高亮
   ============================================================ */
(() => {
  'use strict';

  const $  = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------------- 1. 主题 ---------------- */
  const root = document.documentElement;
  const THEME_KEY = 'kwey-theme';

  const applyTheme = (t) => {
    root.dataset.theme = t;
    const meta = $('meta[name="theme-color"]');
    if (meta) meta.content = t === 'light' ? '#f6f1e7' : '#121417';
    const ico = $('#ico-theme');
    if (ico) {
      ico.innerHTML = t === 'light'
        ? '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4"/>'
        : '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>';
    }
    const btn = $('#theme-toggle');
    if (btn) {
      btn.setAttribute('aria-label', t === 'light' ? '切换到深色主题' : '切换到浅色主题');
      btn.setAttribute('aria-pressed', String(t === 'light'));
    }
  };

  const saved = localStorage.getItem(THEME_KEY);
  applyTheme(saved || 'dark');

  $('#theme-toggle')?.addEventListener('click', () => {
    const next = root.dataset.theme === 'light' ? 'dark' : 'light';
    applyTheme(next);
    localStorage.setItem(THEME_KEY, next);
  });

  /* ---------------- 2. 滚动入场 ---------------- */
  if (reduce) {
    $$('.reveal').forEach(el => el.classList.add('in'));
  } else {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        // 同批元素错峰 70ms，形成一次编排而不是齐刷刷上浮
        const delay = Number(e.target.dataset.delay || 0);
        setTimeout(() => e.target.classList.add('in'), delay);
        io.unobserve(e.target);
      });
    }, { threshold: 0.16, rootMargin: '0px 0px -8% 0px' });

    $$('.reveal').forEach((el, i) => {
      const group = el.parentElement;
      const idx = group ? [...group.querySelectorAll('.reveal')].indexOf(el) : i;
      el.dataset.delay = String(Math.min(idx, 5) * 70);
      io.observe(el);
    });
  }

  /* ---------------- 3. 删索引实验 ---------------- */
  const nukeBtn = $('#nuke-btn');
  const nukeOut = $('#nuke-out');
  const idxDot  = $('#idx-dot');
  const idxText = $('#idx-text');
  const winTitle = $('#win-title');

  const STEPS_OK = [
    '删除 .kwey/ → 索引、设置、token 全部消失',
    '重新打开同一文件夹 → 扫描 1,264 个 .md',
    'FTS5 整库重建 · 链接图重算 → 0 条内容丢失',
    '结论：索引是可推导的缓存，笔记才是本体'
  ];
  const STEPS_WORK = [
    '正在删除 .kwey/index.db …',
    '索引不可用 · 检索与反链暂停',
    '扫描磁盘 · 找到 1,264 个 Markdown 文件',
    '重建 FTS5 倒排 · 重算 3,891 条链接',
    '重建完成 · 打开 2026 计划.md 校验正文'
  ];

  const NUKE_ICON = '<svg viewBox="0 0 24 24" style="width:12px;height:12px;stroke:currentColor;fill:none;stroke-width:2" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M6 6l1 14h10l1-14"/></svg>';
  const REDO_ICON = '<svg viewBox="0 0 24 24" style="width:12px;height:12px;stroke:currentColor;fill:none;stroke-width:2" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg>';

  let busy = false;

  nukeBtn?.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    nukeBtn.disabled = true;
    nukeOut.style.color = 'var(--ink-3)';
    nukeBtn.innerHTML = NUKE_ICON + '删掉索引库 .kwey/';
    idxDot.classList.remove('is-off');
    idxDot.classList.add('is-work');
    idxText.textContent = '正在删除索引…';

    const wait = (ms) => new Promise(r => setTimeout(r, reduce ? 40 : ms));

    for (let i = 0; i < STEPS_WORK.length; i++) {
      nukeOut.textContent = STEPS_WORK[i];
      if (i === 1) { idxDot.classList.remove('is-work'); idxDot.classList.add('is-off'); winTitle.textContent = 'D:\\我的知识库 — 索引缺失'; }
      if (i === 2) { idxText.textContent = '索引已删除 · 0 篇可检索'; }
      if (i === 3) { idxDot.classList.remove('is-off'); idxDot.classList.add('is-work'); }
      await wait(520);
    }

    idxDot.classList.remove('is-work');
    idxText.textContent = '索引已重建 · 1,264 篇 · 3,891 条链接';
    winTitle.textContent = 'D:\\我的知识库 — Kwey';
    nukeOut.style.color = 'var(--success)';
    nukeOut.textContent = STEPS_OK[3];
    nukeBtn.innerHTML = REDO_ICON + '再删一次看看';
    nukeBtn.disabled = false;
    busy = false;
  });

  /* ---------------- 4. 演示标签 ---------------- */
  const setDemo = (key) => {
    $$('.wtab').forEach(t => t.setAttribute('aria-selected', String(t.dataset.demo === key)));
    $$('.demo-panel').forEach(p => p.classList.toggle('is-live', p.dataset.panel === key));
  };
  $$('.wtab').forEach(t => t.addEventListener('click', () => setDemo(t.dataset.demo)));

  /* ---------------- 5. 代码标签与复制 ---------------- */
  $$('.snippet__tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      $$('.snippet__tab').forEach(t => t.setAttribute('aria-selected', String(t === tab)));
      $$('.snippet__pane').forEach(p => p.classList.toggle('is-live', p.dataset.pane === tab.dataset.snip));
    });
  });

  $$('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const pane = btn.closest('.snippet__pane');
      const text = pane?.querySelector('.code')?.innerText ?? '';
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = '已复制';
        btn.classList.add('is-done');
      } catch {
        btn.textContent = '复制失败';
      }
      setTimeout(() => {
        btn.textContent = '复制';
        btn.classList.remove('is-done');
      }, 1600);
    });
  });

  /* ---------------- 6. MCP 工具索引 ---------------- */
  const TOOLS = [
    { n: 'kwey.search',           d: '全文 / 混合检索',       r: 'read'  },
    { n: 'kwey.read',             d: '读正文与 frontmatter',  r: 'read'  },
    { n: 'kwey.open',             d: '在界面中打开',          r: 'read'  },
    { n: 'kwey.tree',             d: '目录骨架',              r: 'read'  },
    { n: 'kwey.tags',             d: '标签统计',              r: 'read'  },
    { n: 'kwey.graph.query',      d: '链接图查询',            r: 'read'  },
    { n: 'kwey.views.query',      d: '查询 Bases 视图',       r: 'read'  },
    { n: 'kwey.write',            d: '写入正文',              r: 'write' },
    { n: 'kwey.append',           d: '追加到小节',            r: 'write' },
    { n: 'kwey.organize',         d: '生成 ops 提案',         r: 'write' },
    { n: 'kwey.organize.apply',   d: '确认后落盘',            r: 'write' },
    { n: 'kwey.rename',           d: '改名并重写链接',        r: 'write' },
    { n: 'kwey.move',             d: '移动笔记',              r: 'write' },
    { n: 'kwey.capture',          d: '一句话进收件箱',        r: 'write' },
    { n: 'kwey.diagnose',         d: '知识体检',              r: 'read'  },
    { n: 'kwey.audit',            d: '谁改过什么',            r: 'read'  },
    { n: 'kwey.history.rollback', d: '按时间线回滚',          r: 'admin' },
    { n: 'kwey.trash.purge',      d: '彻底清空回收站',        r: 'admin' }
  ];

  const toolHost = $('#tool-index');
  if (toolHost) {
    toolHost.innerHTML = TOOLS.map(t => `
      <div class="tool-row">
        <span class="tool-row__ico" aria-hidden="true">›</span>
        <span class="tool-row__name">${t.n.replace('kwey.', '<em>kwey.</em>')}<span style="color:var(--ink-3)"> · ${t.d}</span></span>
        <span class="tool-row__role" data-role="${t.r}">${t.r}</span>
      </div>`).join('');
  }

  /* ---------------- 7. 控制台回放 ---------------- */
  const body = $('#console-body');
  const dot  = $('#console-dot');

  // 逐行脚本：[文本, 类名, 停顿 ms]
  const SCRIPT = [
    ['› initialize', 'cline--req', 380],
    ['  {"jsonrpc":"2.0","id":1,"method":"initialize"}', 'cline--dim', 340],
    ['← 200  server: kwey-mcp 0.5.0  tools: 29', 'cline--ok', 520],
    ['', 'cline--gap', 60],
    ['› tools/call  kwey.search', 'cline--req', 420],
    ['  {"name":"kwey.search","arguments":{', 'cline--dim', 180],
    ['    "query":"<span class="cline--str">排课 path:notes</span>","limit":3}}', 'cline--dim', 560],
    ['← 200  {"code":0,"data":{', 'cline--ok', 200],
    ['    "hits":[{"path":"notes/排课规则.md","score":0.812,', 'cline--dim', 140],
    ['            "snippet":"…<span class="cline--str">&lt;mark&gt;排课&lt;/mark&gt;</span>按周循环…"}],', 'cline--dim', 200],
    ['    "total":7,"elapsed_ms":18,"mode":"hybrid"}}', 'cline--dim', 620],
    ['', 'cline--gap', 60],
    ['› tools/call  kwey.organize', 'cline--req', 420],
    ['  {"name":"kwey.organize","arguments":{"path":"inbox/1128.md"}}', 'cline--dim', 600],
    ['← 200  4 ops 待确认 · 0 字节已写入', 'cline--ok', 240],
    ['    move   inbox/1128.md → notes/想法/缓存策略.md', 'cline--dim', 150],
    ['    tag    +项目/kwey  +架构', 'cline--dim', 150],
    ['    link   → [[索引设计]]', 'cline--dim', 600],
    ['', 'cline--gap', 60],
    ['› tools/call  kwey.organize.apply', 'cline--req', 420],
    ['  {"confirm":true,"proposal":"p_7f3a","hash":"9c2e…"}', 'cline--dim', 560],
    ['← 200  applied 4 ops · journal: agent-journal.jsonl', 'cline--ok', 300],
    ['  actor: "my-agent"  · snapshot: auto-committed', 'cline--dim', 700]
  ];

  let lineIdx = 0;
  let paused = false;

  function tick() {
    if (!body) return;
    if (paused) return;

    if (lineIdx >= SCRIPT.length) {
      // 收尾：留一个光标，3 秒后重新开始
      dot.className = 'status-dot is-off';
      setTimeout(() => { body.innerHTML = ''; lineIdx = 0; dot.className = 'status-dot'; tick(); }, 3400);
      return;
    }

    const [text, cls, wait] = SCRIPT[lineIdx++];
    const span = document.createElement('span');
    span.className = `cline ${cls}`;
    span.innerHTML = text || '\u00a0';
    body.appendChild(span);
    body.scrollTop = body.scrollHeight;
    setTimeout(tick, reduce ? 20 : wait);
  }

  if (body) {
    if (reduce) {
      // 降级：一次性铺满，不留动画
      body.innerHTML = SCRIPT.map(([t, c]) => `<span class="cline ${c}">${t || '&nbsp;'}</span>`).join('');
    } else {
      // 进入视口才开始，避免用户还在首屏就播完
      const cio = new IntersectionObserver((es) => {
        if (es.some(e => e.isIntersecting)) { cio.disconnect(); tick(); }
      }, { threshold: 0.3 });
      cio.observe(body);

      // 鼠标移入控制台暂停，移出继续
      body.addEventListener('mouseenter', () => { paused = true; });
      body.addEventListener('mouseleave', () => { paused = false; });
    }
  }

  /* ---------------- 7b. 笔记数据（演示用，与图谱共用同一份） ---------------- */
  const NOTES = {
    plan: {
      crumb: 'notes / 2026 计划.md',
      title: '2026 计划',
      props: [['tags:', '#计划/年度'], ['created:', '2026-01-04'], ['review_due:', '2026-12-08']],
      body: '今年的主线只有一件事：把零散输入变成可复用的结构。具体做法参考 [[卡片笔记法]]，每周复盘挂在 [[深度工作]] 里。<span class="hl">不追求笔记数量，只追求被重新打开的次数。</span>'
    },
    cards: {
      crumb: 'notes / 读书 / 卡片笔记法.md',
      title: '卡片笔记法',
      props: [['tags:', '#读书/方法'], ['created:', '2025-11-19'], ['review_due:', '2026-12-02']],
      body: '一张卡片只写一件事。<span class="hl">写卡片时不用想它属于哪个分类</span>，只要保证它和已有卡片之间存在至少一条能说清的连接；分类是检索的结果，不是录入的前提。'
    },
    deep: {
      crumb: 'notes / 读书 / 深度工作.md',
      title: '深度工作',
      props: [['tags:', '#读书/方法'], ['created:', '2025-12-08'], ['review_due:', '2026-12-15']],
      body: '把注意力当作预算来分配。每天留一段不可打断的时间，<span class="hl">用来做需要连续推理的事</span>；碎片时间只用来处理不需要上下文的任务。'
    },
    milestone: {
      crumb: 'notes / 项目 / kwey 里程碑.md',
      title: 'kwey 里程碑',
      props: [['tags:', '#项目/kwey'], ['status:', 'M2 完成'], ['created:', '2026-02-11']],
      body: 'M1 基础十三项打通，M2 接通 Agent Link：stdio 与 Streamable HTTP 共用一份能力语义，写入前必须给 diff。<span class="hl">下一步是让检索质量可量化</span>。'
    },
    idea: {
      crumb: 'inbox / 1128 一个想法.md',
      title: '1128 一个想法',
      props: [['captured:', 'true'], ['created:', '2026-11-28'], ['tags:', '—']],
      body: '如果一条笔记超过三个月没被任何笔记引用，它大概不是知识，只是存档。<span class="hl">也许该给「沉默的笔记」做一个专门视图。</span>'
    },
    weekly: {
      crumb: 'notes / 周复盘.md',
      title: '周复盘',
      props: [['tags:', '#复盘/周'], ['cadence:', '每周日'], ['created:', '2025-09-07']],
      body: '每周回答三个问题：这周新增了什么结构、哪条旧笔记被重新用上、下周要放弃什么。<span class="hl">重点不是记录做了什么，而是检查结构有没有变好。</span>'
    },
    compile: {
      crumb: 'notes / 项目 / 知识编译.md',
      title: '知识编译',
      props: [['tags:', '#项目/kwey'], ['status:', '实验中'], ['created:', '2026-03-02']],
      body: '向量召回给出候选，模型只负责判断「这两条该不该连」并给出理由，<span class="hl">最后落到 MOC 笔记里要能人工复核</span>。不追求全自动，追求可回滚。'
    },
    silence: {
      crumb: 'notes / 项目 / 沉默的笔记.md',
      title: '沉默的笔记',
      props: [['tags:', '#项目/kwey'], ['status:', '构思'], ['created:', '2026-11-28']],
      body: '按「最后一次被链接的时间」排序，把长期没人引用的笔记单独列出来。<span class="hl">要么给它补上连接，要么承认它只是存档。</span>'
    }
  };

  const elCrumb = $('#demo-crumb');
  const elTitle = $('#demo-title');
  const elProps = $('#demo-props');
  const elBody  = $('#demo-body');

  const renderNote = (key) => {
    const n = NOTES[key];
    if (!n || !elCrumb) return;
    elCrumb.textContent = n.crumb;
    elTitle.textContent = n.title;
    elProps.innerHTML = n.props.map(([k, v]) => {
      const isTag = k === 'tags:' && v.startsWith('#');
      return `<span class="prop"><b>${k}</b> ${isTag ? `<span class="hash">${v}</span>` : v}</span>`;
    }).join('');
    // 正文里的 [[双链]] 还原成可点击的 span，保持与首屏一致的语法观感
    elBody.innerHTML = n.body.replace(/\[\[([^\]]+)\]\]/g, (m, name) => {
      const hit = Object.entries(NOTES).find(([, v]) => v.title === name);
      return hit ? `<span class="wl" data-goto="${hit[0]}">[[${name}]]</span>` : `[[${name}]]`;
    });
    $$('#demo-tree li').forEach((li) => li.classList.toggle('is-open', li.dataset.note === key));
  };

  // 文件树 / 正文双链 → 切笔记
  $('#demo-tree')?.addEventListener('click', (e) => {
    const li = e.target.closest('li[data-note]');
    if (li) renderNote(li.dataset.note);
  });
  elBody?.addEventListener('click', (e) => {
    const wl = e.target.closest('[data-goto]');
    if (wl) renderNote(wl.dataset.goto);
  });

  /* ---------------- 7c. 力导向图谱（真拖拽 + 邻居高亮 + 点击打开） ---------------- */
  const svg = $('#graph-svg');
  const SVGNS = 'http://www.w3.org/2000/svg';

  if (svg) {
    // 与 NOTES 对齐的节点；r 表示关联数量（入度 + 出度越大，点越大）
    const NODES = [
      { id: 'plan',      label: '2026 计划',    x: 240, y: 150, r: 8.5, root: true },
      { id: 'cards',     label: '卡片笔记法',   x: 126, y: 74,  r: 6 },
      { id: 'deep',      label: '深度工作',     x: 360, y: 66,  r: 5.5 },
      { id: 'milestone', label: 'kwey 里程碑', x: 372, y: 186, r: 5.5 },
      { id: 'idea',      label: '一个想法',     x: 150, y: 234, r: 4 },
      { id: 'weekly',    label: '周复盘',       x: 252, y: 262, r: 5 },
      { id: 'compile',   label: '知识编译',     x: 88,   y: 150, r: 5 },
      { id: 'silence',   label: '沉默的笔记',   x: 300, y: 112, r: 4 }
    ];
    const EDGES = [
      ['plan', 'cards'], ['plan', 'deep'], ['plan', 'milestone'], ['plan', 'idea'],
      ['plan', 'weekly'], ['plan', 'silence'],
      ['cards', 'deep'], ['cards', 'compile'],
      ['milestone', 'compile'], ['milestone', 'silence'],
      ['idea', 'silence'], ['weekly', 'deep'], ['weekly', 'idea']
    ];

    // 极坐标初始化：根在中心，其余节点按角度均分到环上。
    // 力导向在环形上只做微调，这样每次打开都是均衡构图，不会随机塌到一角。
    const CX = 240, CY = 150;
    const RING_RX = 122, RING_RY = 76;
    const sat = NODES.filter(n => !n.root);
    sat.forEach((n, i) => {
      const base = -Math.PI / 2 + (i / sat.length) * Math.PI * 2;
      // 轻微错开角度，避免看起来像钟面
      const ang = base + (i % 2 ? 0.14 : -0.09);
      // 椭圆环：画布宽而矮，正圆会把上下两侧的标签顶出边界
      const k = 1 + (i % 3) * 0.06;
      n.x = CX + Math.cos(ang) * RING_RX * k;
      n.y = CY + Math.sin(ang) * RING_RY * k;
      n.ang = ang;
    });
    NODES.forEach((n) => { n.vx = 0; n.vy = 0; n.fx = null; n.fy = null; });

    const byId = Object.fromEntries(NODES.map(n => [n.id, n]));
    const layerE = document.createElementNS(SVGNS, 'g');
    const layerN = document.createElementNS(SVGNS, 'g');
    svg.append(layerE, layerN);

    // 中心光晕：用径向渐变，边缘自然消失，不用半透明实心圆（会显脏）
    const defs = document.createElementNS(SVGNS, 'defs');
    defs.innerHTML =
      '<radialGradient id="gHalo"><stop offset="0%" stop-color="var(--accent)" stop-opacity=".17"/>' +
      '<stop offset="55%" stop-color="var(--accent)" stop-opacity=".07"/>' +
      '<stop offset="100%" stop-color="var(--accent)" stop-opacity="0"/></radialGradient>';
    svg.insertBefore(defs, layerE);

    const halo = document.createElementNS(SVGNS, 'circle');
    halo.setAttribute('class', 'g-halo');
    halo.setAttribute('fill', 'url(#gHalo)');
    halo.setAttribute('r', 96);
    layerE.appendChild(halo);

    const edgeEls = EDGES.map(([a, b]) => {
      const l = document.createElementNS(SVGNS, 'line');
      l.setAttribute('class', 'g-edge');
      l.dataset.a = a; l.dataset.b = b;
      layerE.appendChild(l);
      return l;
    });

    const nodeEls = NODES.map((n) => {
      const g = document.createElementNS(SVGNS, 'g');
      g.setAttribute('class', 'g-node');
      g.setAttribute('tabindex', '0');
      g.setAttribute('role', 'button');
      g.setAttribute('aria-label', `打开笔记：${n.label}`);
      if (n.root) g.dataset.root = '1';
      g.dataset.id = n.id;

      // 透明命中区：圆点只有 4~9px，直接点太考验精确度。
      // 用一个大圆包住「圆点 + 标签」，让整块区域都能悬停和点击。
      const hit = document.createElementNS(SVGNS, 'circle');
      hit.setAttribute('class', 'g-hit');
      hit.setAttribute('r', String(n.r + 17));

      const c = document.createElementNS(SVGNS, 'circle');
      c.setAttribute('r', n.r);

      const t = document.createElementNS(SVGNS, 'text');
      t.textContent = n.label;

      if (n.root) {
        // 根节点在正中心，没有方向可言：标签直接压在圆点下方
        t.setAttribute('text-anchor', 'middle');
        t.setAttribute('x', '0');
        t.setAttribute('y', String(n.r + 13));
      } else {
        // 卫星节点：标签沿「中心 → 节点」方向继续往外推，避开连线
        const dx = n.x - CX, dy = n.y - CY;
        const dist = Math.hypot(dx, dy) || 1;
        const ux = dx / dist, uy = dy / dist;
        const off = n.r + 10;
        // 偏左的右对齐、偏右的左对齐，文字不会伸回圆心
        t.setAttribute('text-anchor', ux < -0.35 ? 'end' : ux > 0.35 ? 'start' : 'middle');
        t.setAttribute('x', (ux * off).toFixed(1));
        t.setAttribute('y', (uy * off + 3.2).toFixed(1));
      }

      g.append(hit, c, t);
      layerN.appendChild(g);
      return g;
    });

    const W = 480, H = 300, PAD = 34;
    const clampX = (v) => Math.min(W - PAD - 24, Math.max(PAD + 24, v));
    const clampY = (v) => Math.min(H - PAD, Math.max(PAD, v));

    // 布局力：椭圆约束（把卫星压在环上）+ 切向斥力（让它们在环上均分）
    function step() {
      // --- 切向斥力：只沿环推，不改变半径，避免节点挤成一团 ---
      for (let i = 0; i < sat.length; i++) {
        for (let j = i + 1; j < sat.length; j++) {
          const a = sat[i], b = sat[j];
          const dx = a.x - b.x, dy = a.y - b.y;
          const d2 = dx * dx + dy * dy || 0.01;
          const d = Math.sqrt(d2);
          const minGap = 62;
          if (d >= minGap) continue;
          const push = (minGap - d) * 0.055;
          const ux = dx / d, uy = dy / d;
          a.vx += ux * push; a.vy += uy * push;
          b.vx -= ux * push; b.vy -= uy * push;
        }
      }

      // --- 椭圆约束：先归一化到单位圆，再按椭圆半径缩放后回拉 ---
      sat.forEach((n) => {
        const dx = n.x - CX, dy = n.y - CY;
        // 把坐标折算到「单位椭圆」空间判断偏差
        const ux = dx / RING_RX, uy = dy / RING_RY;
        const rd = Math.hypot(ux, uy) || 0.001;
        const f = (1 - rd) * 0.11;
        // 回拉方向取椭圆法向的近似（按半径缩放后的方向）
        n.vx += (ux / rd) * RING_RX * f * 0.08;
        n.vy += (uy / rd) * RING_RY * f * 0.08;
      });

      EDGES.forEach(([ai, bi]) => {
        const a = byId[ai], b = byId[bi];
        if (a.root || b.root) return;            // 根与卫星之间不再额外拉扯
        if (a.fx !== null || b.fx !== null) return;
        const va = { x: -Math.sin(a.ang), y: Math.cos(a.ang) };
        const vb = { x: -Math.sin(b.ang), y: Math.cos(b.ang) };
        // 判断两者的角度差，方向上互相靠近一点点
        const dx = b.x - a.x, dy = b.y - a.y;
        const ta = dx * va.x + dy * va.y;
        const tb = dx * vb.x + dy * vb.y;
        const k = 0.004;
        a.vx += va.x * ta * k; a.vy += va.y * ta * k;
        b.vx += vb.x * tb * k; b.vy += vb.y * tb * k;
      });

      NODES.forEach((n) => {
        if (n.fx !== null) { n.x = n.fx; n.y = n.fy; n.vx = 0; n.vy = 0; return; }
        if (n.root) {
          // 根节点始终回到画布中心
          n.vx += (CX - n.x) * 0.12;
          n.vy += (CY - n.y) * 0.12;
        }
        n.vx *= 0.72; n.vy *= 0.72;
        n.x = clampX(n.x + n.vx);
        n.y = clampY(n.y + n.vy);
      });
    }

    function paint() {
      edgeEls.forEach((l) => {
        const a = byId[l.dataset.a], b = byId[l.dataset.b];
        l.setAttribute('x1', a.x.toFixed(1)); l.setAttribute('y1', a.y.toFixed(1));
        l.setAttribute('x2', b.x.toFixed(1)); l.setAttribute('y2', b.y.toFixed(1));
      });
      nodeEls.forEach((g) => {
        const n = byId[g.dataset.id];
        g.setAttribute('transform', `translate(${n.x.toFixed(1)} ${n.y.toFixed(1)})`);

        // 拖动后节点相对中心的方向变了，标签要跟着换边，避免又压回连线上
        const t = g.querySelector('text');
        if (!t || n.root) return;
        const dx = n.x - CX, dy = n.y - CY;
        const dist = Math.hypot(dx, dy) || 1;
        const ux = dx / dist, uy = dy / dist;
        const off = n.r + 10;
        t.setAttribute('text-anchor', ux < -0.35 ? 'end' : ux > 0.35 ? 'start' : 'middle');
        t.setAttribute('x', (ux * off).toFixed(1));
        t.setAttribute('y', (uy * off + 3.2).toFixed(1));
      });
      // 光晕跟随根节点，拖动时不会留在原地
      const root = NODES.find(n => n.root);
      halo.setAttribute('cx', root.x.toFixed(1));
      halo.setAttribute('cy', root.y.toFixed(1));
    }

    /* 一次性算到收敛，然后静止。
       之前用 requestAnimationFrame 逐帧收敛，节点会缓慢漂移几十秒 ——
       鼠标想悬停都追不上，而且白白占 CPU。这里改成同步求解。 */
    let raf = 0;
    function settle(iters) {
      for (let i = 0; i < iters; i++) step();
      paint();
    }

    // 拖拽中才需要逐帧跟随
    function liveLoop() {
      if (raf) return;
      const run = () => {
        step(); paint();
        raf = requestAnimationFrame(run);
      };
      raf = requestAnimationFrame(run);
    }
    function stopLoop() {
      if (raf) { cancelAnimationFrame(raf); raf = 0; }
      settle(120);   // 松手后再收敛一次，落位稳定
    }

    /* --- 悬停高亮邻居 --- */
    const neighborsOf = (id) => {
      const set = new Set([id]);
      EDGES.forEach(([a, b]) => { if (a === id) set.add(b); if (b === id) set.add(a); });
      return set;
    };

    const setFocus = (id) => {
      if (!id) {
        nodeEls.forEach(g => g.classList.remove('is-near', 'is-dim'));
        edgeEls.forEach(l => l.classList.remove('is-hot'));
        return;
      }
      const near = neighborsOf(id);
      nodeEls.forEach((g) => {
        g.classList.toggle('is-near', near.has(g.dataset.id) && g.dataset.id !== id);
        g.classList.toggle('is-dim', !near.has(g.dataset.id));
      });
      edgeEls.forEach((l) => {
        l.classList.toggle('is-hot', l.dataset.a === id || l.dataset.b === id);
      });
    };

    /* --- 拖拽 --- */
    let drag = null;

    const toSvg = (evt) => {
      const r = svg.getBoundingClientRect();
      const x = ((evt.clientX - r.left) / r.width) * W;
      const y = ((evt.clientY - r.top) / r.height) * H;
      return { x, y };
    };

    nodeEls.forEach((g) => {
      const n = byId[g.dataset.id];

      g.addEventListener('pointerenter', () => setFocus(n.id));
      g.addEventListener('pointerleave', () => { if (!drag) setFocus(null); });

      g.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          setDemo('note');
          renderNote(n.id);
        }
      });

      g.addEventListener('click', (e) => {
        // 拖动结束的那次 click 不当作点击
        if (g.dataset.dragged === '1') { g.dataset.dragged = '0'; return; }
        e.stopPropagation();
        setDemo('note');
        renderNote(n.id);
      });

      g.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        g.setPointerCapture(e.pointerId);
        drag = { id: n.id, moved: false };
        svg.classList.add('is-dragging');
        const p = toSvg(e);
        n.fx = p.x; n.fy = p.y;
        liveLoop();
      });

      g.addEventListener('pointermove', (e) => {
        if (!drag || drag.id !== n.id) return;
        const p = toSvg(e);
        n.fx = clampX(p.x); n.fy = clampY(p.y);
        drag.moved = true;
        paint();
      });

      const release = (e) => {
        if (!drag || drag.id !== n.id) return;
        g.dataset.dragged = drag.moved ? '1' : '0';
        n.fx = null; n.fy = null;
        drag = null;
        svg.classList.remove('is-dragging');
        stopLoop();
      };
      g.addEventListener('pointerup', release);
      g.addEventListener('pointercancel', release);
    });

    // 点击空白处取消高亮
    svg.addEventListener('click', () => setFocus(null));

    // 首次铺面：先同步收敛，页面一出现就是稳定构图
    settle(320);

    // 主题切换后重绘一次：文字描边用的是 var(--paper)，换主题要刷新计算样式
    const themeBtn = $('#theme-toggle');
    themeBtn?.addEventListener('click', () => requestAnimationFrame(() => paint()));
  }

  /* ---------------- 8. 命令面板 ---------------- */
  const palette = $('#palette');
  const input   = $('#palette-input');
  const list    = $('#palette-list');

  const COMMANDS = [
    { label: '三条硬约束',        kind: '章节', target: '#axioms',   hint: '01' },
    { label: 'Agent 接口与工具',  kind: '章节', target: '#agent',    hint: '02' },
    { label: '功能清单',          kind: '章节', target: '#features', hint: '03' },
    { label: '视觉体系与双主题',  kind: '章节', target: '#craft',    hint: '04' },
    { label: '下载与运行方式',    kind: '章节', target: '#start',    hint: '05' },
    { label: '切换明暗主题',      kind: '动作', action: 'theme',     hint: 'T' },
    { label: '删掉索引试试看',    kind: '动作', action: 'nuke',      hint: 'X' },
    { label: '看 MCP 请求回放',   kind: '动作', action: 'replay',    hint: 'R' }
  ];

  let filtered = [...COMMANDS];
  let cursor = 0;

  const render = () => {
    list.innerHTML = filtered.length
      ? filtered.map((c, i) => `
        <li class="palette__item" role="option" aria-selected="${i === cursor}" data-i="${i}">
          <span class="palette__item__kind">${c.kind}</span>
          <span class="palette__item__label">${c.label}</span>
          <span class="palette__item__hint">${c.hint}</span>
        </li>`).join('')
      : '<li class="palette__empty">没有匹配项，换个词试试</li>';
  };

  const openPalette = () => {
    palette.classList.add('is-open');
    input.value = '';
    filtered = [...COMMANDS];
    cursor = 0;
    render();
    setTimeout(() => input.focus(), 40);
  };

  const closePalette = () => {
    palette.classList.remove('is-open');
    input.blur();
  };

  const run = (cmd) => {
    if (!cmd) return;
    closePalette();
    if (cmd.target) {
      document.querySelector(cmd.target)?.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
      return;
    }
    if (cmd.action === 'theme') $('#theme-toggle')?.click();
    if (cmd.action === 'nuke')  { $('#nuke-btn')?.click(); document.querySelector('.hero')?.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
    if (cmd.action === 'replay') {
      document.querySelector('#agent')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      if (body && !reduce) { body.innerHTML = ''; lineIdx = 0; paused = false; tick(); }
    }
  };

  $('#open-palette')?.addEventListener('click', openPalette);

  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA)$/.test(document.activeElement?.tagName || '');
    const combo = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k';

    if (combo) { e.preventDefault(); palette.classList.contains('is-open') ? closePalette() : openPalette(); return; }
    if (e.key === '/' && !typing && !palette.classList.contains('is-open')) { e.preventDefault(); openPalette(); return; }

    if (!palette.classList.contains('is-open')) return;

    if (e.key === 'Escape') { e.preventDefault(); closePalette(); }
    if (e.key === 'ArrowDown') { e.preventDefault(); cursor = Math.min(cursor + 1, filtered.length - 1); render(); }
    if (e.key === 'ArrowUp')   { e.preventDefault(); cursor = Math.max(cursor - 1, 0); render(); }
    if (e.key === 'Enter')     { e.preventDefault(); run(filtered[cursor]); }
  });

  input?.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    filtered = q ? COMMANDS.filter(c => c.label.toLowerCase().includes(q) || c.kind.includes(q)) : [...COMMANDS];
    cursor = 0;
    render();
  });

  list?.addEventListener('click', (e) => {
    const li = e.target.closest('.palette__item');
    if (li) run(filtered[Number(li.dataset.i)]);
  });

  palette?.addEventListener('click', (e) => { if (e.target === palette) closePalette(); });

  /* ---------------- 9. 当前章节高亮 ---------------- */
  const navLinks = $$('.masthead__link');
  const sections = navLinks
    .map(a => document.querySelector(a.getAttribute('href')))
    .filter(Boolean);

  if (sections.length && 'IntersectionObserver' in window) {
    const sio = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (!en.isIntersecting) return;
        navLinks.forEach(a => a.classList.toggle('is-current', a.getAttribute('href') === `#${en.target.id}`));
      });
    }, { rootMargin: '-45% 0px -45% 0px' });
    sections.forEach(s => sio.observe(s));
  }

  /* ---------------- 10. 跑马灯：复制一份实现无缝循环 ---------------- */
  const track = $('#rail-track');
  if (track && !reduce) {
    track.innerHTML += track.innerHTML;
  }

})();
