/* 知识库（vault）切换：登录/注册选择的本地文件夹即知识库最高根目录。
 * 产品语义：根目录之外不可达，不提供「返回上一级」；切换只能重新选择另一个根文件夹。
 * 打开前先 /api/vault/inspect 预检文件规模，扫描在后端线程池执行，界面保持可响应。 */

import { api, reportError } from './api.js';
import { emit } from './state.js';
import { confirmDialog, toast } from './utils.js';
import { askText } from './dialog.js';
import { showContextMenu } from './contextmenu.js';
import { activatePanel } from './shell.js';

let switching = false;

async function currentVaultPath() {
  try {
    const health = await api.get('/api/health');
    return health.vault || null;
  } catch {
    return null;
  }
}

function setBusy(busy) {
  const trigger = document.querySelector('#vault-switch');
  if (!trigger) return;
  trigger.disabled = busy;
  trigger.classList.toggle('is-busy', busy);
}

/** 打开知识库根文件夹（force 仅用于用户已确认的大目录）。 */
export async function switchVault(path, { force = false } = {}) {
  if (!path || switching) return;
  switching = true;
  setBusy(true);
  const pending = toast('正在打开并扫描知识库，文件较多时需要一段时间…', 'info', 120000);
  try {
    const info = await api.post('/api/vault/open', { path, force });
    toast(`已登录知识库：${info.name}`, 'success');
    emit('vault-opened', info);
  } catch (err) {
    if (err && err.code === 409 && !force) {
      const ok = await confirmDialog(`${err.message}\n\n仍然打开吗？`, {
        title: '选择知识库根文件夹',
        danger: true,
        confirmText: '仍然打开',
      });
      if (ok) {
        switching = false;
        setBusy(false);
        pending?.remove();
        return switchVault(path, { force: true });
      }
    } else {
      reportError(err);
    }
  } finally {
    pending?.remove();
    switching = false;
    setBusy(false);
  }
}

/** 预检 + 确认后切换；非现有知识库（无 .kwey）都要用户确认。 */
async function confirmAndSwitch(path, title = '选择知识库根文件夹') {
  const check = await api.post('/api/vault/inspect', { path });
  if (check.is_root) {
    toast('不能把磁盘根目录作为知识库，请选择具体的笔记文件夹', 'error');
    return;
  }
  const heavy = Boolean(check.truncated);
  if (!check.has_kwey) {
    const countText = heavy ? `超过 ${check.limit}` : `约 ${check.file_count}`;
    const extra = heavy
      ? '文件很多，首次扫描可能较慢，并会在该目录生成 .kwey 索引。'
      : '将在该目录生成 .kwey 索引。';
    const ok = await confirmDialog(
      `「${path}」将作为新的知识库根目录（最高层级，之后不可返回其上级），并建立索引（${countText} 个文件）。${extra}`,
      { title, confirmText: '设为根目录', danger: heavy },
    );
    if (!ok) return;
  }
  await switchVault(path, { force: !check.has_kwey && heavy });
}

/** 选择另一个本地文件夹作为知识库根目录（桌面版弹系统选择框，浏览器版手动输入）。 */
export async function openVaultPicker() {
  const bridge = window.pywebview && window.pywebview.api;
  let path = null;
  if (bridge && typeof bridge.pick_folder === 'function') {
    try {
      path = await bridge.pick_folder();
    } catch {
      return;
    }
  } else {
    path = await askText({
      title: '选择知识库根文件夹',
      label: '输入文件夹绝对路径（该文件夹将成为知识库最高层级）',
      placeholder: 'D:/我的笔记',
      confirmText: '设为根目录',
    });
  }
  if (path) await confirmAndSwitch(path);
}

export function initVaultSwitch() {
  const trigger = document.querySelector('#vault-switch');
  if (!trigger) return;
  trigger.addEventListener('click', async () => {
    if (switching) return;
    const rect = trigger.getBoundingClientRect();
    const current = await currentVaultPath();
    const items = [
      { label: '知识库面板（最近 20 个）', icon: 'i-vault', run: () => activatePanel('left', 'vaults') },
      { label: '切换知识库（选择根文件夹）…', icon: 'i-folder-open', run: () => { openVaultPicker().catch(reportError); } },
    ];
    if (current) {
      items.push({ sep: true }, { label: '重新载入当前知识库', icon: 'i-restore', run: () => { switchVault(current).catch(reportError); } });
    }
    showContextMenu(rect.left, rect.bottom + 6, items);
  });
}