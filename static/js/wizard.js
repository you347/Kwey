/* 首次启动向导：选择知识库 → 使用方式（决定扩展预设）→ 开启快照 → 模型接入（后几步都可以跳过）。
 *
 * 向导复用「选择知识库」层（splash.js 的 #picker）：第 1 步就是原有的路径输入、最近列表和文件夹选择，
 * 元素 id 保持不变。知识库打开后这一层先不收起，在同一张卡片里切换到第 2、3 步，结束时才收起。
 * 从设置页或切换器打开知识库不经过向导。界面元素全部用 createElement / textContent 创建。
 */

import { api, reportError } from './api.js';
import { state, on } from './state.js';
import { $ } from './utils.js';
import { hidePicker, showPicker, setPickerTakeOver } from './splash.js';
import { enableSnapshots, markSnapshotPrompted } from './snapshotprompt.js';
import { markVaultOpen } from './extensions.js';

const STEPS = [
  { id: 'vault', name: '选择知识库' },
  { id: 'purpose', name: '使用方式' },
  { id: 'snapshot', name: '开启快照' },
  { id: 'model', name: '模型接入' },
];

//: 与后端 app/extensions.py 的 PRESET_ENABLED 对应；核心编辑/双链/检索始终启用。
const PURPOSES = [
  { preset: 'writer', label: '写作与笔记', desc: '专注写作、双链与知识体检' },
  { preset: 'researcher', label: '研究与阅读', desc: '知识编译、RAG 问答、记忆与体检' },
  { preset: 'agent', label: 'Agent 自动化', desc: '值班审批、自动推送、插件与 AI 主题' },
];

let deps = { ensureSettings: null, openModelSettings: null };
let pickerEl = null;
let stepEls = [];
let paneEls = {};
let snapshotMain = null;
let snapshotSkip = null;
let snapshotStatus = null;
let purposeStatus = null;
let purposeButtons = [];
let takingOver = false; // 本次打开知识库由向导发起：选择层先不收起
let openSeq = 0;        // 进入第 2 步的批次号：重复的打开事件只处理最新一次

/* ------------------------------------------------------------------ 界面构建 */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** 一张步骤卡片：标题 + 引导语；说明与按钮由调用方按顺序追加。 */
function buildPane(id, title, lead) {
  const box = el('div', 'wizard__pane login__pane');
  box.id = `wizard-pane-${id}`;
  const heading = el('h1', '', title);
  heading.id = `wizard-title-${id}`;
  box.append(heading, el('p', 'login__lead', lead));
  return box;
}

function buildButton(pane, id, { primary, text }) {
  const btn = el('button', primary ? 'login__submit' : 'login__pick wizard__secondary', text);
  btn.type = 'button';
  btn.id = id;
  pane.appendChild(btn);
  return btn;
}

function build(form) {
  const steps = el('ol', 'wizard__steps');
  steps.id = 'wizard-steps';
  stepEls = STEPS.map(({ name }, i) => {
    const item = el('li', 'wizard__step');
    const num = el('span', 'wizard__step-num', String(i + 1));
    num.setAttribute('aria-hidden', 'true');
    item.append(num, el('span', 'wizard__step-name', name));
    steps.appendChild(item);
    return item;
  });
  form.insertBefore(steps, form.firstChild);

  // 第 1 步：原有的标题、最近列表、路径输入与按钮原样移入，id 不变
  const vaultPane = el('div', 'wizard__pane login__pane');
  vaultPane.id = 'wizard-pane-vault';
  while (form.lastChild && form.lastChild !== steps) {
    vaultPane.insertBefore(form.lastChild, vaultPane.firstChild);
  }
  const vaultTitle = vaultPane.querySelector('h1');
  if (vaultTitle) vaultTitle.id = 'wizard-title-vault';
  form.appendChild(vaultPane);
  paneEls.vault = vaultPane;

  const purpose = buildPane('purpose', '你主要用 Kwey 做什么？',
    '据此开启对应的扩展组；核心编辑、双链与检索始终可用。之后可在「设置 → 扩展与精简模式」随时调整或一键全开。');
  const purposeList = el('div', 'wizard__purposes');
  for (const item of PURPOSES) {
    const btn = el('button', 'login__pick wizard__purpose', `${item.label} · ${item.desc}`);
    btn.type = 'button';
    btn.dataset.wizardPurpose = item.preset;
    btn.id = `wizard-purpose-${item.preset}`;
    btn.addEventListener('click', () => { choosePurpose(item.preset).catch(reportError); });
    purposeList.appendChild(btn);
    purposeButtons.push(btn);
  }
  purposeStatus = el('p', 'login__status wizard__status');
  purposeStatus.id = 'wizard-purpose-status';
  purposeStatus.setAttribute('role', 'status');
  purpose.appendChild(purposeList);
  purpose.appendChild(purposeStatus);
  const keepDefault = buildButton(purpose, 'wizard-purpose-skip', { primary: false, text: '保持精简默认（核心 + 视图/画布）' });
  keepDefault.addEventListener('click', () => { enterSnapshotStep().catch(reportError); });
  form.appendChild(purpose);
  paneEls.purpose = purpose;

  const snapshot = buildPane('snapshot', '开启快照',
    '每次保存笔记时自动留存一个版本，误删、覆盖或改坏的内容都可以回滚。');
  const points = el('ul', 'wizard__points');
  points.append(
    el('li', '', '快照保存在这个知识库文件夹里，不会上传到任何地方'),
    el('li', '', '之后可以随时在「设置 → 快照」里关闭'),
  );
  snapshotStatus = el('p', 'login__status wizard__status');
  snapshotStatus.setAttribute('role', 'alert');
  snapshot.append(points, snapshotStatus);
  snapshotMain = buildButton(snapshot, 'wizard-snapshot-on', { primary: true, text: '开启快照（推荐）' });
  snapshotSkip = buildButton(snapshot, 'wizard-snapshot-skip', { primary: false, text: '暂不开启' });
  form.appendChild(snapshot);
  paneEls.snapshot = snapshot;

  const model = buildPane('model', '连接模型（可选）',
    '连接一个 OpenAI 兼容的模型后，可以使用聊天助手等 AI 功能。现在跳过不影响记笔记，'
    + '之后可以在「设置 → 模型接入」里随时配置。');
  buildButton(model, 'wizard-model-setup', { primary: true, text: '配置模型接入' });
  buildButton(model, 'wizard-model-skip', { primary: false, text: '跳过，开始使用' });
  form.appendChild(model);
  paneEls.model = model;
}

/* ------------------------------------------------------------------ 步骤切换 */

function focusSoon(target) {
  requestAnimationFrame(() => target?.focus({ preventScroll: true }));
}

function showStep(step) {
  const index = STEPS.findIndex((s) => s.id === step);
  STEPS.forEach(({ id }, i) => {
    paneEls[id].classList.toggle('hidden', i !== index);
    const phase = i === index ? 'current' : (i < index ? 'done' : 'todo');
    stepEls[i].dataset.state = phase;
    if (phase === 'current') stepEls[i].setAttribute('aria-current', 'step');
    else stepEls[i].removeAttribute('aria-current');
    stepEls[i].firstChild.textContent = phase === 'done' ? '✓' : String(i + 1);
  });
  pickerEl.setAttribute('aria-labelledby', `wizard-title-${step}`);
}

function showModelStep() {
  showStep('model');
  focusSoon(paneEls.model.querySelector('.login__submit'));
}

/** 收起向导，回到主界面；焦点不能留在看不见的按钮上。 */
function finish() {
  if (pickerEl.contains(document.activeElement)) document.activeElement.blur();
  hidePicker();
}

/** 应用用途预设后继续（失败不阻断：只是扩展开关，仍可在设置页调整）。 */
async function choosePurpose(preset) {
  purposeButtons.forEach((btn) => { btn.disabled = true; });
  if (purposeStatus) purposeStatus.textContent = '正在应用扩展组…';
  try {
    await api.post('/api/extensions/preset', { preset });
    // 同步前端扩展清单/开关，否则命令面板仍按旧状态隐藏刚开启的扩展命令
    await Promise.resolve(markVaultOpen()).catch(() => {});
    if (purposeStatus) purposeStatus.textContent = '已按你的选择开启扩展组';
  } catch (err) {
    if (purposeStatus) {
      purposeStatus.textContent = `应用预设失败（可在设置页调整）：${err && err.message ? err.message : '未知错误'}`;
    }
  }
  await enterSnapshotStep();
}

/** 知识库打开后先问使用方式；老库/不想改可跳过，保持当前扩展开关。 */
async function afterVaultOpened() {
  purposeButtons.forEach((btn) => { btn.disabled = false; });
  if (purposeStatus) purposeStatus.textContent = '';
  showStep('purpose');
  focusSoon(purposeButtons[0] || paneEls.purpose.querySelector('button'));
}

/** 向导弹窗里的快照步骤：已经开启快照的知识库不再询问，直接到模型步骤。 */
async function enterSnapshotStep() {
  const seq = ++openSeq;
  showStep('snapshot');
  snapshotStatus.textContent = '';
  snapshotMain.disabled = true;
  snapshotMain.textContent = '正在检查…';
  await deps.ensureSettings?.().catch(() => {});
  if (seq !== openSeq) return;
  const snapshots = (state.settings || {}).snapshots;
  if (snapshots && snapshots.enabled) {
    showModelStep();
    return;
  }
  try {
    const status = await api.get('/api/history/status');
    if (seq !== openSeq) return;
    if (!status.available) {
      snapshotStatus.textContent = '这台设备没有安装 git，暂时无法开启快照。';
      snapshotMain.textContent = '无法开启快照';
      focusSoon(snapshotSkip);
      return;
    }
  } catch (err) {
    if (seq !== openSeq) return;
    snapshotStatus.textContent = `快照状态读取失败：${err && err.message ? err.message : '未知错误'}`;
  }
  snapshotMain.disabled = false;
  snapshotMain.textContent = '开启快照（推荐）';
  focusSoon(snapshotMain);
}

async function enableFromWizard() {
  snapshotMain.disabled = true;
  snapshotMain.textContent = '正在开启…';
  // 开启失败时错误已另行提示：留在本一步，可以重试或跳过
  const enabled = await enableSnapshots({ silent: true });
  if (!enabled) {
    snapshotMain.disabled = false;
    snapshotMain.textContent = '开启快照（推荐）';
    return;
  }
  showModelStep();
}

/* ------------------------------------------------------------------ 入口 */

/**
 * 初始化向导并接入「选择知识库」层。返回是否接入成功（已打开知识库时该层已被移除，无需向导）。
 * ensureSettings：设置尚未载入时取一次（app.js 提供）；openModelSettings：打开「模型接入」设置分组。
 */
export function initWizard({ ensureSettings, openModelSettings } = {}) {
  const picker = $('#picker');
  const form = picker?.querySelector('.login__form');
  if (!form || form.querySelector('.wizard__steps')) return false;
  deps = { ensureSettings, openModelSettings };
  pickerEl = picker;
  build(form);
  picker.setAttribute('role', 'dialog');
  picker.setAttribute('aria-modal', 'true');
  showStep('vault');

  // 在选择层里打开知识库 = 向导第 1 步完成：这一层先不收起，接着进入第 2 步
  setPickerTakeOver(() => {
    takingOver = true;
    return true;
  });
  on('vault-opened', () => {
    if (!takingOver) return;
    takingOver = false;
    afterVaultOpened().catch(reportError);
  });

  snapshotMain.addEventListener('click', () => { enableFromWizard().catch(reportError); });
  // 向导里已经问过一次：选「暂不开启」后，首次保存时不再重复提示
  snapshotSkip.addEventListener('click', () => {
    markSnapshotPrompted();
    showModelStep();
  });
  $('#wizard-model-setup').addEventListener('click', () => {
    finish();
    deps.openModelSettings?.();
  });
  $('#wizard-model-skip').addEventListener('click', finish);

  // 欢迎屏的入口：重新显示选择层，回到第 1 步
  $('#btn-open-vault')?.addEventListener('click', () => {
    openSeq += 1;
    showStep('vault');
    showPicker();
  });
  return true;
}
