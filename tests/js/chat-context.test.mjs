import test from 'node:test';
import assert from 'node:assert/strict';

import {
  parentDir, baseName, resolveChatContext, effectiveChatContext, nextChatContext,
} from '../../static/js/chat-context.js';

test('parentDir / baseName：正反斜杠与尾斜杠', () => {
  assert.equal(parentDir('notes/work/a.md'), 'notes/work');
  assert.equal(parentDir('a.md'), '');
  assert.equal(parentDir('notes\\work\\a.md'), 'notes/work');
  assert.equal(parentDir('notes/work/'), 'notes');
  assert.equal(parentDir(''), '');

  assert.equal(baseName('notes/work/a.md'), 'a.md');
  assert.equal(baseName('notes/work/'), 'work');
  assert.equal(baseName('a.md'), 'a.md');
});

test('resolveChatContext：dir 固定 dir，note 按 scope 决定', () => {
  assert.equal(resolveChatContext(null), null);
  assert.equal(resolveChatContext({ path: null }), null);
  assert.deepEqual(resolveChatContext({ path: 'notes', kind: 'dir', scope: 'note' }), { path: 'notes', kind: 'dir' });
  assert.deepEqual(
    resolveChatContext({ path: 'notes/work/a.md', kind: 'note', scope: 'dir' }),
    { path: 'notes/work', kind: 'dir' },
  );
  assert.deepEqual(
    resolveChatContext({ path: 'root.md', kind: 'note', scope: 'dir' }),
    { path: 'root.md', kind: 'note' },
  );
  assert.deepEqual(
    resolveChatContext({ path: 'notes/work/a.md', kind: 'note', scope: 'note' }),
    { path: 'notes/work/a.md', kind: 'note' },
  );
});

test('effectiveChatContext：muted 关闭上下文', () => {
  const ctx = { path: 'notes/a.md', kind: 'note', scope: 'note', muted: true };
  assert.equal(effectiveChatContext(ctx), null);
  assert.equal(effectiveChatContext(null), null);
  assert.deepEqual(effectiveChatContext({ ...ctx, muted: false }), { path: 'notes/a.md', kind: 'note' });
});

test('nextChatContext：跨目录回本篇，同目录保留文件夹范围', () => {
  assert.equal(nextChatContext(null, ''), null);

  const first = nextChatContext(null, 'notes/work/a.md', 'note');
  assert.deepEqual(first, { path: 'notes/work/a.md', kind: 'note', scope: 'note', muted: false });

  const toDir = nextChatContext(first, 'notes/work', 'dir');
  assert.equal(toDir.kind, 'dir');
  assert.equal(toDir.scope, 'dir');

  const sameDir = nextChatContext(first, 'notes/work/b.md', 'note');
  assert.equal(sameDir.scope, 'note');

  const dirScoped = { path: 'notes/work/a.md', kind: 'note', scope: 'dir', muted: false };
  assert.equal(nextChatContext(dirScoped, 'notes/work/b.md', 'note').scope, 'dir');
  assert.equal(nextChatContext(dirScoped, 'notes/other/b.md', 'note').scope, 'note');
});
