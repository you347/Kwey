import test from 'node:test';
import assert from 'node:assert/strict';

import {
  MAX_DIFF_ROWS, RECIPE_META, recipeLabel, fmtTime, isExpired,
  scheduleText, scheduleWindow, windowSegments, scheduleWindowText,
  opsBudgetText, modelBudgetText, usageText, splitLines, lineDiff,
} from '../../static/js/duty/format.js';

test('recipeLabel：已知返回中文标签，未知/空回退', () => {
  assert.equal(recipeLabel('inbox_duty'), RECIPE_META.inbox_duty.label);
  assert.equal(recipeLabel('custom_recipe'), 'custom_recipe');
  assert.equal(recipeLabel(null), '未知职责');
});

test('fmtTime：秒/毫秒时间戳等价、非法值原样返回', () => {
  assert.equal(fmtTime(1700000000), fmtTime(1700000000000));
  assert.equal(fmtTime(null), '');
  assert.equal(fmtTime(''), '');
  assert.equal(fmtTime('not-a-time'), 'not-a-time');
  assert.match(fmtTime('2026-12-15T10:30:00'), /^2026-12-15 10:30$/);
});

test('isExpired：过去为 true，未来/空为 false', () => {
  assert.equal(isExpired('2000-01-01T00:00:00Z'), true);
  assert.equal(isExpired('2999-01-01T00:00:00Z'), false);
  assert.equal(isExpired(''), false);
  assert.equal(isExpired(null), false);
});

test('scheduleText：手动 / 每日 / 每周', () => {
  assert.equal(scheduleText(null), '仅手动');
  assert.equal(scheduleText({ kind: 'manual' }), '仅手动');
  assert.equal(scheduleText({ kind: 'daily', at: '09:00' }), '每日 09:00');
  assert.equal(scheduleText({ kind: 'weekly', weekday: 2, at: '08:30' }), '每周三 08:30');
  assert.equal(scheduleText('每天'), '每天');
  assert.equal(scheduleText({ kind: 'custom' }), 'custom');
});

test('scheduleWindow / windowSegments：正常时段与跨午夜', () => {
  assert.deepEqual(scheduleWindow({ window: { start: '09:00', end: '12:00' } }), { start: 540, end: 720 });
  assert.deepEqual(scheduleWindow({ window: { start: '22:00', end: '06:30' } }), { start: 1320, end: 390 });
  assert.equal(scheduleWindow({ window: { start: '09:00', end: '09:00' } }), null);
  assert.equal(scheduleWindow({ window: { start: '25:00', end: '06:00' } }), null);
  assert.equal(scheduleWindow(null), null);

  assert.deepEqual(windowSegments({ window: { start: '09:00', end: '12:00' } }), [[540, 720]]);
  assert.deepEqual(windowSegments({ window: { start: '22:00', end: '06:30' } }), [[1320, 1440], [0, 390]]);
  assert.deepEqual(windowSegments({}), []);
});

test('scheduleWindowText：展示原样时段', () => {
  assert.equal(scheduleWindowText({ window: { start: '22:00', end: '06:30' } }), '22:00–06:30');
  assert.equal(scheduleWindowText({}), '');
});

test('预算文案：操作预算 / 模型预算 / 模型用量', () => {
  assert.equal(opsBudgetText({ max_ops: 3, max_files: 5 }), '≤3 项/轮 · ≤5 文件');
  assert.equal(opsBudgetText({}), '默认');
  assert.equal(opsBudgetText(null), '默认');

  assert.equal(
    modelBudgetText({ max_model_calls: 2, max_model_input_chars: 8000, max_cost_cents: 100 }),
    '最多 2 次调用，输入合计 ≤8000 字符，金额上限 ¥1.00',
  );
  assert.equal(modelBudgetText({}), '未设置');

  assert.equal(usageText(null, null), '');
  assert.equal(
    usageText(
      { calls: 1, input_chars: 200, prompt_tokens: 10, completion_tokens: 20, cost: 0.0123 },
      { max_model_calls: 2, max_model_input_chars: 1000, max_cost_cents: 100 },
    ),
    '模型调用 1/2 次 · 模型输入 200/1000 字符 · token 入 10 / 出 20 · 费用 ¥0.0123 / 上限 ¥1.00',
  );
});

test('splitLines / lineDiff：统一换行、增删统计与上下文裁剪', () => {
  assert.deepEqual(splitLines('a\r\nb\rc'), ['a', 'b', 'c']);
  assert.deepEqual(splitLines(null), ['']);

  const diff = lineDiff('a\nb\nc', 'a\nx\nc');
  assert.equal(diff.added, 1);
  assert.equal(diff.removed, 1);
  assert.equal(diff.truncated, false);
  assert.equal(diff.rows.find((r) => r.type === 'del').text, 'b');
  assert.equal(diff.rows.find((r) => r.type === 'add').text, 'x');

  const same = lineDiff('a\nb', 'a\nb');
  assert.equal(same.added + same.removed, 0);

  const before = Array.from({ length: 600 }, (_, i) => `b${i}`).join('\n');
  const after = Array.from({ length: 600 }, (_, i) => `a${i}`).join('\n');
  const big = lineDiff(before, after);
  assert.equal(big.truncated, true);
  assert.ok(big.added + big.removed > MAX_DIFF_ROWS);
  assert.equal(big.rows.length, MAX_DIFF_ROWS);
});
