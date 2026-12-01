/* docx 应用内富文本编辑：contenteditable + execCommand，保存经 /api/docx 写回。
   保留基础格式（标题/加粗/列表/表格等）；原文件由服务端自动备份。 */

import { api, reportError } from './api.js';
import { toast, confirmDialog } from './utils.js';

function mkBtn(text, title, handler, primary = false) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = `btn btn--mini${primary ? ' btn--primary' : ' btn--ghost'}`;
  btn.textContent = text;
  btn.title = title || '';
  btn.addEventListener('click', handler);
  return btn;
}

function exec(command, value = null) {
  // eslint-disable-next-line no-deprecated -- WebView2/Chromium 均支持，零依赖最简富文本
  document.execCommand(command, false, value);
}

function insertTable(area) {
  const rows = 3;
  const cols = 3;
  let html = '<table class="kwey-doc__table"><tbody>';
  for (let r = 0; r < rows; r += 1) {
    html += '<tr>';
    for (let c = 0; c < cols; c += 1) html += '<td><br></td>';
    html += '</tr>';
  }
  html += '</tbody></table><p><br></p>';
  area.focus();
  exec('insertHTML', html);
}

/**
 * 在查看器 body 内打开 docx 编辑器。
 * @param {string} path vault 相对路径
 * @param {HTMLElement} body 查看器容器
 * @param {{onDone: Function}} callbacks 保存/取消后回调（重新加载预览）
 */
export async function openDocxEditor(path, body, { onDone }) {
  const data = await api.get('/api/docx', { path });
  body.innerHTML = '';

  const wrap = document.createElement('div');
  wrap.className = 'docx-editor';

  const notice = document.createElement('div');
  notice.className = 'file-viewer__notice';
  notice.textContent = '应用内编辑保留标题/加粗/列表/表格等基础格式；复杂排版请改用「外部打开」。保存前会自动备份原文件。';
  wrap.appendChild(notice);

  const area = document.createElement('div');
  area.className = 'docx-editor__area kwey-doc';
  area.contentEditable = 'true';
  area.spellcheck = false;
  area.innerHTML = data.html || '<p><br></p>';

  let dirty = false;
  let saving = false;
  area.addEventListener('input', () => { dirty = true; });

  const saveBtn = mkBtn('保存', '写回 docx（Ctrl+S）', async () => {
    if (saving) return;
    saving = true;
    saveBtn.disabled = true;
    try {
      const res = await api.put('/api/docx', { path, html: area.innerHTML, base_mtime: data.mtime });
      data.mtime = res.mtime;
      dirty = false;
      toast('已保存，原文件已自动备份', 'success');
      onDone();
    } catch (err) {
      if (err.code === 409) {
        toast('文档已被外部修改，请取消后重新打开编辑', 'error');
      } else {
        reportError(err);
      }
      saving = false;
      saveBtn.disabled = false;
    }
  }, true);

  const cancelBtn = mkBtn('取消', '放弃修改，返回预览', async () => {
    if (dirty && !(await confirmDialog('放弃未保存的修改吗？', { title: '取消编辑', confirmText: '放弃修改' }))) return;
    onDone();
  });

  const bar = document.createElement('div');
  bar.className = 'docx-editor__toolbar';
  bar.appendChild(saveBtn);
  bar.appendChild(cancelBtn);
  bar.appendChild(mkBtn('B', '加粗', () => exec('bold')));
  bar.appendChild(mkBtn('I', '斜体', () => exec('italic')));
  bar.appendChild(mkBtn('U', '下划线', () => exec('underline')));
  bar.appendChild(mkBtn('S', '删除线', () => exec('strikeThrough')));
  bar.appendChild(mkBtn('正文', '正文段落', () => exec('formatBlock', 'p')));
  bar.appendChild(mkBtn('H1', '一级标题', () => exec('formatBlock', 'h1')));
  bar.appendChild(mkBtn('H2', '二级标题', () => exec('formatBlock', 'h2')));
  bar.appendChild(mkBtn('H3', '三级标题', () => exec('formatBlock', 'h3')));
  bar.appendChild(mkBtn('• 列表', '无序列表', () => exec('insertUnorderedList')));
  bar.appendChild(mkBtn('1. 列表', '有序列表', () => exec('insertOrderedList')));
  bar.appendChild(mkBtn('引用', '引用块', () => exec('formatBlock', 'blockquote')));
  bar.appendChild(mkBtn('表格', '插入 3×3 表格', () => insertTable(area)));
  bar.appendChild(mkBtn('清除格式', '清除选区内联格式', () => exec('removeFormat')));

  // 工具条按钮不能抢走编辑器选区，否则 execCommand 作用于错误焦点
  bar.addEventListener('mousedown', (e) => {
    if (e.target.closest('button') && e.target !== saveBtn && e.target !== cancelBtn) e.preventDefault();
  });

  area.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      saveBtn.click();
    }
  });

  wrap.appendChild(bar);
  wrap.appendChild(area);
  body.appendChild(wrap);
  area.focus();
}