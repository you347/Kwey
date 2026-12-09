/* frontmatter 属性区：展示与编辑，保存后走统一写路径写回（P0-10）。 */

import { escapeHtml, $, toast } from './utils.js';
import { askText } from './dialog.js';

let visible = true;

/** Kwey 管理字段（写溯源 / 审阅状态）：只读展示，保存时一律不回流。 */
const MANAGED_PREFIX = 'kwey_';

function isManaged(key) {
  return String(key || '').toLowerCase().startsWith(MANAGED_PREFIX);
}

/**
 * 渲染属性编辑区。
 * @param {object|null} fm frontmatter dict
 * @param {(newFm: object) => Promise<void>} onSave 保存回调（app.js 里合并 PUT /api/note）
 */
export function renderProperties(fm, onSave) {
  const box = $('#properties');
  if (!box) return;
  const entries = Object.entries(fm || {});
  if (!entries.length) { box.innerHTML = ''; return; }

  box.innerHTML = `
    <div class="properties-toggle" id="props-toggle">▾ 属性 (${entries.length})</div>
    <div class="properties-body" id="props-body">
      <table class="properties-table"><tbody></tbody></table>
      <div class="properties-actions">
        <button class="btn btn--mini" id="props-add">＋属性</button>
        <button class="btn btn--mini btn--primary" id="props-save">保存属性</button>
      </div>
    </div>`;

  const tbody = box.querySelector('tbody');
  const buildRows = (data) => {
    tbody.innerHTML = '';
    for (const [key, value] of Object.entries(data)) {
      const tr = document.createElement('tr');
      const tdKey = document.createElement('td');
      tdKey.className = 'properties-key';
      tdKey.textContent = key;
      const tdVal = document.createElement('td');
      const input = document.createElement('input');
      input.type = 'text';
      input.dataset.key = key;
      input.value = value === null || value === undefined ? '' : JSON.stringify(value).replace(/^"|"$/g, '');
      if (isManaged(key)) {
        // 写溯源/审阅字段由服务端维护：可读不可改，且不参与保存，
        // 否则手工保存一次就会把 kwey_reviewed_hash 之类的基线覆盖成脏值。
        input.readOnly = true;
        input.classList.add('properties-input--managed');
        input.title = 'Kwey 管理字段（写溯源/审阅状态），不可手工修改';
        input.setAttribute('aria-readonly', 'true');
      }
      tdVal.appendChild(input);
      tr.appendChild(tdKey);
      tr.appendChild(tdVal);
      tbody.appendChild(tr);
    }
  };
  buildRows(fm);

  // 折叠开关（键盘可达：Enter / Space 切换，aria-expanded 同步）
  const toggle = box.querySelector('#props-toggle');
  const body = box.querySelector('#props-body');
  toggle.setAttribute('role', 'button');
  toggle.setAttribute('tabindex', '0');
  const setOpen = (open) => {
    visible = open;
    body.classList.toggle('hidden', !visible);
    toggle.textContent = `${visible ? '▾' : '▸'} 属性 (${entries.length})`;
    toggle.setAttribute('aria-expanded', String(visible));
  };
  setOpen(visible);
  toggle.addEventListener('click', () => setOpen(!visible));
  toggle.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    setOpen(!visible);
  });

  box.querySelector('#props-add').addEventListener('click', async () => {
    const key = await askText({ title: '新增属性', label: '属性名（frontmatter 键）', confirmText: '添加' });
    if (!key) return;
    if (isManaged(key)) { toast('kwey_ 前缀是 Kwey 保留字段，请换个名字', 'error'); return; }
    const data = collect();
    data[key] = '';
    buildRows(data);
  });

  box.querySelector('#props-save').addEventListener('click', async () => {
    try { await onSave(collect()); toast('属性已保存', 'success'); }
    catch (err) { toast(`属性保存失败: ${err.message}`, 'error'); }
  });

  function collect() {
    const result = {};
    for (const input of box.querySelectorAll('input[data-key]')) {
      if (isManaged(input.dataset.key)) continue;  // 管理字段不回流
      const raw = input.value.trim();
      let parsed = raw;
      if (raw === 'true') parsed = true;
      else if (raw === 'false') parsed = false;
      else if (raw !== '' && !isNaN(Number(raw)) && /^-?\d+(\.\d+)?$/.test(raw)) parsed = Number(raw);
      result[input.dataset.key] = parsed;
    }
    return result;
  }
}

export function clearProperties() {
  const box = $('#properties');
  if (box) box.innerHTML = '';
}
