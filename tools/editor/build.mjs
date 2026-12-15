// 把 CodeMirror 6 打成单个 IIFE，挂到 window.KweyCM6（运行期零构建、无 import 请求）。
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '../..');
const out = path.join(root, 'static/vendor/codemirror6/kwey-codemirror6.min.js');

await build({
  entryPoints: [path.join(here, 'src/index.js')],
  outfile: out,
  bundle: true,
  format: 'iife',
  minify: true,
  target: ['es2020'],
  legalComments: 'none',
  logLevel: 'info',
});
console.log('[editor] built', out);
