/* Bases 视图的纯数据逻辑（从 bases.js 抽出）：列可见性、分组、单元格格式化。
 *
 * 只依赖入参，不触碰 DOM / bs 状态，可在 Node 中直接单测
 * （tests/js/bases-logic.test.mjs）。bases.js 只负责渲染与事件。
 */

/** 当前可见列（hidden 只影响本会话显示，不改视图定义）；至少保留一列，避免整张表变空。 */
export function visibleColumns(cols, hidden) {
  const list = cols.filter((col) => !hidden.has(col.key));
  return list.length ? list : cols.slice(0, 1);
}

/** 分组：按 group_by 列的原始值分桶；label 顺序以 result.groups 为准，未知标签排最后。 */
export function groupRows(result) {
  if (!result.group_by || !result.groups || !result.groups.length) {
    return [{ label: null, rows: result.rows }];
  }
  const buckets = new Map();
  for (const row of result.rows) {
    const raw = row.values[result.group_by];
    const label = raw === null || raw === undefined || raw === '' || (Array.isArray(raw) && !raw.length)
      ? '（空）'
      : Array.isArray(raw) ? raw.join(', ') : String(raw);
    if (!buckets.has(label)) buckets.set(label, []);
    buckets.get(label).push(row);
  }
  const order = new Map((result.groups || []).map((g, index) => [g.label, index]));
  return [...buckets.entries()]
    .sort((a, b) => (order.get(a[0]) ?? 99) - (order.get(b[0]) ?? 99))
    .map(([label, rows]) => ({ label, rows }));
}

export function typeLabel(type) {
  return { number: '#', date: '📅', checkbox: '☑', list: '⋯', text: 'Aa' }[type] || '';
}

export function formatValue(value, type) {
  if (value === null || value === undefined || value === '') return '';
  if (Array.isArray(value)) return value.join(', ');
  if (type === 'date' && typeof value === 'string') return value.slice(0, 16).replace('T', ' ');
  if (type === 'number' && typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000);
  }
  if (typeof value === 'boolean') return value ? '是' : '否';
  return String(value);
}
