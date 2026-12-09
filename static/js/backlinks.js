/* 反向链接 + 未链接提及面板（含一键转双链，P0-4）。
 *
 * 视觉基线：行式列表（左侧 2px 指示条），条目 = 标题 / 上下文片段 / 来源路径 / 动作。
 * 「忽略」只在本次会话内隐藏该条未链接提及，不写库、不调接口。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { escapeHtml, toast, $, $all } from './utils.js';

const ICON_FILE = '<svg class="icon" aria-hidden="true"><use href="#i-file"/></svg>';
const ICON_LINK = '<svg class="icon" aria-hidden="true"><use href="#i-link"/></svg>';

/** 本次会话内被忽略的未链接提及（path + 行号 + 标题）。 */
const ignoredMentions = new Set();

function mentionKey(m) {
  return `${m.path || ''}#${m.line || 0}#${m.title || ''}`;
}

/** 服务端 snippet 已做 HTML 转义，这里解码回纯文本再重新转义，避免双重转义。 */
function decodeEntities(html) {
  const text = String(html == null ? '' : html);
  if (!text || text.indexOf('&') === -1) return text;
  const box = document.createElement('textarea');
  box.innerHTML = text;
  return box.value;
}

function emptyState(container, text, { error = false, hint = '' } = {}) {
  container.textContent = '';
  const el = document.createElement('div');
  el.className = `panel-empty${error ? ' panel-empty--error' : ''}`;
  el.textContent = text;
  if (hint) {
    const tip = document.createElement('div');
    tip.className = 'panel-empty__hint';
    tip.textContent = hint;
    el.appendChild(tip);
  }
  container.appendChild(el);
}

/** 分组标题右侧的数量徽标（不新增/不改已有 id/class）。 */
function setGroupCounts(backlinkCount, mentionCount) {
  const headers = $all('#panel-backlinks .sidebar__header');
  const counts = [backlinkCount, mentionCount];
  headers.forEach((header, i) => {
    if (!header || counts[i] == null) return;
    let badge = header.querySelector('.panel-group__count');
    if (!badge) {
      badge = document.createElement('span');
      badge.className = 'panel-group__count';
      const title = header.querySelector('span');
      if (title && title.parentNode === header) title.insertAdjacentElement('afterend', badge);
      else header.appendChild(badge);
    }
    badge.textContent = String(counts[i]);
    badge.title = `${counts[i]} 条`;
  });
}

/** 条目骨架：标题 / 片段 / 来源路径 + 可选动作。返回条目元素。 */
function buildItem({ title, snippet, path, actions, className = '', interactive = true }) {
  const el = document.createElement('div');
  el.className = `backlink-item${className ? ` ${className}` : ''}`;
  if (interactive) {
    el.tabIndex = 0;
    el.setAttribute('role', 'button');
  }

  const head = document.createElement('div');
  head.className = 'backlink-item__title';
  head.textContent = title || path || '未命名';
  el.appendChild(head);

  const text = decodeEntities(snippet);
  if (text) {
    const snippetEl = document.createElement('div');
    snippetEl.className = 'backlink-item__snippet';
    // 服务端只做 html.escape，没有 <mark> 等标签；按纯文本渲染即可
    snippetEl.textContent = text;
    el.appendChild(snippetEl);
  }

  if (path) {
    const meta = document.createElement('div');
    meta.className = 'backlink-item__meta';
    meta.title = path;
    meta.innerHTML = ICON_FILE;
    const pathText = document.createElement('span');
    pathText.textContent = path;
    meta.appendChild(pathText);
    el.appendChild(meta);
  }

  if (actions && actions.length) {
    const bar = document.createElement('div');
    bar.className = 'backlink-item__actions';
    for (const action of actions) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `btn btn--mini ${action.className || ''}`.trim();
      btn.title = action.title || action.label;
      btn.innerHTML = `${action.icon || ''}<span>${escapeHtml(action.label)}</span>`;
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        action.onClick(e);
      });
      bar.appendChild(btn);
    }
    el.appendChild(bar);
  }

  return el;
}

/** 刷新当前笔记的反链/未链接提及。path 为 null 时清空。 */
export async function refreshBacklinks(path) {
  const blBox = $('#backlinks');
  const ulBox = $('#unlinked');
  if (!blBox || !ulBox) return;
  if (!path) {
    emptyState(blBox, '未打开笔记', { hint: '在中间区打开一篇笔记后，这里会列出所有指向它的链接。' });
    emptyState(ulBox, '未打开笔记');
    setGroupCounts(0, 0);
    return;
  }

  // 反向链接
  try {
    const data = await api.get('/api/graph/backlinks', { path });
    const items = Array.isArray(data.backlinks) ? data.backlinks : [];
    blBox.textContent = '';
    setGroupCounts(items.length, null);
    if (!items.length) {
      emptyState(blBox, '暂无反向链接', { hint: '在其它笔记里写 [[本篇标题]]，就会出现在这里。' });
    }
    for (const item of items) {
      const el = buildItem({
        title: item.title,
        snippet: item.snippet,
        path: item.path,
      });
      el.addEventListener('click', () => emit('open-note', item.path));
      el.addEventListener('keydown', (e) => {
        if (e.target.closest('button')) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          emit('open-note', item.path);
        }
      });
      blBox.appendChild(el);
    }
  } catch (err) {
    emptyState(blBox, err.message || '反向链接读取失败', { error: true });
    setGroupCounts(0, null);
  }

  // 未链接提及
  try {
    const data = await api.get('/api/graph/unlinked', { path });
    const mentions = (Array.isArray(data.mentions) ? data.mentions : [])
      .filter((m) => !ignoredMentions.has(mentionKey(m)));
    ulBox.textContent = '';
    setGroupCounts(null, mentions.length);
    if (!mentions.length) {
      emptyState(ulBox, '暂无未链接提及', { hint: '正文里提到本篇标题、但还没写成 [[双链]] 的地方会列在这里。' });
    }
    for (const m of mentions) {
      const el = buildItem({
        title: m.title,
        snippet: m.snippet,
        path: m.path,
        className: 'backlink-item--mention',
        interactive: false,
        actions: [
          {
            label: '转为双链',
            icon: ICON_LINK,
            className: 'linkify-btn',
            title: `在《${m.title}》中把提及处改成 [[双链]]`,
            onClick: async () => {
              try {
                await api.post('/api/graph/linkify', { path: m.path, mention_path: path, line: m.line || null });
                toast(`已在《${m.title}》中创建双链`, 'success');
                emit('note-updated', { path: m.path });
                refreshBacklinks(path);
              } catch (err) { reportError(err); }
            },
          },
          {
            label: '忽略',
            className: 'ignore-btn',
            title: '本次会话内不再提示这条提及',
            onClick: () => {
              ignoredMentions.add(mentionKey(m));
              el.remove();
              const left = ulBox.querySelectorAll('.backlink-item').length;
              setGroupCounts(null, left);
              if (!left) {
                emptyState(ulBox, '暂无未链接提及', {
                  hint: '正文里提到本篇标题、但还没写成 [[双链]] 的地方会列在这里。',
                });
              }
              toast('已忽略该提及', 'info', 1600);
            },
          },
        ],
      });
      el.addEventListener('click', () => emit('open-note', m.path));
      ulBox.appendChild(el);
    }
  } catch (err) {
    emptyState(ulBox, err.message || '未链接提及读取失败', { error: true });
    setGroupCounts(null, 0);
  }
}
