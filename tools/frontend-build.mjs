/* 前端构建链（esbuild）：打包校验 / 调试产物 / 发布压缩产物。
 *
 * 运行时形态不变：浏览器仍直载 static/js 下的原生 ES Module（index.html 三入口），
 * 本脚本用于 CI 与本地校验——
 *   1. --check：对三个入口做一次真实 bundle（不落盘），任何 import/export 断裂、
 *      未解析模块、非法语法都会在这里报错（比单文件 --check 更严格）；
 *   2. 默认：把入口 bundle 到 build/frontend/（gitignored，仅调试/体积观察用）；
 *   3. --prod：发布用压缩产物到 build/frontend-prod/（minify + 代码分块、无
 *      source map），build.py 打包冻结版时用它替换 static/js，收窄发布面。
 *
 * 用法：
 *   node tools/frontend-build.mjs --check
 *   node tools/frontend-build.mjs
 *   node tools/frontend-build.mjs --prod
 * 前置：npm install（仅 devDependency esbuild；未安装时脚本以退出码 2 提示）。
 */

import { build } from 'esbuild';
import { mkdir, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const CHECK = process.argv.includes('--check');
const PROD = process.argv.includes('--prod');
const ENTRIES = ['static/js/app.js', 'static/js/splash.js', 'static/js/slides.js'];
const OUTDIR = path.join(ROOT, 'build', PROD ? 'frontend-prod' : 'frontend');

async function main() {
  await mkdir(OUTDIR, { recursive: true });
  const result = await build({
    entryPoints: ENTRIES.map((rel) => path.join(ROOT, rel)),
    outbase: path.join(ROOT, 'static', 'js'),
    outdir: OUTDIR,
    bundle: true,
    format: 'esm',
    // --prod 开启代码分块（共享模块/动态 import 产出共享 chunk，体积更小）；
    // 调试产物保持单文件，便于直接打开观察。
    splitting: PROD,
    target: ['es2022'],
    minify: PROD,
    sourcemap: false,
    logLevel: 'warning',
    write: !CHECK,
    metafile: true,
  });

  const outputs = Object.entries(result.metafile.outputs || {});
  const total = outputs.reduce((sum, [, info]) => sum + (info.bytes || 0), 0);
  if (CHECK) {
    console.log(`前端打包校验通过：${ENTRIES.length} 个入口，bundle 体积 ${(total / 1024).toFixed(1)} KB`);
  } else {
    const files = outputs.filter(([rel]) => !rel.endsWith('.css')).map(([rel]) => rel);
    if (PROD) {
      console.log(`发布产物：${files.length} 个文件，共 ${(total / 1024).toFixed(1)} KB（minify、无 source map）`);
      console.log(`已输出到 ${path.relative(ROOT, OUTDIR)}/（build.py 打包时替换 static/js）`);
    } else {
      for (const rel of ENTRIES) {
        const target = path.join(OUTDIR, rel.replace(/^static\/js\//, ''));
        const info = await stat(target);
        console.log(`  ${path.relative(ROOT, target)}  ${(info.size / 1024).toFixed(1)} KB`);
      }
      console.log(`前端 bundle 已输出到 ${path.relative(ROOT, OUTDIR)}/（仅调试用途，运行时不加载）`);
    }
  }
}

main().catch((err) => {
  if (err && err.code === 'ERR_MODULE_NOT_FOUND' && /esbuild/.test(String(err.message))) {
    console.error('未安装 esbuild：请先在项目根目录执行 npm install');
    process.exit(2);
  }
  console.error(err && err.message ? err.message : err);
  process.exit(1);
});
