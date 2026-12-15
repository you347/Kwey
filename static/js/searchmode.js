/* 主搜索的默认检索方式（搜索面板里可以切换，选择会记住）。

   'auto'   向量检索可用时走混合检索（全文 + 向量 + 链接图融合排序），否则退回全文检索
   'fts'    只用全文检索
   'hybrid' 始终请求混合检索；向量不可用时后端自动降级，结果与全文检索一致

   「向量是否可用」取自 GET /api/vector/status，打开搜索面板时刷新一次（30 秒内不重复请求）。
   api.js 在主搜索请求没有带 mode 时调用 requestMode()，所以搜索面板、快速切换、
   双链补全等入口都走同一套规则。 */

import { emit } from './state.js';

const KEY = 'kwey.search.mode';
const REFRESH_MS = 30000;
const VALUES = ['auto', 'fts', 'hybrid'];

let pref = read();
let vector = { available: false, enabled: false, backend: '', checkedAt: 0 };
let pending = null;

function read() {
  try {
    const saved = localStorage.getItem(KEY);
    return VALUES.includes(saved) ? saved : 'auto';
  } catch {
    return 'auto';   // 无法访问本地存储时，只在本次使用内生效
  }
}

/** 用户的选择：auto / fts / hybrid。 */
export function getSearchPref() {
  return pref;
}

/** 设置并记住检索方式；未知取值忽略。 */
export function setSearchPref(next) {
  if (!VALUES.includes(next)) return;
  pref = next;
  try {
    localStorage.setItem(KEY, next);
  } catch { /* 隐私模式等场景下无法记住，仅本次有效 */ }
  emit('search-mode-change', pref);
}

/** 最近一次查询得到的向量检索可用状态。 */
export function isVectorAvailable() {
  return vector.available;
}

/** 最近一次查询得到的向量后端名称（如 sqlite-vec、api）；没有查询到时为空字符串。 */
export function vectorBackend() {
  return vector.backend;
}

/** 主搜索应当使用的 mode 参数。 */
export function requestMode() {
  if (pref !== 'auto') return pref;
  return vector.available ? 'hybrid' : 'fts';
}

/** 刷新向量检索状态；并发调用共享同一次请求，短时间内重复调用直接返回缓存。 */
export function refreshVectorStatus() {
  if (pending) return pending;
  if (Date.now() - vector.checkedAt < REFRESH_MS) return Promise.resolve(vector.available);
  pending = (async () => {
    try {
      const { api } = await import('./api.js');
      const status = await api.get('/api/vector/status');
      vector.available = Boolean(status && status.available);
      vector.enabled = Boolean(status && status.enabled);
      vector.backend = String((status && status.backend) || '');
      vector.checkedAt = Date.now();
    } catch {
      // 令牌尚未就绪或知识库未打开：保持上一次的结果，主搜索按全文检索发送
    } finally {
      pending = null;
    }
    return vector.available;
  })();
  return pending;
}
