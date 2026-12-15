/* 实时预览：把编辑器当前正文（含未落盘内容）交给后端渲染，
 * wikilink/嵌入/标签渲染与点击跳转（P0-3）。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { escapeHtml, confirmDialog, copyText, $ } from './utils.js';

/** 嵌入最大嵌套层级；与服务端 app/api/routes_notes.py 的 MAX_EMBED_DEPTH 一致。 */
const MAX_EMBED_DEPTH = 3;

/** 代码块复制成功后，对勾保持的时间 */
const COPY_RESET_MS = 1500;

/** 折叠空白后的标题文本：一级标题里的软换行、行内格式不影响比较。 */
function normTitle(text) {
  return String(text || '').replace(/\s+/g, ' ').trim();
}

/**
 * 新建笔记会自动写入「# 文件名」骨架，预览里正文第一行就与页面上方的笔记标题重复。
 * 只在「正文的第一块是与笔记标题完全相同的一级标题」时把它标记为 kwey-title-dup（由样式隐藏显示）；
 * 源码保持不动。标题取页面上显示的那一个（frontmatter 的 title，缺省为文件名），
 * 页面上还没有标题时退回按路径取文件名。
 */
function markDuplicateTitle(root, path) {
  const first = root.firstElementChild;
  if (!first || first.tagName !== 'H1') return;
  const text = normTitle(first.textContent);
  if (!text) return;
  const shown = normTitle(document.querySelector('#note-title')?.textContent);
  const fromPath = String(path || '').split('/').pop().replace(/\.(md|markdown)$/i, '');
  const title = shown || normTitle(fromPath);
  if (title && text === title) first.classList.add('kwey-title-dup');
}

/**
 * 代码块外壳：左上角显示语言（识别不出时不显示），右上角是复制按钮。
 * 点击后图标换成对勾，约 1.5 秒恢复。全部用 createElement / textContent 构建，不拼接 HTML。
 */
function decorateCodeBlocks(root) {
  root.querySelectorAll('pre').forEach((pre) => {
    if (pre.parentElement?.classList.contains('kwey-code')) return;
    const code = pre.querySelector('code');
    const langMatch = /(?:^|\s)language-([\w-]+)/.exec((code && code.className) || '');

    const shell = document.createElement('div');
    shell.className = 'kwey-code';
    pre.parentNode.insertBefore(shell, pre);
    shell.appendChild(pre);

    const bar = document.createElement('div');
    bar.className = 'kwey-code__bar';
    if (langMatch) {
      const lang = document.createElement('span');
      lang.className = 'kwey-code__lang';
      lang.textContent = langMatch[1].toLowerCase();
      bar.appendChild(lang);
    }

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'kwey-code__copy';
    btn.title = '复制代码';
    btn.setAttribute('aria-label', '复制代码');

    const clip = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    clip.setAttribute('class', 'icon kwey-code__clip');
    clip.setAttribute('viewBox', '0 0 24 24');
    clip.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-copy');
    clip.appendChild(use);

    const check = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    check.setAttribute('class', 'icon kwey-code__check');
    check.setAttribute('viewBox', '0 0 24 24');
    check.setAttribute('aria-hidden', 'true');
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.setAttribute('d', 'M5 12.5l4.5 4.5L19 7.5');
    check.appendChild(path);

    btn.appendChild(clip);
    btn.appendChild(check);
    bar.appendChild(btn);
    shell.insertBefore(bar, pre);

    let timer = null;
    btn.addEventListener('click', async () => {
      // 代码块的文本末尾自带一个换行；复制时去掉它，粘贴后不会多出一个空行
      const ok = await copyText(String((code || pre).textContent).replace(/\n$/, ''));
      clearTimeout(timer);
      btn.classList.toggle('is-copied', ok);
      btn.title = ok ? '已复制' : '复制失败：剪贴板不可用';
      btn.setAttribute('aria-label', btn.title);
      if (ok) {
        timer = setTimeout(() => {
          btn.classList.remove('is-copied');
          btn.title = '复制代码';
          btn.setAttribute('aria-label', '复制代码');
        }, COPY_RESET_MS);
      }
    });
  });
}

function pane() { return $('#editor-preview'); }

/**
 * 渲染预览。
 * @param {string} path 笔记路径
 * @param {string} [content] 编辑器当前正文；传入则用 POST 实时渲染，缺省回退读盘
 */
export async function renderPreview(path, content) {
  const el = pane();
  if (!el) return;
  try {
    const data = content === undefined
      ? await api.get('/api/note/render', { path })
      : await api.post('/api/note/render', { path, content });
    el.innerHTML = data.html;
    markDuplicateTitle(el, path);
    decorateCodeBlocks(el);
    bindInteractions(el, { visited: new Set([path]), depth: 0, source: path });
  } catch (err) {
    el.innerHTML = `<div class="preview-error">${escapeHtml(err.message)}</div>`;
  }
}

export function clearPreview() {
  const el = pane();
  if (el) el.innerHTML = '';
}

/** 非递归占位（循环/超深）：沿用 embed 容器 class，纯文本避免注入。 */
function showEmbedNotice(el, text) {
  el.textContent = text;
  el.classList.add('kwey-embed--missing');
}

/**
 * 绑定交互。
 * @param {HTMLElement} root 渲染根节点
 * @param {{visited?: Set<string>, depth?: number, source?: string}} [ctx]
 *        visited 为当前分支的祖先路径（防止 A→B→A 无限递归）；
 *        depth 为当前笔记的嵌入层级（根笔记 0）；source 为当前源笔记路径。
 */
function bindInteractions(root, ctx = {}) {
  const visited = ctx.visited || new Set();
  const depth = ctx.depth || 0;
  const source = ctx.source || '';

  // wikilink 点击跳转；断链提示创建（P0-3）
  root.querySelectorAll('.kwey-wikilink').forEach((a) => {
    a.addEventListener('click', async (ev) => {
      ev.preventDefault();
      const target = a.dataset.target;
      if (!target) return;
      try {
        const resolved = await api.get('/api/note/resolve', { target, source: source || undefined });
        if (resolved.exists) {
          emit('open-note', resolved.path);
        } else if (await confirmDialog(`笔记「${target}」不存在，现在创建吗？`, { title: '创建笔记', confirmText: '创建' })) {
          // 目标可能携带路径/扩展名/别名/锚点，统一清洗后再创建
          const clean = String(target).split('|')[0].split('#')[0].trim();
          const newPath = /\.(md|markdown)$/i.test(clean) ? clean : `${clean}.md`;
          await api.post('/api/note', { path: newPath });
          emit('tree-refresh');
          emit('open-note', newPath);
        }
      } catch (err) { reportError(err); }
    });
  });

  // 嵌入 ![[..]] → 回填内容（异步，逐个）
  root.querySelectorAll('.kwey-embed').forEach(async (el) => {
    const target = el.dataset.target;
    if (!target) return;
    const nextDepth = depth + 1;
    if (nextDepth > MAX_EMBED_DEPTH) {
      showEmbedNotice(el, '… 嵌套层级过深');
      return;
    }
    try {
      const resolved = await api.get('/api/note/resolve', { target, source: source || undefined });
      const resolvedPath = resolved.path || target;
      if (visited.has(resolvedPath)) {
        showEmbedNotice(el, '↻ 循环嵌入');
        return;
      }
      const res = await api.get('/api/note/embed', {
        path: resolvedPath,
        depth: nextDepth,
        source: resolvedPath,
      });
      el.innerHTML = res.html;
      decorateCodeBlocks(el);
      el.classList.toggle('kwey-embed--missing', !res.exists);
      const nextVisited = new Set(visited);
      nextVisited.add(resolvedPath);
      bindInteractions(el, { visited: nextVisited, depth: nextDepth, source: resolvedPath });
    } catch (err) {
      el.innerHTML = `<span class="preview-error">${escapeHtml(err.message)}</span>`;
    }
  });

  // 标签点击 → 标签面板过滤
  root.querySelectorAll('.kwey-tag').forEach((el) => {
    el.addEventListener('click', () => emit('tag-filter', el.dataset.tag));
  });
}
