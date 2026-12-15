/* 聊天面板的纯上下文路径逻辑（从 chat.js 抽出）。
 *
 * 只依赖入参，不读写 DOM / ctx 状态，可在 Node 中直接单测
 * （tests/js/chat-context.test.mjs）。
 */

/** 父目录（vault 相对路径，根目录返回 ''）。 */
export function parentDir(path) {
  const rel = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '');
  const i = rel.lastIndexOf('/');
  return i === -1 ? '' : rel.slice(0, i);
}

export function baseName(path) {
  const rel = String(path || '').replace(/\\/g, '/').replace(/\/+$/, '');
  return rel.slice(rel.lastIndexOf('/') + 1) || rel;
}

/** 按 scope 解析出真正要告诉模型的对象（根目录笔记没有「文件夹」范围）。 */
export function resolveChatContext(ctx) {
  if (!ctx || !ctx.path) return null;
  if (ctx.kind === 'dir') return { path: ctx.path, kind: 'dir' };
  if (ctx.scope === 'dir' && parentDir(ctx.path)) {
    return { path: parentDir(ctx.path), kind: 'dir' };
  }
  return { path: ctx.path, kind: 'note' };
}

export function effectiveChatContext(ctx) {
  if (!ctx || ctx.muted) return null;
  return resolveChatContext(ctx);
}

/** 跨目录时回到「本篇」，同目录内切换保留「文件夹」范围；空路径返回 null（不改变状态）。 */
export function nextChatContext(prev, path, kind = 'note') {
  if (!path) return null;
  const prevDir = prev && prev.path ? parentDir(prev.path) : null;
  let scope = 'note';
  if (kind === 'dir') scope = 'dir';
  else if (prev && prev.scope === 'dir' && prevDir && prevDir === parentDir(path)) scope = 'dir';
  return { path, kind, scope, muted: false };
}
