import test from 'node:test';
import assert from 'node:assert/strict';

import { pseudoRandom, clamp, graphTopFolder, truncate } from '../../static/js/graph-layout.js';

test('graphTopFolder：取顶层目录，根级文件回标记', () => {
  assert.equal(graphTopFolder('notes/work/a.md'), 'notes');
  assert.equal(graphTopFolder('a.md'), '__root__');
  assert.equal(graphTopFolder('notes\\a.md', 'ROOT'), 'notes');
  assert.equal(graphTopFolder('', 'ROOT'), 'ROOT');
  assert.equal(graphTopFolder(null), '__root__');
});

test('truncate：超长加省略号，null 安全', () => {
  assert.equal(truncate('abcdef', 4), 'abcd…');
  assert.equal(truncate('abcd', 4), 'abcd');
  assert.equal(truncate(null, 3), '');
});

test('pseudoRandom / clamp：确定性与边界', () => {
  assert.equal(pseudoRandom(7), pseudoRandom(7));
  const v = pseudoRandom(42);
  assert.ok(v >= 0 && v < 1);
  assert.equal(clamp(5, 0, 3), 3);
  assert.equal(clamp(-1, 0, 3), 0);
  assert.equal(clamp(5, 10, 0), 5);
});
