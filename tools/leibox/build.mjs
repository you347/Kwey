/* LeiBox 组件打包：src/<slug>/ → static/js/leibox/<slug>.js（无依赖 ESM，浏览器直接 import）。
 *
 * 用法（在 tools/leibox 目录内）：
 *   npm install
 *   npm run build            # 全部组件
 *   npm run build -- pixel-toggle   # 只打一个
 *
 * 产物已提交进仓库，Kwey 运行时不需要 Node/npm。升级组件时：
 *   node ../..\..\.agents\skills\leibox\scripts\leibox.mjs pull <slug> --framework vanilla --out tools/leibox/src/<slug>
 *   npm run build -- <slug>
 *
 * 约束：
 * - 每个产物统一导出 `mount(target, options)`，与 static/js/leibox/index.js 的约定一致；
 * - 保留源码里的许可与署名注释（legalComments: 'eof'）；
 * - 组件源码内的 import 指向 ./motion-runtime（TS），esbuild 负责转译并内联。
 */

import { build } from 'esbuild';
import { readdir, writeFile, mkdir } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, 'src');
const OUT = path.resolve(HERE, '..', '..', 'static', 'js', 'leibox');

/** slug → 引擎导出名（每个组件的 vanilla 引擎都暴露一个 mountXxx）。 */
const EXPORTS = {
  'ai-generating': 'mountAiImageGeneration',
  'pixel-toggle': 'mountPixelToggle',
  'tactile-push-button': 'mountTactilePushButton',
  'thinking-orbs': 'mountThinkingOrbs',
  'liquid-metal': 'mountLiquidMetal',
};

const only = process.argv.slice(2);
const slugs = (await readdir(SRC, { withFileTypes: true }))
  .filter((d) => d.isDirectory())
  .map((d) => d.name)
  .filter((slug) => EXPORTS[slug] && (!only.length || only.includes(slug)));

if (!slugs.length) {
  console.error('没有可打包的组件（检查 src/ 与 EXPORTS 表）');
  process.exit(1);
}

await mkdir(OUT, { recursive: true });

for (const slug of slugs) {
  const dir = path.join(SRC, slug);
  const engine = (await readdir(dir)).find((f) => f.endsWith('Engine.js'));
  if (!engine) {
    console.error(`✗ ${slug}: 目录内找不到 *Engine.js`);
    process.exitCode = 1;
    continue;
  }
  const entry = path.join(HERE, '.entry', `${slug}.js`);
  await mkdir(path.dirname(entry), { recursive: true });
  await writeFile(
    entry,
    `export { ${EXPORTS[slug]} as mount } from ${JSON.stringify(path.join(dir, engine).replace(/\\/g, '/'))};\n`,
    'utf8',
  );

  const result = await build({
    entryPoints: [entry],
    outfile: path.join(OUT, `${slug}.js`),
    bundle: true,
    format: 'esm',
    platform: 'browser',
    target: ['chrome110', 'firefox110', 'safari16'],
    minify: true,
    legalComments: 'eof',
    logLevel: 'warning',
    metafile: true,
  });
  const out = Object.entries(result.metafile.outputs)[0];
  const kb = (out[1].bytes / 1024).toFixed(1);
  console.log(`✓ ${slug} → static/js/leibox/${slug}.js (${kb} KB)`);
}

console.log(`完成：${slugs.length} 个组件。产物已就绪，运行时零构建。`);
if (!existsSync(path.join(OUT, 'index.js'))) {
  console.warn('提示：static/js/leibox/index.js 不存在，适配层缺失。');
}
