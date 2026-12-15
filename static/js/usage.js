/* 本地使用指标上报（默认不上传）：只发事件名与白名单数值字段。
 * - 不发送笔记内容、路径、查询词；meta 仅允许白名单字段（服务端再次过滤）。
 * - 后端写入 <vault>/.kwey/usage-events.jsonl；失败静默，不影响任何交互。
 * - 事件：app_open / note_open / search / search_open / rag_ask / rag_citation。
 */

import { api } from './api.js';

export function trackUsage(name, meta = {}) {
  if (!name) return;
  try {
    if (!localStorage.getItem('kwey.agent.token')) return;
  } catch { return; }
  const safe = {};
  Object.keys(meta || {}).forEach((key) => {
    const value = meta[key];
    if (key === 'mode' && (value === 'fts' || value === 'hybrid')) safe.mode = value;
    else if ((key === 'hits' || key === 'total') && typeof value === 'number' && Number.isFinite(value)) {
      safe[key] = Math.max(0, Math.floor(value));
    }
  });
  api.post('/api/usage/event', { name, meta: safe }).catch(() => {});
}
