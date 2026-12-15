import test from 'node:test';
import assert from 'node:assert/strict';

import { visibleColumns, groupRows, typeLabel, formatValue } from '../../static/js/bases-logic.js';

test('visibleColumns：隐藏列生效，但至少保留第一列', () => {
  const cols = [{ key: 'title' }, { key: 'status' }, { key: 'due' }];
  assert.deepEqual(visibleColumns(cols, new Set()).map((c) => c.key), ['title', 'status', 'due']);
  assert.deepEqual(visibleColumns(cols, new Set(['status'])).map((c) => c.key), ['title', 'due']);
  assert.deepEqual(visibleColumns(cols, new Set(['title', 'status', 'due'])).map((c) => c.key), ['title']);
});

test('groupRows：未定义分组时单桶', () => {
  const rows = [{ path: 'a.md', values: {} }];
  assert.deepEqual(groupRows({ rows }), [{ label: null, rows }]);
});

test('groupRows：空值归入「（空）」，数组 join，顺序以 result.groups 为准', () => {
  const rows = [
    { path: 'a.md', values: { status: 'doing' } },
    { path: 'b.md', values: { status: null } },
    { path: 'c.md', values: { status: 'done' } },
    { path: 'd.md', values: { status: 'doing' } },
    { path: 'e.md', values: { status: ['x', 'y'] } },
  ];
  const result = {
    group_by: 'status',
    groups: [{ label: 'doing' }, { label: 'done' }, { label: '（空）' }, { label: 'x, y' }],
    rows,
  };
  const grouped = groupRows(result);
  assert.deepEqual(grouped.map((g) => g.label), ['doing', 'done', '（空）', 'x, y']);
  assert.equal(grouped[0].rows.length, 2);
  assert.equal(grouped[1].rows[0].path, 'c.md');
});

test('typeLabel / formatValue：各类型显示', () => {
  assert.equal(typeLabel('number'), '#');
  assert.equal(typeLabel('unknown'), '');

  assert.equal(formatValue(null, 'text'), '');
  assert.equal(formatValue(undefined, 'text'), '');
  assert.equal(formatValue('', 'text'), '');
  assert.equal(formatValue(['a', 'b'], 'list'), 'a, b');
  assert.equal(formatValue('2026-12-15T10:30:00+08:00', 'date'), '2026-12-15 10:30');
  assert.equal(formatValue(3, 'number'), '3');
  assert.equal(formatValue(3.14159, 'number'), '3.142');
  assert.equal(formatValue(true, 'checkbox'), '是');
  assert.equal(formatValue(false, 'checkbox'), '否');
  assert.equal(formatValue('hello', 'text'), 'hello');
});
