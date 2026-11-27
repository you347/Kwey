/* 会话蒸馏（跨 Agent 记忆草案）：待审草案 → 人工确认 → 经 VaultService 落地。
 *
 * 入口：命令面板 distill.open（「会话蒸馏」）。结构复用 inbox overlay：
 *   列表（GET /api/session/drafts）→ 详情（GET /api/session/drafts/{id}）
 *   → 批准（两步确认，与值班提案同一弹窗）/ 拒绝（可选原因）。
 *
 * 安全约定：草案标题、路径、候选文本一律经 textContent 写入 DOM；批准必须
 * 经过显式确认，服务端只在 confirm=true 且版本/hash 匹配时签发一次性 grant。
 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { registerCommand } from './palette.js';
import { $, toast } from './utils.js';
import { askText } from './dialog.js';
import { confirmApplyActions } from './duty.js';

export const DISTILL_COMMAND_ID = 'distill.open';
const BASE = '/api/session';
const STYLE_ID = 'distill-style';

const STATUS_LABEL = {
  pending_review: ['待审', 'ds-chip--pending'],
  approved: ['已通过', 'ds-chip--ok'],
  rejected: ['已拒绝', 'ds-chip--muted'],
  expired: ['已过期', 'ds-chip--warn'],
};

const ds = {
  open: false,
  status: 'pending_review',
  drafts: [],
  total: 0,
  detail: null,
  loading: false,
  busy: false,
  error: null,
  prevFocus: null,
};
let dom = null;

/* ------------------------------------------------------------------ 初始化 */
export function initDistill() {
  registerCommand({
    id: DISTILL_COMMAND_ID,
    title: '会话蒸馏',
    run: () => { openDistill().catch(reportError); },
  });
}

export async function openDistill() {
  ensureDom();
  ds.open = true;
  ds.prevFocus = document.activeElement;
  ds.detail = null;
  dom.overlay.classList.remove('hidden');
  render();
  dom.overlay.querySelector('#distill-panel')?.focus();
  await loadDrafts();
}

function close() {
  if (!ds.open) return;
  ds.open = false;
  ds.detail = null;
  dom.overlay.classList.add('hidden');
  try { ds.prevFocus && ds.prevFocus.focus({ preventScroll: true }); } catch { /* 已卸载 */ }
}

/* ------------------------------------------------------------------ 数据 */
async function loadDrafts() {
  ds.loading = true;
  ds.error = null;
  render();
  try {
    const data = await api.get(`${BASE}/drafts`, {
      status: ds.status === 'all' ? null : ds.status,
      limit: 100,
    });
    ds.drafts = Array.isArray(data && data.drafts) ? data.drafts : [];
    ds.total = Number(data && data.total) || ds.drafts.length;
  } catch (err) {
    ds.error = err;
    ds.drafts = [];
  } finally {
    ds.loading = false;
    if (ds.open) render();
  }
}

async function loadDetail(draftId) {
  ds.busy = true;
  render();
  try {
    ds.detail = await api.get(`${BASE}/drafts/${encodeURIComponent(draftId)}`);
  } catch (err) {
    toast(`读取草案失败：${err.message}`, 'error');
    ds.detail = null;
  } finally {
    ds.busy = false;
    if (ds.open) render();
  }
}

/* ------------------------------------------------------------------ 操作 */
async function approveDraft() {
  const draft = ds.detail;
  if (!draft || ds.busy) return;
  const draftId = String(draft.draft_id || '');
  ds.busy = true;
  render();
  try {
    let result = null;
    try {
      result = await api.post(`${BASE}/drafts/${encodeURIComponent(draftId)}/decision`, {
        decision: 'approve',
        version: draft.version,
        build_hash: draft.build_hash,
      });
    } catch (err) {
      const preview = err && err.code === 409 ? err.data : null;
      if (!preview || preview.confirm_required !== true) throw err;
      const ok = await confirmApplyActions({
        title: '批准会话蒸馏并写入',
        message: '将创建以下证据笔记与蒸馏笔记，全部经 VaultService 统一写路径。',
        actions: preview.actions || [],
        version: preview.version,
        confirmText: '确认落盘',
      });
      if (!ok) {
        toast('已取消：没有创建任何笔记', 'info', 2200);
        return;
      }
      result = await api.post(`${BASE}/drafts/${encodeURIComponent(draftId)}/decision`, {
        decision: 'approve',
        version: preview.version ?? draft.version,
        build_hash: preview.build_hash || preview.proposal_hash || draft.build_hash,
        confirm: true,
      });
    }
    const count = Array.isArray(result && result.notes) ? result.notes.length : 2;
    toast(`已落地 ${count} 篇笔记`, 'success');
    emit('tree-refresh');
    await loadDrafts();
    await loadDetail(draftId);
  } catch (err) {
    toast(`批准失败：${err.message}`, 'error');
  } finally {
    ds.busy = false;
    if (ds.open) render();
  }
}

async function rejectDraft() {
  const draft = ds.detail;
  if (!draft || ds.busy) return;
  const reason = await askText({
    title: '拒绝会话草案',
    label: '拒绝原因（可留空；只写入控制数据，不创建笔记）',
    placeholder: '例如：证据不足',
    confirmText: '拒绝',
  });
  if (reason === null) return;
  ds.busy = true;
  render();
  try {
    await api.post(`${BASE}/drafts/${encodeURIComponent(draft.draft_id)}/decision`, {
      decision: 'reject',
      version: draft.version,
      reason,
    });
    toast('已拒绝，未创建任何笔记', 'success');
    await loadDrafts();
    ds.detail = null;
  } catch (err) {
    toast(`拒绝失败：${err.message}`, 'error');
  } finally {
    ds.busy = false;
    if (ds.open) render();
  }
}

/* ------------------------------------------------------------------ 渲染 */
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = String(text);
  return node;
}

function chip(status) {
  const entry = STATUS_LABEL[status] || [status || '未知', 'ds-chip--muted'];
  return el('span', `ds-chip ${entry[1]}`, entry[0]);
}

function fmtTime(value) {
  if (!value) return '';
  let ts = NaN;
  if (typeof value === 'number') ts = value < 1e12 ? value * 1000 : value;
  else {
    const text = String(value).trim();
    if (/^\d+(?:\.\d+)?$/.test(text)) {
      const n = Number(text);
      if (Number.isFinite(n) && n >= 1e9) ts = n < 1e12 ? n * 1000 : n;
    }
    if (!Number.isFinite(ts)) ts = Date.parse(text);
  }
  if (!Number.isFinite(ts)) return String(value);
  const d = new Date(ts);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function sourceText(draft) {
  const source = (draft && draft.source) || {};
  const agent = String(source.agent || '');
  const session = String(source.session_id || '');
  return [agent, session].filter(Boolean).join(' · ');
}

function targetRows(draft) {
  const targets = (draft && draft.targets) || {};
  const rows = [];
  if (targets.distill) rows.push({ role: '蒸馏笔记', path: targets.distill });
  if (targets.evidence) rows.push({ role: '证据笔记', path: targets.evidence });
  for (const note of (draft && draft.notes) || []) {
    const path = String(note.path || '');
    if (!path || rows.some((row) => row.path === path)) continue;
    rows.push({ role: String(note.role || '笔记'), path });
  }
  return rows;
}

function candidateTexts(draft) {
  const candidates = (draft && draft.candidates) || {};
  const out = [];
  for (const items of Object.values(candidates)) {
    for (const item of items || []) {
      const text = String((item && (item.text || item.summary)) || '').trim();
      if (text) out.push(text);
    }
  }
  return out;
}

function render() {
  if (!dom) return;
  dom.status.textContent = ds.total ? `${ds.drafts.length} / ${ds.total} 条` : '';
  if (ds.detail) renderDetail();
  else renderList();
}

function renderList() {
  dom.body.textContent = '';

  const filters = el('div', 'ds-filters');
  for (const opt of [{ id: 'pending_review', label: '待审' }, { id: 'all', label: '全部' }]) {
    const btn = el('button', 'btn btn--mini ds-filter', opt.label);
    btn.type = 'button';
    btn.dataset.dsFilter = opt.id;
    btn.setAttribute('aria-pressed', opt.id === ds.status ? 'true' : 'false');
    filters.appendChild(btn);
  }
  dom.body.appendChild(filters);

  if (ds.loading) {
    dom.body.appendChild(el('div', 'ds-empty', '读取草案…'));
    return;
  }
  if (ds.error) {
    const box = el('div', 'ds-empty');
    box.appendChild(el('h3', null, '读取失败'));
    box.appendChild(el('p', null, ds.error.message || String(ds.error)));
    const retry = el('button', 'btn btn--mini', '重试');
    retry.type = 'button';
    retry.id = 'ds-retry';
    box.appendChild(retry);
    dom.body.appendChild(box);
    return;
  }
  if (!ds.drafts.length) {
    const box = el('div', 'ds-empty');
    box.appendChild(el('h3', null, '没有待审的会话草案'));
    box.appendChild(el('p', null,
      '外部 Agent 通过 POST /api/session/drafts 提交会话摘要后，会在这里等待人工确认；批准前不会创建任何笔记。'));
    dom.body.appendChild(box);
    return;
  }

  const list = el('div', 'ds-list');
  for (const draft of ds.drafts) {
    const row = el('button', 'ds-row');
    row.type = 'button';
    row.dataset.draftId = String(draft.draft_id || '');
    row.setAttribute('aria-label', `草案 ${draft.draft_id}，${(STATUS_LABEL[draft.status] || [draft.status])[0]}`);

    const head = el('span', 'ds-row__head');
    head.appendChild(el('span', 'ds-row__title', draft.goal || '(未命名草案)'));
    head.appendChild(chip(draft.status));
    row.appendChild(head);

    const meta = el('span', 'ds-row__meta');
    const bits = [];
    const source = sourceText(draft);
    if (source) bits.push(source);
    if (draft.created_at) bits.push(`创建 ${fmtTime(draft.created_at)}`);
    bits.push(`候选 ${draft.total_candidates || 0} 条`);
    const planned = Object.keys(draft.targets || {}).length;
    if (planned) {
      bits.push(draft.status === 'approved' ? `已创建 ${planned} 篇笔记` : `将创建 ${planned} 篇笔记`);
    }
    meta.textContent = bits.join(' · ');
    row.appendChild(meta);

    row.appendChild(el('span', 'ds-row__id', String(draft.draft_id || '')));
    list.appendChild(row);
  }
  dom.body.appendChild(list);
}

function renderDetail() {
  const draft = ds.detail;
  dom.body.textContent = '';

  const back = el('button', 'btn btn--mini ds-back', '← 返回列表');
  back.type = 'button';
  back.id = 'ds-back';
  dom.body.appendChild(back);

  const head = el('div', 'ds-detail__head');
  head.appendChild(el('h3', 'ds-detail__title', draft.goal || '(未命名草案)'));
  head.appendChild(chip(draft.status));
  dom.body.appendChild(head);

  const facts = el('div', 'ds-facts');
  const fact = (label, value) => {
    const item = el('span', 'ds-fact');
    item.appendChild(el('b', null, label));
    item.appendChild(document.createTextNode(value == null || value === '' ? '—' : String(value)));
    facts.appendChild(item);
  };
  fact('草案', draft.draft_id);
  fact('版本', `v${draft.version == null ? '—' : draft.version}`);
  fact('来源', sourceText(draft) || '—');
  fact('创建', fmtTime(draft.created_at) || '—');
  fact('候选', `${draft.total_candidates || 0} 条`);
  fact('遗漏', `${draft.omissions == null ? 0 : draft.omissions} 条`);
  dom.body.appendChild(facts);

  const notesTitle = el('h4', 'ds-section__title',
    draft.status === 'approved' ? '已创建的笔记' : '将创建的笔记');
  dom.body.appendChild(notesTitle);

  const rows = targetRows(draft);
  if (!rows.length) {
    dom.body.appendChild(el('p', 'ds-hint', '草案未提供目标路径。'));
  } else {
    const list = el('div', 'ds-notes');
    for (const row of rows) {
      const item = el('div', 'ds-note');
      const line = el('div', 'ds-note__line');
      line.appendChild(el('span', 'ds-note__role', row.role));
      line.appendChild(el('code', 'ds-note__path', row.path));
      item.appendChild(line);
      item.appendChild(el('div', 'ds-note__excerpt', draft.goal || '（内容摘要见下方候选）'));
      list.appendChild(item);
    }
    dom.body.appendChild(list);
  }

  const candidates = candidateTexts(draft);
  if (candidates.length) {
    dom.body.appendChild(el('h4', 'ds-section__title', '内容摘录'));
    const box = el('div', 'ds-candidates');
    for (const text of candidates.slice(0, 12)) box.appendChild(el('p', 'ds-candidate', text));
    if (candidates.length > 12) {
      box.appendChild(el('p', 'ds-hint', `… 其余 ${candidates.length - 12} 条省略`));
    }
    dom.body.appendChild(box);
  }

  const pending = draft.status === 'pending_review';
  const actions = el('div', 'ds-actions');
  const rejectBtn = el('button', 'btn btn--mini', '拒绝');
  rejectBtn.type = 'button';
  rejectBtn.id = 'ds-reject';
  rejectBtn.disabled = !pending || ds.busy;
  actions.appendChild(rejectBtn);

  const approveBtn = el('button', 'btn btn--mini btn--primary', ds.busy ? '处理中…' : '批准');
  approveBtn.type = 'button';
  approveBtn.id = 'ds-approve';
  approveBtn.disabled = !pending || ds.busy;
  actions.appendChild(approveBtn);
  dom.body.appendChild(actions);

  dom.body.appendChild(el('p', 'ds-hint',
    pending
      ? '批准会先列出将创建的笔记并请你确认；确认后服务端重新校验版本与构建 hash，再经统一写路径创建笔记。'
      : '该草案已进入终态；重复批准不会重复创建笔记。'));
}

/* ------------------------------------------------------------------ DOM */
function ensureDom() {
  if (dom) return;
  injectStyle();

  const overlay = document.createElement('div');
  overlay.id = 'overlay-distill';
  overlay.className = 'overlay hidden';
  overlay.innerHTML = `
    <div id="distill-panel" class="overlay__panel ds-panel" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="ds-title">
      <div class="ds-head">
        <svg class="icon" aria-hidden="true"><use href="#i-spark"/></svg>
        <span id="ds-title" class="ds-title">会话蒸馏</span>
        <span id="ds-status" class="ds-head__status" role="status" aria-live="polite"></span>
        <span class="ds-head__actions">
          <button id="btn-ds-refresh" class="btn btn--mini" type="button">刷新</button>
          <button id="btn-ds-close" class="btn btn--ghost btn--mini" type="button">关闭</button>
        </span>
      </div>
      <div id="ds-body" class="ds-body"></div>
      <div class="ds-foot">批准前不会创建任何笔记；所有写入都经 VaultService 统一写路径。</div>
    </div>`;
  document.body.appendChild(overlay);

  dom = {
    overlay,
    body: $('#ds-body', overlay),
    status: $('#ds-status', overlay),
  };

  $('#btn-ds-close', overlay).addEventListener('click', close);
  $('#btn-ds-refresh', overlay).addEventListener('click', () => {
    if (ds.detail) loadDetail(ds.detail.draft_id).catch(reportError);
    else loadDrafts().catch(reportError);
  });
  overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(); });
  // 文档级 Esc：焦点在列表/详情按钮上时也能关闭；确认弹窗/输入框打开时不抢事件。
  document.addEventListener('keydown', (e) => {
    if (!ds.open || e.key !== 'Escape') return;
    if (document.querySelector('.kwey-confirm, .dialog-overlay')) return;
    e.preventDefault();
    if (ds.detail) { ds.detail = null; render(); } else close();
  });

  dom.body.addEventListener('click', (e) => {
    const filter = e.target.closest('[data-ds-filter]');
    if (filter) {
      ds.status = filter.dataset.dsFilter;
      ds.detail = null;
      loadDrafts().catch(reportError);
      return;
    }
    if (e.target.closest('#ds-retry')) { loadDrafts().catch(reportError); return; }
    if (e.target.closest('#ds-back')) { ds.detail = null; render(); return; }
    if (e.target.closest('#ds-approve')) { approveDraft().catch(reportError); return; }
    if (e.target.closest('#ds-reject')) { rejectDraft().catch(reportError); return; }
    const row = e.target.closest('[data-draft-id]');
    if (row) loadDetail(row.dataset.draftId).catch(reportError);
  });
}

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
.overlay__panel.ds-panel {
  width: min(820px, 94vw); height: min(78vh, 780px); max-height: none;
  display: flex; flex-direction: column; padding: 0; overflow: hidden;
}
.overlay__panel.ds-panel:focus { outline: none; }
.ds-head { display: flex; align-items: center; gap: 8px; padding: 10px 14px;
  border-bottom: 1px solid var(--border); flex: none; }
.ds-head > .icon { width: 16px; height: 16px; flex: none; stroke: currentColor;
  fill: none; stroke-width: 1.6; stroke-linecap: round; stroke-linejoin: round; }
.ds-title { font-weight: 600; font-size: var(--fs-md); }
.ds-head__status { font-size: var(--fs-xs); color: var(--text-dim); }
.ds-head__actions { margin-left: auto; display: flex; gap: 6px; }
.ds-body { flex: 1; overflow: auto; padding: 12px 14px; }
.ds-foot { flex: none; padding: 8px 14px; border-top: 1px solid var(--border-faint);
  font-size: var(--fs-xs); color: var(--text-dim); }
.ds-filters { display: flex; gap: 6px; margin-bottom: 10px; }
.ds-filter[aria-pressed="true"] { border-color: var(--accent); color: var(--text); }
.ds-list { display: flex; flex-direction: column; gap: 6px; }
.ds-row { display: flex; flex-direction: column; gap: 4px; text-align: left;
  padding: 10px 12px; border: 1px solid var(--border-faint); border-radius: var(--radius-md);
  background: var(--bg-panel); color: var(--text); cursor: pointer; }
.ds-row:hover { border-color: var(--border-strong); background: var(--bg-hover); }
.ds-row__head { display: flex; align-items: center; gap: 8px; }
.ds-row__title { font-weight: 600; font-size: var(--fs-sm); flex: 1; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ds-row__meta { font-size: var(--fs-xs); color: var(--text-dim); line-height: 1.6; }
.ds-row__id { font-family: var(--font-mono); font-size: 10px; color: var(--text-dim); opacity: .7; }
.ds-chip { flex: none; font-size: 10px; padding: 1px 6px; border-radius: 999px;
  border: 1px solid var(--border); }
.ds-chip--pending { border-color: var(--accent); color: var(--accent); }
.ds-chip--ok { border-color: var(--success); color: var(--success); }
.ds-chip--warn { border-color: #d9a441; color: #d9a441; }
.ds-chip--muted { color: var(--text-dim); }
.ds-detail__head { display: flex; align-items: center; gap: 8px; margin: 4px 0 8px; }
.ds-detail__title { margin: 0; font-size: var(--fs-md); }
.ds-back { margin-bottom: 8px; }
.ds-facts { display: flex; flex-wrap: wrap; gap: 6px 14px; padding: 8px 10px;
  border: 1px solid var(--border-faint); border-radius: var(--radius-md); margin-bottom: 12px;
  font-size: var(--fs-xs); color: var(--text-secondary); }
.ds-fact b { color: var(--text-dim); font-weight: 500; margin-right: 4px; }
.ds-section__title { font-size: var(--fs-sm); margin: 14px 0 8px; }
.ds-notes { display: flex; flex-direction: column; gap: 8px; }
.ds-note { border: 1px solid var(--border-faint); border-radius: var(--radius-md);
  padding: 8px 10px; background: var(--bg-panel); }
.ds-note__line { display: flex; gap: 8px; align-items: baseline; }
.ds-note__role { flex: none; font-size: var(--fs-xs); color: var(--text-dim); }
.ds-note__path { font-family: var(--font-mono); font-size: var(--fs-xs);
  word-break: break-all; color: var(--text); }
.ds-note__excerpt { margin-top: 4px; font-size: var(--fs-xs); color: var(--text-dim); line-height: 1.6; }
.ds-candidates { display: flex; flex-direction: column; gap: 6px; }
.ds-candidate { margin: 0; padding: 6px 8px; font-size: var(--fs-xs); line-height: 1.7;
  border-left: 2px solid var(--border-strong); background: var(--bg-panel); }
.ds-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
.ds-hint { font-size: var(--fs-xs); color: var(--text-dim); line-height: 1.65; margin: 8px 0; }
.ds-empty { padding: 48px 24px; text-align: center; color: var(--text-dim); font-size: var(--fs-sm); }
.ds-empty h3 { color: var(--text); margin: 0 0 8px; font-size: var(--fs-md); }
.ds-empty p { max-width: 460px; margin: 0 auto 14px; line-height: 1.7; }
`;
  document.head.appendChild(style);
}
