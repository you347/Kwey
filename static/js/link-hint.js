/* 补全/双链目标计算（纯函数，便于单独验证，不依赖 DOM）。 */

/**
 * 计算可插入的 wikilink 目标（不含 `.md`）。
 *
 * 解析优先级是「精确 vault 路径 → 同目录 → 全库唯一名」（AGENTS.md §2）：
 * - basename 全库唯一时沿用 basename（保持旧行为，最短）；
 * - 存在同名笔记时只有完整 vault 相对路径能稳定命中目标（部分后缀会被
 *   basename 兜底解析到另一篇），根目录笔记的 basename 本身即精确路径，可保留。
 *
 * @param {string} path 目标笔记的 vault 相对路径（API 返回的 path）
 * @param {string[]} allPaths 候选笔记路径集合（用于判断 basename 是否重名）
 * @returns {string} 插入双链的目标文本
 */
export function shortestDisambiguatingPath(path, allPaths = []) {
  const clean = String(path || '').replace(/\\/g, '/').replace(/^\.?\//, '');
  const target = clean.replace(/\.(md|markdown)$/i, '');
  const base = target.split('/').pop().toLowerCase();
  const same = (Array.isArray(allPaths) ? allPaths : []).filter((p) => {
    const other = String(p || '').replace(/\\/g, '/').replace(/^\.?\//, '')
      .replace(/\.(md|markdown)$/i, '');
    return other.split('/').pop().toLowerCase() === base;
  });
  if (same.length <= 1) return target.split('/').pop() || target;
  return target;
}
