import test from 'node:test';
import assert from 'node:assert/strict';

import {
  clamp, computeNodeBounds, computeFit, zoomTransform, screenToWorldPoint,
  rectsIntersect, extractLinkTargets, freeCardPosition,
} from '../../static/js/canvas-geometry.js';

test('computeNodeBounds / computeFit：空画布回默认，单节点居中', () => {
  assert.deepEqual(computeNodeBounds([]), { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity, w: 1, h: 1 });
  assert.deepEqual(computeFit([], 1000, 800, 0.2, 2.5), { scale: 1, tx: 40, ty: 40 });

  const fit = computeFit([{ x: 0, y: 0, width: 200, height: 100 }], 1000, 800, 0.2, 2.5);
  assert.ok(fit.scale > 1 && fit.scale <= 1.25);
  assert.ok(fit.tx > 0 && fit.ty > 0);
});

test('zoomTransform / screenToWorldPoint / rectsIntersect', () => {
  assert.equal(zoomTransform(2, 0, 0, 1, 0, 0, 0.2, 2.5), null);
  const z = zoomTransform(1, 10, 20, 2, 100, 100, 0.2, 2.5);
  assert.deepEqual(z, { scale: 2, tx: -80, ty: -60 });

  assert.deepEqual(screenToWorldPoint(60, 80, 10, 20, 0, 0, 2), { x: 25, y: 30 });
  assert.equal(rectsIntersect({ x: 0, y: 0, w: 10, h: 10 }, { x: 10, y: 0, w: 5, h: 5 }), false);
  assert.equal(rectsIntersect({ x: 0, y: 0, w: 10, h: 10 }, { x: 9, y: 9, w: 5, h: 5 }), true);
  assert.equal(clamp(5, 0, 3), 3);
});

test('extractLinkTargets：别名 / 锚点 / 路径 / 大小写归一', () => {
  const names = extractLinkTargets(
    '见 [[读书计划]]、[[notes/工作/周报.md|周报]]、[[笔记#章节]]、[[notes/a/b]] 与 [[ 重复 ]]',
  );
  assert.deepEqual([...names].sort(), ['b', '周报', '笔记', '读书计划', '重复'].sort());
  assert.equal(extractLinkTargets('没有链接').size, 0);
  assert.equal(extractLinkTargets(null).size, 0);
});

test('freeCardPosition：不重叠原位；重叠时错开且仍不与已有卡片重叠', () => {
  const nodes = [{ x: 100, y: 100, width: 240, height: 120 }];
  assert.deepEqual(freeCardPosition(100, 100, 240, 120, []), { x: 100, y: 100 });
  assert.deepEqual(freeCardPosition(0, 0, 100, 60, nodes), { x: 0, y: 0 });

  const pos = freeCardPosition(100, 100, 240, 120, nodes);
  assert.notDeepEqual(pos, { x: 100, y: 100 });
  const overlap = (px, py) => nodes.some((n) => (
    px < n.x + n.width && px + 240 > n.x && py < n.y + n.height && py + 120 > n.y
  ));
  assert.equal(overlap(pos.x, pos.y), false);
});
