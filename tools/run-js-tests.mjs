/* 发现并运行 tests/js/*.test.mjs（Node 内置 node:test）。
 * 显式传文件列表，兼容 Node 20（--test 的 glob/目录参数在 Windows 旧版不可靠）。
 */

import { readdir } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const DIR = path.join(ROOT, 'tests', 'js');
const files = (await readdir(DIR)).filter((f) => f.endsWith('.test.mjs')).sort()
  .map((f) => path.join('tests', 'js', f));

if (!files.length) {
  console.error('tests/js 下没有 *.test.mjs');
  process.exit(1);
}
const result = spawnSync(process.execPath, ['--test', ...files], { cwd: ROOT, stdio: 'inherit' });
process.exit(result.status ?? 1);
