/* 图片基础编辑（旋转/翻转/裁剪）与本地 OCR 结果面板。
   所有写回走 /api/image/transform（覆盖原图，服务端自动备份 + mtime 乐观锁）。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { basename, dirname, toast } from './utils.js';

const EDITABLE = new Set(['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tif', 'tiff']);

function mkBtn(text, title, handler) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'btn btn--mini btn--ghost';
  btn.textContent = text;
  btn.title = title || '';
  btn.addEventListener('click', handler);
  return btn;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('已复制到剪贴板', 'success');
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    toast('已复制到剪贴板', 'success');
  }
}

/** OCR 结果面板：复制 / 生成笔记（纳入全文检索）/ 关闭。 */
function showOcrPanel(body, path, result) {
  body.querySelector('.ocr-panel')?.remove();
  const panel = document.createElement('div');
  panel.className = 'ocr-panel';

  const head = document.createElement('div');
  head.className = 'ocr-panel__head';
  const title = document.createElement('span');
  title.textContent = `识别结果 · ${result.line_count} 行 · ${result.elapsed_ms}ms${result.cached ? ' · 缓存' : ''}`;
  head.appendChild(title);

  const area = document.createElement('textarea');
  area.className = 'ocr-panel__text';
  area.readOnly = true;
  area.value = result.text || '';

  const actions = document.createElement('div');
  actions.className = 'ocr-panel__actions';
  actions.appendChild(mkBtn('复制', '复制全部识别文本', () => copyText(area.value)));
  actions.appendChild(mkBtn('重新识别', '忽略缓存重新识别', () => runOcr(body, path, true)));
  actions.appendChild(mkBtn('生成笔记', '生成同名 .ocr.md 笔记，纳入全文检索', async () => {
    if (!area.value.trim()) { toast('没有识别到文字', 'error'); return; }
    const dir = dirname(path);
    const stem = basename(path).replace(/\.[^.]+$/, '');
    const content = `# ${stem} OCR 提取\n\n来源图片：![[${path}]]\n\n${area.value}\n`;
    for (let i = 0; i < 20; i += 1) {
      const name = i === 0 ? `${stem}.ocr.md` : `${stem}.ocr (${i}).md`;
      const target = dir ? `${dir}/${name}` : name;
      try {
        await api.post('/api/note', { path: target, content });
        toast(`已生成笔记：${target}`, 'success');
        emit('tree-refresh');
        emit('open-note', target);
        return;
      } catch (err) {
        if (err.code !== 409) { reportError(err); return; }
      }
    }
    toast('同名笔记过多，请先清理', 'error');
  }));
  actions.appendChild(mkBtn('关闭', '', () => panel.remove()));

  panel.appendChild(head);
  panel.appendChild(area);
  panel.appendChild(actions);
  body.appendChild(panel);
  if (!result.text) toast('未识别到文字', 'info');
}

async function runOcr(body, path, refresh = false) {
  const existing = body.querySelector('.ocr-panel');
  if (existing && !refresh) { existing.remove(); return; }
  let hint = body.querySelector('.ocr-loading');
  if (!hint) {
    hint = document.createElement('div');
    hint.className = 'file-viewer__hint ocr-loading';
    hint.textContent = '正在本地识别文字（首次需加载模型）…';
    body.appendChild(hint);
  }
  try {
    const result = await api.post('/api/image/ocr', { path, refresh });
    hint.remove();
    showOcrPanel(body, path, result);
  } catch (err) {
    hint.remove();
    reportError(err);
  }
}

/** 裁剪模式：在图片上拖拽框选，坐标按显示比例换算回原图像素。返回 cleanup。 */
function startCrop(body, img, onApply, onDone) {
  const wrap = document.createElement('div');
  wrap.className = 'crop-wrap';
  img.parentNode.insertBefore(wrap, img);
  wrap.appendChild(img);

  const selection = document.createElement('div');
  selection.className = 'crop-selection hidden';
  wrap.appendChild(selection);

  const bar = document.createElement('div');
  bar.className = 'file-viewer__imagebar crop-bar';
  const info = document.createElement('span');
  info.className = 'file-viewer__zoom';
  info.textContent = '在图片上拖拽框选裁剪区域';
  bar.appendChild(info);

  let rect = null;
  let start = null;
  let finished = false;

  function cleanup() {
    if (finished) return;
    finished = true;
    window.removeEventListener('mousemove', onMove);
    window.removeEventListener('mouseup', onUp);
    bar.remove();
    selection.remove();
    if (wrap.parentNode) {
      wrap.parentNode.insertBefore(img, wrap);
      wrap.remove();
    }
    onDone();
  }

  bar.appendChild(mkBtn('应用裁剪', '按选区裁剪并覆盖原图（自动备份）', () => {
    if (!rect || rect.w < 5 || rect.h < 5) { toast('请先拖拽框选裁剪区域', 'error'); return; }
    const scaleX = (img.naturalWidth || img.clientWidth) / img.clientWidth;
    const scaleY = (img.naturalHeight || img.clientHeight) / img.clientHeight;
    const params = {
      x: Math.max(0, Math.round(rect.x * scaleX)),
      y: Math.max(0, Math.round(rect.y * scaleY)),
      width: Math.max(1, Math.round(rect.w * scaleX)),
      height: Math.max(1, Math.round(rect.h * scaleY)),
    };
    const current = rect;
    cleanup();
    onApply('crop', current);
  }));
  bar.appendChild(mkBtn('取消', '退出裁剪模式', cleanup));
  body.insertBefore(bar, wrap);

  function onMove(e) {
    if (!start) return;
    const { bounds } = start;
    const x1 = Math.max(0, Math.min(start.x, bounds.width));
    const y1 = Math.max(0, Math.min(start.y, bounds.height));
    const x2 = Math.max(0, Math.min(e.clientX - bounds.left, bounds.width));
    const y2 = Math.max(0, Math.min(e.clientY - bounds.top, bounds.height));
    rect = {
      x: Math.min(x1, x2),
      y: Math.min(y1, y2),
      w: Math.abs(x2 - x1),
      h: Math.abs(y2 - y1),
    };
    const wrapBounds = wrap.getBoundingClientRect();
    selection.style.left = `${rect.x + bounds.left - wrapBounds.left}px`;
    selection.style.top = `${rect.y + bounds.top - wrapBounds.top}px`;
    selection.style.width = `${rect.w}px`;
    selection.style.height = `${rect.h}px`;
    info.textContent = `选区 ${Math.round(rect.w)} × ${Math.round(rect.h)}（显示像素）`;
  }
  function onUp() { start = null; }

  wrap.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const bounds = img.getBoundingClientRect();
    start = { x: e.clientX - bounds.left, y: e.clientY - bounds.top, bounds };
    selection.classList.remove('hidden');
  });
  window.addEventListener('mousemove', onMove);
  window.addEventListener('mouseup', onUp);
  return cleanup;
}

/**
 * 给图片查看器工具条追加编辑/OCR 能力。
 * @param {{bar: HTMLElement, body: HTMLElement, img: HTMLImageElement, path: string,
 *          data: object, onChanged: Function}} ctx
 */
export function bindImageTools({ bar, body, img, path, data, onChanged }) {
  let busy = false;

  async function apply(op, params) {
    if (busy) return;
    busy = true;
    try {
      await api.post('/api/image/transform', { path, op, params, base_mtime: data.mtime });
      toast('已保存，原图已自动备份', 'success');
      onChanged();
    } catch (err) {
      if (err.code === 409) toast('图片已被外部修改，请刷新后重试', 'error');
      else reportError(err);
    } finally {
      busy = false;
    }
  }

  if (EDITABLE.has(String(data.format || '').toLowerCase())) {
    bar.appendChild(mkBtn('旋转', '顺时针旋转 90°（覆盖原图，自动备份）', () => apply('rotate', { angle: 90 })));
    bar.appendChild(mkBtn('翻转', '水平镜像翻转（覆盖原图，自动备份）', () => apply('flip', { direction: 'horizontal' })));
    let cropping = null;
    bar.appendChild(mkBtn('裁剪', '拖拽框选区域裁剪（覆盖原图，自动备份）', () => {
      if (cropping) return;
      cropping = startCrop(body, img, apply, () => { cropping = null; });
    }));
  }
  if (String(data.format || '').toLowerCase() !== 'svg') {
    bar.appendChild(mkBtn('提取文字', '本地离线 OCR（不联网），结果可复制或生成笔记', () => runOcr(body, path)));
  }
}