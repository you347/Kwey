/* 面板标签栏的溢出菜单：放不下的标签收进末尾的「更多」按钮（用于 #left-tabs 与 #right-tabs）。
 *
 * 标签按钮本身留在原位，只是被隐藏：其它模块（如 review.js）持有这些按钮的引用并绑定了事件，
 * 菜单里的条目被选中时把点击转交给原按钮。窗口变宽、字号变化或标签增减时自动重新分配。
 * 菜单可键盘操作：Enter / ↓ 打开，↑↓ 选择，Esc 关闭并把焦点还给「更多」，Tab 或点击外部关闭。 */

const OVERFLOW_CLASS = 'panel-tabs--overflow';
const MEASURE_CLASS = 'panel-tabs--measure';
const MORE_CLASS = 'panel-tabs__more';
const MENU_CLASS = 'tab-overflow-menu';
const SVG_NS = 'http://www.w3.org/2000/svg';

let menuSeq = 0;

/** 给一个标签栏装上溢出菜单；重复调用无效果。 */
export function initTabOverflow(bar) {
  if (!bar || bar.dataset.overflow === '1') return;
  bar.dataset.overflow = '1';

  const more = document.createElement('button');
  more.type = 'button';
  more.className = MORE_CLASS;
  more.hidden = true;
  more.title = '更多面板';
  more.setAttribute('aria-haspopup', 'menu');
  more.setAttribute('aria-expanded', 'false');
  const icon = document.createElementNS(SVG_NS, 'svg');
  icon.setAttribute('class', 'icon');
  icon.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', '#i-chevron');
  icon.appendChild(use);
  const moreLabel = document.createElement('span');
  moreLabel.textContent = '更多';
  more.append(icon, moreLabel);
  bar.appendChild(more);

  const menu = document.createElement('div');
  menu.className = MENU_CLASS;
  menu.id = `tab-overflow-menu-${++menuSeq}`;
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', '更多面板');
  menu.hidden = true;
  more.setAttribute('aria-controls', menu.id);
  document.body.appendChild(menu);

  let hiddenTabs = [];
  let scheduled = false;

  const tabButtons = () => Array.from(bar.children)
    .filter((el) => el.tagName === 'BUTTON' && el.dataset.panel);
  const labelText = (btn) => (btn.textContent || '').trim() || btn.dataset.panel;

  /* ------------------------------------------------------------------ 分配 */

  /** 读取各标签的自然宽度与「更多」按钮的宽度：先全部显示并取消拉伸，同步读完再恢复，中间不会绘制。 */
  function measure() {
    const tabs = tabButtons();
    tabs.forEach((btn) => { btn.hidden = false; });
    more.hidden = true;
    bar.classList.add(MEASURE_CLASS);
    const widths = tabs.map((btn) => btn.getBoundingClientRect().width);
    const style = getComputedStyle(bar);
    const gap = parseFloat(style.columnGap) || 0;
    bar.classList.remove(MEASURE_CLASS);
    more.hidden = false;
    const moreWidth = more.getBoundingClientRect().width;
    more.hidden = true;
    const available = bar.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    return { tabs, widths, gap, moreWidth, available };
  }

  /** 当前激活的标签是否被收进了菜单：是的话让「更多」按钮显示激活状态。 */
  function syncMoreState() {
    const active = hiddenTabs.find((btn) => btn.classList.contains('panel-tab--active'));
    more.classList.toggle(`${MORE_CLASS}--active`, !!active);
    more.setAttribute('aria-label', active ? `更多面板（当前：${labelText(active)}）` : '更多面板');
  }

  function sync() {
    scheduled = false;
    if (!menu.hidden) closeMenu(false);
    const { tabs, widths, gap, moreWidth, available } = measure();
    if (!tabs.length) {
      bar.classList.remove(OVERFLOW_CLASS);
      more.hidden = true;
      return;
    }
    const used = (n) => widths.slice(0, n).reduce((sum, w) => sum + w, 0) + gap * Math.max(0, n - 1);
    if (used(tabs.length) <= available + 0.5) {
      // 全部放得下：恢复标签栏原有的排布（右栏标签继续等分拉伸）
      bar.classList.remove(OVERFLOW_CLASS);
      tabs.forEach((btn) => { btn.hidden = false; });
      more.hidden = true;
    } else {
      // 至少留一个标签；放不下的收进菜单
      let n = 1;
      while (n < tabs.length && used(n + 1) + gap + moreWidth <= available + 0.5) n += 1;
      bar.classList.add(OVERFLOW_CLASS);
      hiddenTabs = tabs.slice(n);
      tabs.forEach((btn, i) => { btn.hidden = i >= n; });
      more.hidden = false;
      syncMoreState();
    }
    // 收进菜单后标签栏不再滚动，清掉 shell.js 按滚动位置留下的边缘渐隐（否则会淡出「更多」按钮）
    if (bar.scrollWidth - bar.clientWidth <= 1) bar.classList.remove('panel-tabs--fade-start', 'panel-tabs--fade-end');
  }

  function schedule() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => { if (bar.isConnected) sync(); });
  }

  /* 栏宽变化（拖拽分隔条、折叠、窗口缩放） */
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(schedule).observe(bar);
  /* 标签增减（review.js 会动态插入「复习」）与激活态变化 */
  new MutationObserver((records) => {
    const relevant = records.some((r) => r.type === 'childList'
      || (r.target !== bar && r.target !== more));
    if (relevant) schedule();
  }).observe(bar, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
  /* 字体加载完成、设置页拖动字号滑块：标签宽度变了而栏宽没变，尺寸观察器不会触发 */
  if (document.fonts) {
    document.fonts.ready.then(schedule).catch(() => {});
    document.fonts.addEventListener('loadingdone', schedule);
  }
  document.addEventListener('input', (e) => {
    if (e.target && e.target.type === 'range') schedule();
  });

  /* ------------------------------------------------------------------ 菜单 */

  function renderMenu() {
    menu.textContent = '';
    for (const btn of hiddenTabs) {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = `${MENU_CLASS}__item`;
      item.setAttribute('role', 'menuitemradio');
      item.setAttribute('aria-checked', String(btn.classList.contains('panel-tab--active')));
      const ribbonIcon = document.querySelector(`#ribbon .ribbon__btn[data-panel="${CSS.escape(btn.dataset.panel)}"] .icon`);
      if (ribbonIcon) item.appendChild(ribbonIcon.cloneNode(true));
      const text = document.createElement('span');
      text.className = `${MENU_CLASS}__label`;
      text.textContent = labelText(btn);
      item.appendChild(text);
      item.addEventListener('click', () => { closeMenu(false); btn.click(); });
      menu.appendChild(item);
    }
  }

  /** 与「更多」按钮右对齐；下方放不下时翻到上方；始终留在窗口内。 */
  function positionMenu() {
    const rect = more.getBoundingClientRect();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    const pad = 8;
    const left = Math.max(pad, Math.min(rect.right - width, window.innerWidth - width - pad));
    let top = rect.bottom + 4;
    if (top + height > window.innerHeight - pad) top = Math.max(pad, rect.top - height - 4);
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  }

  function openMenu() {
    renderMenu();
    menu.hidden = false;
    more.setAttribute('aria-expanded', 'true');
    positionMenu();
    requestAnimationFrame(() => menu.classList.add('is-open'));
    const first = menu.querySelector('[aria-checked="true"]') || menu.querySelector(`.${MENU_CLASS}__item`);
    if (first) first.focus();
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('focusin', onFocusMove, true);
  }

  function closeMenu(restoreFocus = true) {
    if (menu.hidden) return;
    menu.hidden = true;
    menu.classList.remove('is-open');
    more.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', onPointerDown, true);
    document.removeEventListener('focusin', onFocusMove, true);
    if (restoreFocus) more.focus();
  }

  function onPointerDown(e) {
    if (menu.contains(e.target) || more.contains(e.target)) return;
    closeMenu(false);
  }

  /** 焦点离开菜单与「更多」按钮（例如按 Tab 走远）时关闭，不把焦点抢回来。 */
  function onFocusMove(e) {
    if (menu.contains(e.target) || more.contains(e.target)) return;
    closeMenu(false);
  }

  more.addEventListener('click', () => { if (menu.hidden) openMenu(); else closeMenu(); });
  more.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowDown') return;
    e.preventDefault();
    if (menu.hidden) openMenu();
  });
  menu.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); return; }
    if (e.key === 'Tab') { closeMenu(false); return; }
    const items = Array.from(menu.querySelectorAll(`.${MENU_CLASS}__item`));
    if (!items.length) return;
    const idx = items.indexOf(document.activeElement);
    let next = null;
    if (e.key === 'ArrowDown') next = items[(idx + 1) % items.length];
    else if (e.key === 'ArrowUp') next = items[(idx - 1 + items.length) % items.length];
    else if (e.key === 'Home') next = items[0];
    else if (e.key === 'End') next = items[items.length - 1];
    if (!next) return;
    e.preventDefault();
    next.focus();
  });

  sync();
}
