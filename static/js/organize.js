/* 整理工作台（M2 diff 确认）：内置规则或 Agent Provider 生成结构化 ops
 * → 预演 diff（不落盘）→ 用户确认后统一写路径落盘。 */

import { api, reportError } from './api.js';
import { state, emit } from './state.js';
import { $, escapeHtml, toast } from './utils.js';
import { attachAiChip, syncAiChips } from './ai-chip.js';

let initialized = false;
let lastOps = [];

export function initOrganize() {
  if (initialized) return;
  initialized = true;
  $('#btn-organize-close').addEventListener('click', closeOrganize);
  $('#overlay-organize').addEventListener('mousedown', (e) => {
    if (e.target === $('#overlay-organize')) closeOrganize();
  });
  $('#btn-organize-preview').addEventListener('click', () => preview().catch(reportError));
  // 「生成预演」只有走 Provider 指令时才请求模型（填了标签 / 链接是规则处理）：按输入实时切换标识
  attachAiChip($('#btn-organize-preview'), { place: 'row', when: usesProvider });
  for (const sel of ['#organize-tags', '#organize-link', '#organize-instruction']) {
    $(sel).addEventListener('input', syncAiChips);
  }
  $('#btn-organize-apply').addEventListener('click', () => apply().catch(reportError));
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('#overlay-organize').classList.contains('hidden')) closeOrganize();
  });
}

export function openOrganize() {
  if (!state.activePath) { toast('请先打开一篇笔记', 'error'); return; }
  lastOps = [];
  $('#organize-path').textContent = state.activePath;
  $('#organize-diffs').innerHTML = '<div class="panel-empty">填入标签 / 链接目标，或用 Provider 指令生成结构化 ops；预演不会写盘。</div>';
  $('#btn-organize-apply').disabled = true;
  $('#overlay-organize').classList.remove('hidden');
  $('#organize-tags').focus();
}

export function closeOrganize() {
  $('#overlay-organize').classList.add('hidden');
}

/** 这次「生成预演」会不会请求模型：与 buildBody 的分支一致（有标签 / 链接走规则，否则看指令）。 */
function usesProvider() {
  const tagged = $('#organize-tags').value.split(/[,，]/).some((s) => s.trim());
  const linked = !!$('#organize-link').value.trim();
  return !tagged && !linked && !!$('#organize-instruction').value.trim();
}

/** 从 UI 输入构造 ops；未填规则时走 Provider 指令路径。 */
function buildBody() {
  const path = state.activePath;
  const ops = [];
  const tags = $('#organize-tags').value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
  for (const tag of tags) ops.push({ type: 'tag', path, tag });
  const link = $('#organize-link').value.trim();
  if (link) ops.push({ type: 'link', path, target: link });
  if (ops.length) return { ops, paths: [path] };

  const instruction = $('#organize-instruction').value.trim();
  if (instruction) return { instruction, paths: [path], use_provider: true };

  throw new Error('请填写标签 / 链接目标，或输入 Provider 整理指令');
}

async function preview() {
  let body;
  try { body = buildBody(); } catch (err) { toast(err.message, 'error'); return; }
  const box = $('#organize-diffs');
  const busy = showBusy(box, '正在计算 diff…');
  try {
    const data = await api.post('/api/agent/organize/preview', body);
    lastOps = data.ops || [];
    busy.destroy();
    renderDiffs(data);
  } finally {
    busy.destroy();
  }
}

function renderDiffs(data) {
  const box = $('#organize-diffs');
  const diffs = data.diffs || [];
  if (!diffs.length) {
    box.innerHTML = '<div class="panel-empty">没有产生任何变更</div>';
    $('#btn-organize-apply').disabled = true;
    return;
  }
  box.innerHTML = `<div class="panel-empty">共 ${diffs.length} 项变更（仅预演，尚未写盘）</div>` +
    diffs.map((d) => `
      <div class="diff-item">
        <div class="diff-item__head">
          <span class="diff-item__op">${escapeHtml(d.op)}</span>
          <span class="diff-item__path">${escapeHtml(d.path)}</span>
          <span class="diff-item__action">${escapeHtml(d.action)}</span>
        </div>
        <details>
          <summary>查看修改前后</summary>
          <div class="diff-item__cols">
            <div><b>修改前</b><pre>${escapeHtml(d.before == null ? '(文件不存在)' : d.before)}</pre></div>
            <div><b>修改后</b><pre>${escapeHtml(d.after == null ? '(内容不变 / 删除 / 移动)' : d.after)}</pre></div>
          </div>
        </details>
      </div>`).join('');
  $('#btn-organize-apply').disabled = !lastOps.length;
}

async function apply() {
  if (!lastOps.length) return;
  const data = await api.post('/api/agent/organize/apply', { ops: lastOps, confirm: true });
  toast(`已应用 ${data.applied} 项变更（统一写路径）`, 'success');
  closeOrganize();
  emit('tree-refresh');
  // 重新装载当前笔记，让编辑器/预览/反链与磁盘一致
  emit('open-note', state.activePath);
}

/**
 * 统一的耗时等待态：LeiBox 点阵动画 + aria-live 文案并存。
 * 组件按需动态加载（不在启动路径上），组件缺失时仅保留文字，语义不降级。
 * @returns {{setText: (text: string) => void, destroy: () => void}}
 */
export function showBusy(target, text) {
  const box = document.createElement('div');
  box.className = 'km-wait';
  box.setAttribute('role', 'status');
  box.setAttribute('aria-live', 'polite');

  const stage = document.createElement('div');
  stage.className = 'km-wait__stage';
  const label = document.createElement('p');
  label.className = 'km-wait__text';
  label.textContent = text;
  box.append(stage, label);
  target.replaceChildren(box);
  requestAnimationFrame(() => {
    try { box.scrollIntoView({ block: 'nearest' }); } catch { /* 非滚动容器 */ }
  });

  let mod = null;
  let handle = null;
  let dead = false;
  import('./leibox/index.js')
    .then(async (m) => {
      mod = m;
      if (dead) return;
      handle = await m.mountAiGenerating(stage, {
        reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
      });
      if (dead && handle) m.destroyLeibox(handle);
    })
    .catch(() => { /* 组件不可用时保留文字 */ });

  return {
    setText(next) { label.textContent = next; },
    destroy() {
      if (dead) return;
      dead = true;
      if (mod && handle) mod.destroyLeibox(handle);
      handle = null;
    },
  };
}
