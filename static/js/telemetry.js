/* 前端错误上报（Phase 2-C）：全局未捕获异常 → 后端结构化日志。
 * 不做弹窗、不阻塞交互；同 5 秒内的同类错误去重，避免异常循环刷爆日志。
 * 走 api.js 统一请求（自动注入 token / 401 续签），失败静默。
 */

import { api } from './api.js';

const DEDUP_MS = 5000;
let installed = false;
const recent = new Map();

export function initTelemetry() {
  if (installed) return;
  installed = true;

  window.addEventListener('error', (e) => {
    report({
      kind: 'error',
      message: e.message || '',
      source: e.filename || '',
      lineno: e.lineno || 0,
      colno: e.colno || 0,
      stack: (e.error && e.error.stack) || '',
    });
  });

  window.addEventListener('unhandledrejection', (e) => {
    const reason = e.reason;
    report({
      kind: 'unhandledrejection',
      message: String((reason && reason.message) || reason || ''),
      stack: (reason && reason.stack) || '',
    });
  });
}

function report(payload) {
  const key = `${payload.kind}|${payload.message}`;
  const now = Date.now();
  if (now - (recent.get(key) || 0) < DEDUP_MS) return;
  recent.set(key, now);
  if (recent.size > 50) recent.clear();
  api.post('/api/telemetry/client-error', { ...payload, url: location.pathname })
    .catch(() => { /* 上报失败不影响用户操作 */ });
}
