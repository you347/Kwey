/* F4 RAG 问答（C5）：build_context 组证据 → Provider 答案 → 带可点击引用。
 * 浮层 #overlay-rag 的 DOM 由集成卡加入 index.html（见报告补丁）；元素缺失时安全降级。
 * 流式：POST /api/rag/ask {stream:true} 走 SSE（meta → delta* → done），
 * 增量答案节流渲染，终态 done 用权威全文覆盖（含引用清洗）；停止按钮 / 关闭浮层会 abort。
 * 无 Provider 时后端返回摘录式回答，前端照常显示并标注来源。
 */

import { authHeaders, renewToken, reportError } from './api.js';
import { emit } from './state.js';
import { $, escapeHtml, toast } from './utils.js';
import { trackUsage } from './usage.js';
import { registerCommand } from './palette.js';
import { showBusy } from './organize.js';
import { attachAiChip } from './ai-chip.js';

let initialized = false;
let history = [];   // [{question, answer, sources, used_provider, hallucinated}]
let asking = false;
let aborter = null;      // 当前流式请求：停止按钮 / 关闭浮层都会 abort
let renderTimer = null;  // 增量答案的节流渲染
let waitHandles = [];    // 当前挂载中的「等待生成」动画（重建列表时统一销毁）

const EMPTY_HINT = '<div class="panel-empty">输入问题，从你的知识库找答案；引用可点击直达笔记。</div>';

// P2-D：来源列表明确标注失效与替代，不把 expired/superseded 混作当前事实。
const FRESH_LABEL = {
  not_yet_effective_declared: '尚未生效',
  expired_declared: '已过期',
  superseded_declared: '已被替代',
  invalid_metadata: '元数据有误',
};

function sourceBadge(s) {
  const state = s.freshness && s.freshness.state;
  const parts = [];
  if (FRESH_LABEL[state]) parts.push(FRESH_LABEL[state]);
  if (s.replacement_for) parts.push('替代证据');
  if (!parts.length) return '';
  const hint = s.freshness && s.freshness.superseded_by
    ? ` title="${escapeHtml(`替代：${s.freshness.superseded_by}`)}"`
    : '';
  return ` <span class="rag-fresh"${hint}>${escapeHtml(parts.join(' · '))}</span>`;
}

/** 停止按钮由 JS 注入（index.html 不归本卡改）：与「提问」并排，生成中才显示。 */
function ensureStopButton() {
  const existing = $('#btn-rag-stop');
  if (existing) return existing;
  const askBtn = $('#btn-rag-ask');
  if (!askBtn || !askBtn.parentElement) return null;
  const btn = document.createElement('button');
  btn.id = 'btn-rag-stop';
  btn.type = 'button';
  btn.className = 'btn btn--ghost hidden';
  btn.textContent = '停止';
  btn.title = '停止生成（已生成的内容会保留）';
  askBtn.insertAdjacentElement('afterend', btn);
  return btn;
}

function setAsking(on_) {
  asking = on_;
  const askBtn = $('#btn-rag-ask');
  if (askBtn) askBtn.disabled = on_;
  const stop = $('#btn-rag-stop');
  if (stop) stop.classList.toggle('hidden', !on_);
}

export function initRag() {
  if (initialized) return;
  initialized = true;

  // index.html 属共享文件：仅在运行时摘掉内联的滚动样式，视觉交给 modules.css。
  $('#rag-history')?.removeAttribute('style');

  const stop = ensureStopButton();
  stop?.addEventListener('click', () => { if (aborter) aborter.abort(); });

  $('#btn-rag-close')?.addEventListener('click', closeRag);
  $('#btn-rag-clear')?.addEventListener('click', clearHistory);
  $('#btn-rag-ask')?.addEventListener('click', () => { ask().catch(reportError); });
  // 提问需要 openai 协议的模型；未配置时后端返回检索摘录，不请求模型
  attachAiChip($('#btn-rag-ask'), { mode: 'openai', place: 'row' });
  $('#overlay-rag')?.addEventListener('mousedown', (e) => {
    if (e.target === $('#overlay-rag')) closeRag();
  });
  $('#rag-input')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask().catch(reportError); }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('#overlay-rag')?.classList.contains('hidden')) closeRag();
  });

  registerCommand({ id: 'rag.open', title: '问我库（RAG 问答）', run: openRag });
}

export function openRag() {
  if (!$('#overlay-rag')) {
    toast('RAG 问答面板尚未就绪（缺少 DOM）', 'error');
    return;
  }
  $('#overlay-rag').classList.remove('hidden');
  renderHistory();
  $('#rag-input')?.focus();
}

export function closeRag() {
  // 关闭面板 = 放弃本轮生成：断开请求，服务端生成器随之被取消
  if (aborter) { try { aborter.abort(); } catch { /* 已结束 */ } }
  clearWaits();
  $('#overlay-rag')?.classList.add('hidden');
}

function clearHistory() {
  if (asking) { toast('回答进行中，请稍候', 'error'); return; }
  history = [];
  renderHistory();
}

/** 把答案里的 [[path]] / [[path|显示名]] 渲染为可点击引用；幻觉引用（后端已剥离）不渲染。 */
function renderAnswer(answer, hallucinated = []) {
  const html = escapeHtml(answer).replace(
    /\[\[([^\]\|]+?)(?:\|([^\]]+))?\]\]/g,
    (_all, path, label) => {
      const p = path.trim();
      if (hallucinated.includes(p)) return escapeHtml(label || p);
      const text = label || p.split('/').pop().replace(/\.md$/i, '');
      return `<button class="rag-cite" data-path="${escapeHtml(p)}" title="${escapeHtml(p)}">${escapeHtml(text)}</button>`;
    },
  );
  return html.replace(/\n/g, '<br>');
}

function turnHtml(h, idx) {
  const badge = h.streaming
    ? '正在生成…'
    : (h.used_provider ? 'AI 生成' : '检索摘录');
  const waiting = !!h.streaming && !h.answer;
  const answer = h.answer || '正在检索与生成…';
  return `
    <div class="rag-turn${h.streaming ? ' rag-turn--streaming' : ''}" data-idx="${idx}">
      <div class="rag-turn__q">${escapeHtml(h.question)}</div>
      <div class="rag-turn__a">
        <div class="rag-turn__badge ${h.used_provider ? 'rag-turn__badge--ai' : ''}">${badge}</div>
        <div class="rag-turn__text"${waiting ? ' hidden' : ''}>${renderAnswer(answer, h.hallucinated || [])}</div>
        ${waiting ? '<div class="rag-turn__wait" data-rag-wait></div>' : ''}
        ${(h.hallucinated || []).length ? `<div class="rag-turn__warn">已剔除 ${h.hallucinated.length} 条无依据引用</div>` : ''}
        ${h.sources?.length ? `<details class="rag-turn__sources"><summary>${h.sources.length} 条来源</summary><ul>${h.sources.map((s) => `<li><button class="rag-cite" data-path="${escapeHtml(s.path)}">${escapeHtml(s.title || s.path)}</button>${sourceBadge(s)}</li>`).join('')}</ul></details>` : ''}
      </div>
    </div>`;
}

function bindCitations(box) {
  box.querySelectorAll('.rag-cite').forEach((btn) => {
    btn.addEventListener('click', () => {
      trackUsage('rag_citation');
      emit('open-note', btn.dataset.path);
      closeRag();
    });
  });
}

function clearWaits() {
  for (const handle of waitHandles) handle.destroy();
  waitHandles = [];
}

/** 为「等待生成」的轮次挂载 LeiBox 动画；文字保留在 aria-live 区域。 */
function mountWaits(box) {
  for (const el of box.querySelectorAll('[data-rag-wait]')) {
    waitHandles.push(showBusy(el, '正在检索与生成…'));
  }
}

function renderHistory(stick = true) {
  const box = $('#rag-history');
  if (!box) return;
  clearWaits();
  if (!history.length) {
    box.innerHTML = EMPTY_HINT;
    return;
  }
  box.innerHTML = history.map((h, idx) => turnHtml(h, idx)).join('');
  bindCitations(box);
  mountWaits(box);
  if (stick) box.scrollTop = box.scrollHeight;
}

/** 只更新一轮的答案文本：流式增量不打乱其余轮次，也不重置滚动位置。 */
function updateTurn(idx) {
  const box = $('#rag-history');
  const h = history[idx];
  if (!box || !h) return;
  const el = box.querySelector(`.rag-turn[data-idx="${idx}"]`);
  if (!el) { renderHistory(false); return; }
  const stick = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  el.classList.toggle('rag-turn--streaming', !!h.streaming);
  const textEl = el.querySelector('.rag-turn__text');
  const badge = el.querySelector('.rag-turn__badge');
  if (textEl) {
    if (h.answer) {
      // 首个增量到达：撤掉等待动画，露出正在流式写入的正文
      clearWaits();
      el.querySelectorAll('[data-rag-wait]').forEach((node) => node.remove());
      textEl.hidden = false;
      textEl.innerHTML = renderAnswer(h.answer, h.hallucinated || []);
      bindCitations(textEl);
    }
  }
  if (badge) {
    badge.textContent = h.streaming ? '正在生成…' : (h.used_provider ? 'AI 生成' : '检索摘录');
    badge.classList.toggle('rag-turn__badge--ai', !!h.used_provider);
  }
  if (stick) box.scrollTop = box.scrollHeight;
}

/** POST /api/rag/ask（stream:true）并逐帧回调；非 SSE 响应退回一次性 JSON。 */
async function streamAsk(question, onEvent) {
  aborter = new AbortController();
  const payload = JSON.stringify({ question, stream: true });
  const doFetch = () => fetch('/api/rag/ask', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: payload,
    signal: aborter.signal,
  });
  let res = await doFetch();
  if (res.status === 401 && await renewToken()) res = await doFetch();
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try { detail = (await res.json()).detail || detail; } catch { /* 非 JSON 响应 */ }
    throw new Error(detail);
  }
  const ctype = (res.headers.get('content-type') || '').toLowerCase();
  if (!ctype.includes('text/event-stream')) {
    // 反向代理缓冲 / 旧服务端：按一次性响应处理，界面行为与改造前一致
    const body = await res.json();
    if (!body || body.code !== 0 || !body.data) throw new Error(body?.message || '查询失败');
    onEvent({ type: 'done', data: body.data });
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let pos;
    while ((pos = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, pos);
      buf = buf.slice(pos + 2);
      const line = frame.split('\n').find((l) => l.startsWith('data: '));
      if (line) {
        try { onEvent(JSON.parse(line.slice(6))); } catch { /* 坏帧跳过 */ }
      }
    }
  }
}

async function ask() {
  if (asking) return;
  const input = $('#rag-input');
  const question = (input?.value || '').trim();
  if (!question) { toast('请输入问题', 'error'); return; }

  trackUsage('rag_ask');
  setAsking(true);
  if (input) input.value = '';
  const idx = history.length;
  history.push({
    question, answer: '', sources: [], used_provider: false, hallucinated: [], streaming: true,
  });
  renderHistory();

  const schedule = () => {
    if (renderTimer) return;
    renderTimer = window.setTimeout(() => {
      renderTimer = null;
      updateTurn(idx);
    }, 80);
  };

  try {
    await streamAsk(question, (ev) => {
      const h = history[idx];
      if (!h) return;
      if (ev.type === 'meta') {
        h.sources = ev.sources || h.sources;
        schedule();
      } else if (ev.type === 'delta') {
        if (ev.content) {
          h.answer += ev.content;
          h.used_provider = true;
          schedule();
        }
      } else if (ev.type === 'done') {
        history[idx] = { ...h, ...(ev.data || {}), streaming: false };
      }
    });
  } catch (err) {
    const h = history[idx];
    if (err && err.name === 'AbortError') {
      h.answer = h.answer ? `${h.answer}\n\n（已停止生成）` : '已停止生成。';
      toast('已停止生成', 'success', 1200);
    } else {
      h.answer = `查询失败：${err.message || err}`;
      reportError(err);
    }
  } finally {
    if (renderTimer) { window.clearTimeout(renderTimer); renderTimer = null; }
    if (history[idx]) history[idx].streaming = false;
    clearWaits();
    const box = $('#rag-history');
    const stick = !box || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    renderHistory(stick);
    setAsking(false);
    aborter = null;
  }
}
