# AGENTS.md — Kwey Vault Agent 操作规范（A5）

面向所有以 **kwey CLI / MCP Server / Agent REST** 接入 Kwey vault 的自动化 Agent。
目标：对抗 schema 漂移——任何 Agent 在读写 vault 前，先读本文档对齐约定。

---

## 1. Vault 目录约定

- vault 根 = 一个普通文件夹；**磁盘 Markdown = 唯一事实源**，索引可整库重建。
- 路径一律 **vault 相对 + 正斜杠**，不含 vault 根：`notes/读书/2026计划.md`。
- 保留目录（索引与文件树忽略；**禁止经普通写路径访问**）：

| 目录 | 作用 | Agent 规则 |
|---|---|---|
| `.kwey/` | `index.db`（FTS5+链接图）、`settings.json`、`provider.json`、`writing-stats.json`、`usage-events.jsonl`、`extensions.json`；另有派生缓存 `previews/`、`ocr/` 与覆盖写自动备份 `backups/` | **禁止手工修改**。索引损坏 → 删 `index.db` 重开自动重建；设置经设置页/配置 API 修改；`backups/` 存放 docx/图片覆盖写前的原文件（每文件留 10 份），找回时复制回 vault 即可；`writing-stats.json` 是逐日写作增量（`GET /api/pulse` 的 `daily` 来源，只统计保存时的正增量、不回填历史），不要手工编辑；`usage-events.jsonl` 是本地使用指标事件（只含事件名/时间/数值，不含笔记内容与路径，默认不上传），由 `/api/usage/event` 追加，不要手工编辑；`extensions.json` 是扩展组预设/开关（新库首次打开写入精简默认，老库无文件时按全部启用） |
| `.trash/` | 回收站 | 恢复/清空走服务（REST /trash API），不手工挪文件 |
| `.git/` | git 快照（可选，默认关闭） | 只读；回滚走 `/api/history` API |
| `templates/` | 模板目录（不进索引） | 经模板 API 读取，不当作普通笔记 |

- 约定目录（软件不强制，Agent 写入时应遵守）：`notes/` 正文笔记、`attachments/` 附件、`daily/` 每日笔记（`YYYY-MM-DD.md`）。

## 2. [[双链]] 与标签命名规范

- 双链：`[[目标]]` 或 `[[目标|别名]]`；目标为笔记名（可省略 `.md`）或 vault 相对路径。嵌入：`![[目标]]`。
- 解析顺序：精确路径 → 同目录 → 全库唯一名。**vault 内存在重名笔记时，必须写含目录的完整路径**，否则解析到错误目标。解析按来源笔记所在目录生效（`/api/note/resolve?source=...`）。
- 编辑器补全：`[[` 触发笔记补全，重名时插入完整 vault 相对路径（不含 `.md`）；`#` 触发标签补全，插入 `#tag` 并自动补空格。
- 标签两种来源（合并统计）：frontmatter `tags: [读书/2026]`（YAML 列表）与行内 `#读书/2026`。
- 层级用 `/` 嵌套（如 `#项目/kwey/里程碑`）；建议小写短词、避免空格（用连字符）。

## 3. Schema 约定（frontmatter）

| 字段 | 约定 |
|---|---|
| `title` | 显示标题；缺省取文件名 |
| `tags` | YAML 列表；与行内标签合并 |
| `created` / `updated` | ISO 8601 本地时间带时区偏移；**写路径自动补/刷新，勿手改** |
| 自定义字段 | 保留不丢、不排序；写回只替换被编辑的字段 |

- 新建笔记正文为空时自动生成 `# 文件名` 骨架。
- 笔记写接口不会自动拆分 `content` 开头的 `---` 属性块，属性必须通过单独的 `frontmatter` 参数传入（整体替换，缺少 `created` 时沿用原值）。
- 所有写（CLI / MCP / REST / UI）经 **VaultService 统一写路径**：原子写 → 自写记录 → 增量索引 → 事件广播。Agent 禁止绕过（脚本直接 `open()`/`write_text()` vault 内文件是违规操作）。

## 4. Proposal-first：先 preview 再 apply

任何**批量 / 破坏性**操作（重命名、移动、批量改写正文、删除、整理）必须：

1. **收集现状**：`tree` 摸目录骨架，`read` 取原文，`search` 摸相关笔记；
2. **生成提案**：diff 级描述（路径、改动前后摘要、预计影响的链接数），向用户展示；
3. **确认后 apply**：逐条执行（CLI write / MCP / REST），不擅自放大范围；
4. **验证回报**：apply 后 `read` 复核、`search` 确认可检索、反链未断，报告结果。

单篇小改动可直接写，但写前必须 `read` 原文（拿最新 mtime/正文），写后报告 `action` 与 `links_changed`。

## 5. kwey CLI（A5）

无需 UI、无需启动服务进程。`--vault` 必需（可放在子命令前或后）；`--json` 输出统一信封 `{code, data, message}`。

```bash
# 全文检索（支持 path:/tag:/file: 操作符）
python kwey_cli.py search --vault "D:/我的知识库" "排课 path:notes tag:读书" --json
# 读笔记（--json 含 frontmatter/mtime；人读模式直出正文）
python kwey_cli.py read --vault "D:/我的知识库" notes/读书/2026计划.md --json
# 写笔记（upsert：存在则覆盖正文保留 frontmatter，不存在则创建；缺 .md 自动补）
python kwey_cli.py write --vault "D:/我的知识库" notes/新笔记.md --content "# 标题" --json
echo "多行正文" | python kwey_cli.py write --vault "D:/我的知识库" notes/管道.md --stdin
# 文件树（--json 为嵌套结构：name/path/type/children）
python kwey_cli.py tree --vault "D:/我的知识库" --json
# 导出（md=原始全文；html=独立 HTML 图片内联；print=带分页 CSS；--out 必须在 vault 外）
python kwey_cli.py export --vault "D:/我的知识库" notes/读书/2026计划.md --format html --out D:/tmp/plan.html
```

- 退出码：`0` 成功；`1` 运行期错误（含 HTTPException 404/409/400）；`2` 用法错误。**错误信息一律在 stderr**，stdout 只承载结果数据（可安全管道）。
- search 的 `--json` data 与 `GET /api/search` 形状一致（hits/total/elapsed_ms/mode）；snippet 保留 `<mark>` 高亮。
- CLI 不实现 `serve`（服务进程请用 `python main.py --server`）；不启动 watcher。
- 其他入口：MCP stdio（`python kwey_mcp.py --vault ...`）、Agent REST（`/api/agent/*`，需 token）。约定以本文档为准。

## 6. 大 vault 分层索引用法

- 检索策略**先窄后宽**：`tree` 看骨架 → `path:<子目录>` 限定子树 → `tag:` / `file:` 收窄 → 裸关键词兜底。
- `search --limit` 默认 50、上限 200；大 vault 避免无操作符的全库关键词扫描。
- 目录建议 ≤3 层（如 `notes/领域/主题/`）：层级过深会让 `path:` 前缀过滤与 wikilink 解析变慢，重名风险也更高。
- 索引（FTS5 + 链接图）常驻 `.kwey/index.db`，随每次写增量更新；批量导入后无需手工重建。

## 7. MCP 传输与鉴权（stdio / Streamable HTTP）

MCP 的能力语义只有一份（`app/agent/registry.py`），两种传输共用 `KweyMCPServer.handle`：

| 传输 | 入口 | 鉴权 | 适用 |
|---|---|---|---|
| stdio | `python kwey_mcp.py --vault <vault>` / `Kwey.exe --mcp` | 无 token（父进程即信任边界），actor=`mcp-stdio` | 外部 Agent 以子进程方式接入 |
| Streamable HTTP | `POST http://127.0.0.1:<port>/api/agent/mcp` | 必须带 Kwey token，actor=token 记录 | 运行中的服务（含 watcher / EventBus，写入实时刷新 UI） |

HTTP 传输约定：

- 请求头：`X-Kwey-Token: <token>`（优先）或 `Authorization: Bearer <token>`；无 token ⇒ 401。
- 方法：`initialize` / `tools/list` / `tools/call` / `ping`；未知方法 ⇒ JSON-RPC `-32601`；
  请求体不是合法 JSON ⇒ `-32700`。**协议错误仍返回 HTTP 200**，错误在 `error` 字段。
- 角色闸门：read 工具 ≤ `read` token，写工具需 `write`，`kwey.trash.purge` 需 `admin`；
  越权 ⇒ 403。写操作的 journal 归因为 token 的 `name`（可用 `kwey.audit` 核对）。
- 工具结果与 stdio 完全一致：`content[0].text` 为 `{"code":0,"data":...,"message":"ok"}`。

```bash
curl -s http://127.0.0.1:<port>/api/agent/mcp \
  -H "X-Kwey-Token: <token>" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"kwey.search","arguments":{"query":"计划"}}}'
```

**本地 UI 端点令牌**：全部 `/api/*` 读接口（GET）统一经 `guard.require_read_token` 要求 read 级及以上令牌；写接口（POST/PUT/PATCH/DELETE）要求 write 级。打开知识库前必须可用的读接口只有 `/api/health`、`/api/vaults/recent` 保持开放（`guard.READ_ROUTES_WITHOUT_TOKEN`），写接口例外见 `guard.WRITE_ROUTES_WITHOUT_TOKEN`（`/api/vault/open`、`/api/vault/inspect`、`/api/vaults/forget`）；令牌引导 `/api/agent/bootstrap` 无需令牌。`/api/note*`（读取与纯渲染 read 级，创建/保存/删除 write 级）与 `/api/files/*`（全部 write 级）同样走这一层。浏览器 UI 由 `api.js` 自动注入 `X-Kwey-Token` 并在 401 时续签（缩略图/图片预览用 `fetchAuthedBlobUrl` 带令牌取回）；CLI（`kwey_cli.py`）与 MCP stdio 直接走 `VaultService` / `registry`，不经 REST，不受影响。

**跨源写入防护**：`/api/*` 的 `POST/PUT/PATCH/DELETE` 会校验 Host 与 Origin/Referer。
Host 必须是 `127.0.0.1` / `localhost` / `[::1]` / 实际绑定主机；Origin（或仅有 Referer 时）
的主机也必须在同一白名单，否则 403。两者都不带时放行——curl、CLI、MCP、测试等非浏览器
客户端不受影响。`GET/HEAD/OPTIONS` 不检查。

