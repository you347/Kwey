/* 首次保存前提示开启快照。
 *
 * 快照默认关闭：被覆盖的笔记没有历史可以回滚。用户第一次保存笔记时，如果当前知识库没有开启快照，
 * 这里给出一次性的提示，带「开启快照」和「暂不」两个选择。提示只是右下角的一条通知，不抢焦点，
 * 不影响继续输入。同一个知识库只提示一次（按知识库路径记在 localStorage），重新打开后不再出现。
 */

import { api, reportError } from './api.js';
import { state } from './state.js';
import { toast } from './utils.js';

const KEY = 'kwey.snapshot-prompted'; // 已提示过的知识库路径列表
const PROMPT_MS = 15000;
let vaultPath = null;

/** 记录当前知识库的路径（app.js 在知识库就绪后调用；切换知识库后重新调用）。 */
export function setPromptVault(path) {
  vaultPath = typeof path === 'string' ? path : null;
}

function prompted() {
  if (!vaultPath) return true; // 不知道是哪个知识库时不提示
  try {
    const list = JSON.parse(localStorage.getItem(KEY) || '[]');
    return Array.isArray(list) && list.includes(vaultPath);
  } catch {
    return false;
  }
}

function markPrompted() {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) || '[]');
    const next = (Array.isArray(list) ? list : []).filter((p) => p !== vaultPath);
    next.push(vaultPath);
    localStorage.setItem(KEY, JSON.stringify(next.slice(-50)));
  } catch { /* 存不住就下次再提示一次，不影响使用 */ }
}

/** 把当前知识库记为「已经提示过」：首次保存时不再弹提示。 */
export function markSnapshotPrompted() {
  markPrompted();
}

/** 开启快照并同步内存里的设置。成功返回 true；失败时已提示，返回 false。 */
export async function enableSnapshots({ silent = false } = {}) {
  try {
    state.settings = await api.put('/api/settings', { snapshots: { enabled: true, auto_commit: true } });
    if (!silent) {
      toast('已开启 git 快照：之后每次保存都会自动留存一个版本，可在「快照时间线」回滚', 'success', 4200);
    }
    return true;
  } catch (err) {
    reportError(err);
    return false;
  }
}

/** 保存成功后调用。需要提示时弹出一次；是否提示只取决于本次使用前已有的状态，不额外发请求。 */
export function promptAfterSave() {
  if (!state.doc || prompted()) return;
  const snapshots = state.settings && state.settings.snapshots;
  if (snapshots && snapshots.enabled) return;
  markPrompted();
  toast('这篇笔记已保存。当前知识库没有开启快照，被覆盖的内容无法回滚。', 'info', PROMPT_MS, [
    { label: '开启快照', primary: true, onClick: enableSnapshots },
    { label: '暂不' },
  ]);
}
