const log = {};
await page.setViewportSize({ width: 1440, height: 1000 });
await page.reload();
await page.waitForTimeout(2200);

// 切到图谱
await page.click('.wtab[data-demo="graph"]');
await page.waitForTimeout(1400);

log.nodes = await page.evaluate(() => document.querySelectorAll('.g-node').length);
log.edges = await page.evaluate(() => document.querySelectorAll('.g-edge').length);

const pos1 = await page.evaluate(() =>
  [...document.querySelectorAll('.g-node')].map((g) => g.getAttribute('transform'))
);

// 悬停高亮邻居
await page.hover('.g-node[data-id="plan"]');
await page.waitForTimeout(400);
log.hoverNear = await page.evaluate(() => document.querySelectorAll('.g-node.is-near').length);
log.hoverDim = await page.evaluate(() => document.querySelectorAll('.g-node.is-dim').length);
log.hoverEdges = await page.evaluate(() => document.querySelectorAll('.g-edge.is-hot').length);
await page.locator('.demo-graph').screenshot({ path: 'C:/Users/Lenovo/AppData/Local/Temp/g-hover.png' });

// 拖拽一个节点
const box = await page.locator('.g-node[data-id="cards"]').boundingBox();
await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
await page.mouse.down();
await page.mouse.move(box.x + 90, box.y + 70, { steps: 12 });
await page.mouse.up();
await page.waitForTimeout(700);

const pos2 = await page.evaluate(() =>
  [...document.querySelectorAll('.g-node')].map((g) => g.getAttribute('transform'))
);
log.dragChanged = pos1[1] !== pos2[1];
log.dragNoNavigate = await page.evaluate(() => document.querySelector('.demo-panel[data-panel="graph"]').classList.contains('is-live'));
await page.locator('.demo-graph').screenshot({ path: 'C:/Users/Lenovo/AppData/Local/Temp/g-drag.png' });

// 点击节点应切回笔记视图并渲染对应笔记
await page.click('.g-node[data-id="deep"]');
await page.waitForTimeout(600);
log.clickSwitch = await page.evaluate(() => document.querySelector('.demo-panel[data-panel="note"]').classList.contains('is-live'));
log.clickTitle = await page.textContent('#demo-title');
log.treeOpen = await page.evaluate(() => document.querySelector('#demo-tree li.is-open')?.dataset.note);
await page.locator('.window').screenshot({ path: 'C:/Users/Lenovo/AppData/Local/Temp/g-note-deep.png' });

// 正文双链跳转
await page.click('#demo-body [data-goto]');
await page.waitForTimeout(500);
log.linkTitle = await page.textContent('#demo-title');

// 文件树点击
await page.click('#demo-tree li[data-note="idea"]');
await page.waitForTimeout(400);
log.treeTitle = await page.textContent('#demo-title');

// 键盘操作图谱节点
await page.click('.wtab[data-demo="graph"]');
await page.waitForTimeout(400);
await page.focus('.g-node[data-id="milestone"]');
await page.keyboard.press('Enter');
await page.waitForTimeout(500);
log.kbdTitle = await page.textContent('#demo-title');

return JSON.stringify(log, null, 1);
