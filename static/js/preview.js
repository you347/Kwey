/* 实时预览：把编辑器当前正文（含未落盘内容）交给后端渲染，
 * wikilink/嵌入/标签渲染与点击跳转（P0-3）。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { escapeHtml, confirmDialog, $ } from './utils.js';

/** 嵌入最大嵌套层级；与服务端 app/api/routes_notes.py 的 MAX_EMBED_DEPTH 一致。 */
const MAX_EMBED_DEPTH = 3;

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
