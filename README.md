# Kwey · 个人知识库（v0.5.6）

本地优先、文件为源、Agent 原生的个人知识库桌面软件（对标 Obsidian 基础体验）。
**磁盘 Markdown 文件夹 = 唯一事实源**；SQLite（FTS5 / 链接图）与设置仅做索引/配置，可整库重建。

> 当前版本 **0.5.6**（单一真源 `app/__init__.py`）：M1 / P1 / M2 / Wave A·B·C / 文档与图片编辑 / 扩展层 / 前端体验升级已落地；剩余已知限制见文末「已知限制 / 未实现」，规划见 `DESIGN.md`。

---

## 定位与协作

- **独立桌面软件**：本地优先、文件为源、Agent 原生的个人知识库；磁盘 Markdown 是唯一事实源，索引可整库重建。
- **Verbot Harness 的知识侧组件**：Verbot 通过 MCP 接入 Kwey 的 **5 个知识工具**（搜索 / 笔记读取 / 写入 / 新建 / 追加），与 DayMind 日程工具一起构成「知识检索 → 任务执行 → 日程落地」的跨应用闭环。
- **外部 Agent 入口**：同时提供 stdio 与 Streamable HTTP 两种 MCP 传输，共 **29 个 MCP 工具**（笔记 CRUD、视图、历史回滚、体检、回收站、审计等），令牌按 read / write / admin 三档鉴权。

### 当前状态（2026-12-20）

- 版本 `0.5.6`；`app/` 149 个 Python 模块，`static/js/` 84 个自有 ES Module，REST 路由 49 个文件。
- `tests/` 96 个测试文件、1350 个测试函数（含 `fast` / `full` / `e2e` / `perf` 分层入口）。
- 打包：PyInstaller onedir + Inno Setup 安装包；`sqlite-vec` 与 ONNX `bge-small-zh-v1.5`（24MB）随包分发，离线语义检索开箱可用。
- 已知限制与取舍见文末「已知限制 / 未实现」。

---

## 功能清单

### 基础能力（P0，13 项）

| # | 功能 | 说明 |
|---|------|------|
| 1 | Vault 打开/扫描/增量索引 | watchfiles 防抖监听外部改动，仅增量更新受影响索引 |
| 2 | Markdown 编辑器：源码 + 实时预览 | CodeMirror（vendored）；源码/分屏/预览三模式；**预览渲染编辑器当前未落盘正文** |
| 3 | `[[双链]]`（含别名）+ `![[嵌入]]` | 可点击跳转、断链提示创建、嵌入回填、`[[` 行内补全 |
| 4 | 反向链接 + 未链接提及 | 右面板列出全部反链与提及；一键转双链 |
| 5 | 嵌套标签 `#a/b` + 标签面板 | frontmatter tags 与行内标签合并统计，层级树过滤 |
| 6 | 全文搜索 + 操作符 | FTS5 BM25；`path:` `tag:` `file:`；高亮；侧栏面板 + 浮层双入口 |
| 7 | 文件树：新建/改名/移动/删除 | 改名/移动自动全库重写链接（0 断链）；删除进 `.trash/` |
| 8 | 快速切换器 `Ctrl+O` | 模糊匹配、键盘导航 |
| 9 | 命令面板 `Ctrl+P` | 命令注册表（按 id 去重）+ 模糊匹配 + 快捷键提示 |
| 10 | frontmatter 属性 | 属性区展示/编辑，写回保留自定义字段与正文 |
| 11 | 多标签页 | 开/关/切，localStorage 持久化，重启恢复 |
| 12 | 附件 | 粘贴/拖入图片 → `attachments/`（可配置）→ 插入相对链接 |
| 13 | 暗色/亮色主题 | 全应用 CSS 变量即时切换，持久化到 settings.json |

### P1 体验补全

| # | 功能 | 说明 |
|---|------|------|
| 14 | 全局图谱 + 本地图谱 | 自研 SVG 力导向（零第三方依赖）；节点可拖拽、点击跳转 |
| 15 | 大纲面板 | 按标题层级展示，点击跳到对应行 |
| 16 | 模板插入 | `templates/` 下 .md；`{{date}}` `{{time}}` `{{datetime}}` `{{title}}` |
| 17 | 每日笔记 | `Ctrl+Shift+D` 打开或创建 `daily/YYYY-MM-DD.md` |
| 18 | 书签 / 最近文件 | 设置持久化；`Ctrl+Shift+B` 收藏 |
| 20 | 快捷键自定义 | 设置页录制组合键，冲突检测，命令面板标签同步 |
| 21 | 导出 MD / HTML | HTML 内联图片为 base64，离线可打开；`Ctrl+Shift+E` 导出 MD |
| 24 | 回收站恢复 | 列出/恢复/彻底删除/清空（二次确认）；逐文件回原路径，冲突去重 |

### M2 Agent Link（双向连接，核心差异化）

| 卡 | 能力 | 入口 |
|---|---|---|
| M2-1 | **MCP Server**（stdio JSON-RPC 2.0） | `python kwey_mcp.py --vault "<vault>"`；初版 9 个 tools（search/read/create/write/delete/link/tags/graph.query/organize），现已扩展为 **29 个**（见文末），另附 notes as resources；零新依赖，未装 `mcp` SDK 也可跑 |
| M2-2 | **Agent REST / SSE + token** | `/api/agent/*` 检索读写、`GET /api/agent/events` SSE、`POST /api/agent/tokens`；`X-Kwey-Token` 或 `Authorization: Bearer`，角色 read / write / admin；首次引导 `POST /api/agent/bootstrap` |
| M2-3 | **Provider + 结构化 ops + diff 确认** | `.kwey/provider.json`（openai 兼容 / 自定义 HTTP，标准库 urllib）；`/api/agent/organize/preview` 只算 diff 不落盘，`/api/agent/organize/apply` 必须 `confirm=true` 才走统一写路径；UI 命令「整理当前笔记（diff 确认）」 |
| M2-4 | **git 快照时间线 / 回滚** | `/api/history/status|log|show|rollback`；写路径自动 commit（默认关闭，设置页开启）；回滚前自动提交留存当前版本，回放后重索引并广播 |

- 设置页「Agent Link」可生成/撤销 token、配置 Provider、开关 git 快照、复制 MCP 启动命令。
- AI / 编译 / RAG / 记忆 / 剪藏 / 收件箱 / 导入 / 自动推送 / 主题 / Agent 读写端点统一经 `guard.require_token` 分级鉴权；所有笔记写操作仍统一走 `VaultService`。
- `/api/*` 的写操作（POST / PUT / PATCH / DELETE）统一要求写令牌：无令牌 401、读令牌 403。例外只有健康检查、`/api/agent/bootstrap`（取令牌）、`/api/vault/open` 及少数确需在打开知识库前可用的端点，清单与理由见 `app/api/guard.py` 的 `WRITE_ROUTES_WITHOUT_TOKEN`；用 POST 传参的只读接口（`/api/views/query`、`/api/image/ocr`）要求只读令牌。
- `/api/*` 的读操作（GET）也统一要求读令牌（只读及以上）：无令牌 401。仅在打开知识库前需要可用的 `/api/health`、`/api/vaults/recent` 保持开放（`guard.READ_ROUTES_WITHOUT_TOKEN`）；`/ws/events` 仍为「带 token 严格校验、本地回环免 token」的渐进式鉴权。

### Wave A（Agent 治理与知识编译，本轮新增）

| 卡 | 能力 | 入口 |
|---|---|---|
| A4 | **权限治理**：token 改 sha256(salt+token) 存储、明文只回显一次、旧库自动迁移；organize/chat/pulse/provider 全端点鉴权 | `X-Kwey-Token` / Bearer；WS 走 `?token=` |
| A5 | **kwey CLI**：search/read/write/tree/export 五子命令，`--json` 输出统一信封，错误走 stderr | `python kwey_cli.py search --vault "<vault>" "关键词" --json`；Agent 规范见 `AGENTS.md` |
| A6 | **F1 知识编译**：raw/ 只读 → Provider 生成 ops → diff 预览 → 确认落盘；自动 MOC；`health_check` 查孤儿/断链/schema 漂移 | 命令「F1 知识编译」；`POST /api/compile/preview|apply`、`GET /api/compile/health` |
| A7 | **F3 个人信息库**：`.kwey/memory/{projects,profile,lessons}.md` 普通 md，50/30/20 注入配额，diff 落盘时闭环更新 | 命令「个人信息库」；`GET /api/memory`、`POST /api/memory/inject|update` |
| A8 | **上下文工程**：master index + FTS/向量召回 + 双向图扩展，按预算组装；sources 可溯源 | `GET /api/context/build?query=&max_chars=`；`build_context(vault, query, ...)` 供 A6/A7 复用 |
| A2 | **混合检索解锁**：`mode=hybrid` 真做 FTS+向量+图 RRF；settings.vector 可写、缺 chromadb 自动降级；MCP `kwey.search` 同走 hybrid | 设置页「向量检索」开关/模型/权重/重建；`GET /api/search/vector/status`、`POST /api/search/vector/rebuild` |
| WS 鉴权 | A4 遗留落地：`/ws/events?token=` 三级校验，无效 close 4401 / 越权 4403；无 token 仅本地回环放行 | 浏览器 UI 无感知；远端需带 token |
| F2 | **每日自动推送**：启动/切 vault 自动补推，`pull --rebase` 冲突暂停、下次启动补推；设置页可直接绑定仓库地址（写 `.git/config`，凭据交给系统 git） | 设置页「每日自动推送」区块（地址/绑定/远端/分支/时间/模板/包含目录）；`/api/autopush/config|run|status|remotes|bind`；命令 `autopush.run` |
| Import | **库导入（P0）**：从 Obsidian / Logseq / 任意 Markdown 目录迁入，先扫描预览（只读）再落盘；保留目录结构与附件，三种同名冲突策略，批量导入只提交一次快照 | 设置页「导入已有笔记库」；`POST /api/import/scan`、`POST /api/import/apply` |
| PDF | **PDF / 打印导出**：reportlab 开箱、weasyprint 可选增强；图片 base64 内联 | 命令「导出当前笔记为 PDF」「打印 / 另存为 PDF」；`GET /api/export?format=pdf|print` |

- 新命令面板入口：F1 知识编译、个人信息库、自动推送、导出 PDF / 打印；新浮层 `#overlay-compile` 与记忆面板（自绘 DOM）。

### Wave A 第二批（C1–C6：P2 补全 + F4）

| 卡 | 能力 | 入口 |
|---|---|---|
| C1 | **Canvas 无限画布**：笔记文本卡 + 双链连线、平移/缩放/框选，Obsidian 兼容 `.canvas` JSON | 命令「打开画布（Canvas）」；`/api/canvas/list|load|save` |
| C2 | **周期笔记**：ISO 周/月笔记，模板占位符 + 前后周期链接 + 周期内笔记汇总 | 命令「打开/创建本周笔记」「本月笔记」；`/api/periodic/week|month` |
| C3 | **插件市场 + 受信插件**：市场式 UI（搜索/分类/推荐卡片/安装-使用），内置「知识库体检」「随机漫游」「今日回顾」一键安装；权限白名单、启用即注册命令、卸载全撤销 | 设置页「插件市场」；`/api/plugins/catalog|install|uninstall|toggle|entry` |
| C4 | **自定义 CSS 主题**：手写或「用一句话让内置 Agent 生成」CSS，实时预览、`--accent` 等变量覆盖，过滤 `@import`/`url(http`/`javascript:` | 设置页「自定义 CSS 主题」区块；`/api/theme/custom`、`POST /api/theme/generate` |
| C5 | **F4 RAG 问答**：build_context 组证据 → Provider 生成带引用答案 → 幻觉引用剥离；无 Provider 时摘录式回答 | 命令「问我库（RAG 问答）」；`POST /api/rag/ask` |
| C6 | **F4 复习流水线 + 网页剪藏**：frontmatter `review_due` 间隔重复 + 每日清单；URL 抓正文转 MD，SSRF 拦截 | 命令「复习面板」「加入复习」「剪藏网页」；`/api/review/*`、`/api/clip/*` |

- 全部浮层/面板自绘 DOM（C1/C3/C4/C6），仅 RAG 浮层在 index.html 静态声明。

### Wave B（本轮：结构化视图 · 语义检索进包 · 安装器 · 知识体检）

| 卡 | 能力 | 入口 |
|---|---|---|
| B1 | **Bases 式结构化视图**：frontmatter 属性 → 表格/卡片/列表三视图，表头排序、单元格就地编辑（写回 frontmatter，正文一字不动）、分组小计与页脚聚合；定义存 `views/*.base`（YAML，随 git 同步），兼容 Obsidian Bases 子集 | ribbon「视图」/ 命令「打开视图」；`/api/views`、`/api/views/query`、`PUT /api/views/cell`；MCP `kwey.views.list/query/save` |
| B1b | **AI 建视图**：一句话描述 → 只读真实字段清单 → 生成定义 → 先预览再落盘（绝不自动保存） | 视图浮层「AI 建视图」；`POST /api/views/ai` |
| B2 | **语义检索进包**：`sqlite-vec`（`vec0` 虚拟表，cosine）+ 纯 Python BERT 分词 + `onnxruntime` 跑 bge-small-zh-v1.5（24MB，已随包分发）→ 离线语义召回；embedder 链 `local → API → sentence-transformers → hashing`，后端链 `sqlite-vec → chroma → null` | 设置页「语义检索」：开关/后端/Embedder/权重/下载模型/重建/试查；`/api/vector/status|model/download|reindex|search` |
| B3 | **安装器 + 告知式更新**：Inno Setup 脚本生成单文件安装包（`PrivilegesRequired=lowest`，默认装到 `%LOCALAPPDATA%\Programs\Kwey`，安装向导可选择任意可写目录；安装标记写入 `HKCU\Software\Kwey`，已安装时提示重新安装/升级；卸载保留用户数据）；启动 6 小时后检查一次 Gitee Release（回落 tags → GitHub），只提示不静默替换 | `python build.py --installer`；设置页「关于 → 检查更新」；`GET /api/update/check` |
| B4 | **知识体检**：孤立 / 断链 / 近重复（3-gram Jaccard）/ 空笔记 / 陈旧 / 无标签六类，加权扣分给 0~100 健康分；一键修复走 VaultService（空笔记进回收站、断链降级纯文本、批量补标签） | ribbon「知识体检」/ 命令；`GET /api/diagnose`、`POST /api/diagnose/fix`；MCP `kwey.diagnose` |
| B5 | **快速捕获 + AI 收件箱**：`Ctrl+Shift+Space` 一句话进 `inbox/`（自动时间戳、`captured: true`）；整理延后——AI 为每条建议标题/目录/标签，人勾选后批量应用（移动 + 改名自动重写链接） | ribbon「捕获」「收件箱」；`POST /api/capture`、`GET /api/inbox`、`POST /api/inbox/suggest|apply`；MCP `kwey.capture` |

- 设计取舍：视图定义、收件箱笔记都是**用户资产**（放 vault 内、普通 Markdown/YAML），`.kwey/` 只放索引与凭据；体检与 AI 建视图**只读不写**，落盘一律由人确认。

### Wave C（文档与图片：从只读预览到可编辑）

| 能力 | 说明 | 入口 |
|---|---|---|
| 文档只读预览 + 全文索引 | docx / doc（依赖 LibreOffice）/ xlsx / xls / pdf / txt / csv 等；转换 HTML 全部经白名单消毒，预览缓存按 mtime 失效 | 文件树点开即可 |
| **docx 应用内富文本编辑** | 标题/加粗/斜体/下划线/删除线/列表/引用/表格/图片/超链接；以原文件为模板保留样式与页面设置；保存前**自动备份原文件**到 `.kwey/backups/`（每文件留 10 份）；`base_mtime` 409 乐观锁 | 查看器「编辑」；`GET/PUT /api/docx` |
| **外部打开** | 任意文件用系统默认应用（Word/WPS 等）打开编辑，零格式损失；保存后点「刷新」 | 查看器「外部打开」；`POST /api/system/open-external` |
| **图片基础编辑** | 旋转（90° 步进）/ 水平垂直翻转 / 拖拽框选裁剪 / 缩放；覆盖原图自动备份，或 `save_as` 另存副本；gif/svg/heic 等不写回 | 图片查看器工具条；`POST /api/image/transform` |
| **图片本地 OCR** | RapidOCR + ONNX 离线识别（不联网），结果缓存 `.kwey/ocr/`；可复制文本或一键生成同名 `.ocr.md` 笔记（随之纳入全文检索） | 图片查看器「提取文字」；`POST /api/image/ocr` |

- 安全加固（同批）：附件上传 200MB 上限（分块读取，413 拒绝）；`to_abs` 增加 resolve 包含校验，符号链接/junction 越出 vault 一律拒绝；文本抽取失败落日志；500 不再回显内部异常细节。

### 界面外壳（Obsidian 式）

左侧 **ribbon** + 左右多 tab 面板（文件/知识库/搜索/标签/书签/最近/大纲/回收站 · 反链/本地图谱）、可拖拽分隔条与宽度记忆、状态栏（字数/光标行列/路径/保存/索引）、全量 SVG 图标、0.5px 微边框、单一强调色、4 档字号、`prefers-reduced-motion` 降级。

**Editorial Ink 视觉体系（v4）**：深色「夜墨·琥珀」/ 浅色「晨纸·朱砂」双主题；品牌与标题使用中文衬线字体栈（Source Han Serif → Noto Serif SC → Songti，离线可用），正文保持无衬线；编辑区为居中纸张卡片、标签栏为书签索引卡、ribbon 有缎带式当前项指示；背景带缓慢漂移的环境光与极细纸面颗粒。实现集中在 `static/css/themes.css`（token）与 `static/css/editorial.css`（设计层），纯 CSS 覆盖、不改功能结构，删除 editorial.css 引用即可回退。

**知识库根目录模型（v0.5.0）**：打开或注册知识库时选择的本地文件夹就是知识库**最高根目录**，Kwey 只在其内部读写，不提供「返回上一级」；标题栏菜单可「切换知识库（选择根文件夹）」、打开左栏「知识库」面板，或重新载入当前库。打开前经 `/api/vault/inspect` 快速预检：盘根拒绝、非已有 `.kwey` 且文件数超过 5000 时要求二次确认，全量扫描在后台线程池执行（不会阻塞界面）。文件树右键「在资源管理器中打开」——文件夹直接打开、文件定位选中（`POST /api/system/open-external` 支持目录与 `reveal` 参数）。

**启动自动恢复与知识库面板（v0.5.0）**：启动时自动恢复**上次打开的知识库**（只尝试最近一条；目录已删除或打开失败则视为首次使用，不阻断启动）。没有可恢复的知识库时，开屏显示「选择你的知识库」层——最近列表（最多 20 个，缺失项标灰）+ 打开/注册新文件夹，**不再有登录/注册表单**。左栏「知识库」面板管理最近打开过的 20 个知识库：当前项带「当前」徽标，缺失项标「目录缺失」；点击切换，右键「从最近列表移除」（只移除记录，不删目录）。历史独立于 vault，存于用户数据目录 `%LOCALAPPDATA%\Kwey\vaults.json`（可用 `KWEY_VAULTS_FILE` 覆盖），不写入任何 vault。

**窗口化体验（v0.4.2）**：PyInstaller 窗口化运行时统一为控制台子进程（git / soffice 等）加 `CREATE_NO_WINDOW` 与隐藏 `STARTUPINFO`，启动/加载/快照不再闪命令行黑框；源码运行不受影响。

**整库备份与恢复（2026-12-15）**：设置页「文件与目录 → 整库备份与恢复」可一键把用户文件打包成 zip（存 `%LOCALAPPDATA%\Kwey\backups\<库名>-<hash>\`，可用 `KWEY_BACKUPS_DIR` 覆盖），或从列表/上传 zip 整库恢复。备份包含笔记、附件、模板、视图、画布等，**不含 `.kwey/`（索引/设置/模型凭据/令牌）、`.git/`、`.trash/` 与 `*.kwey-tmp`**；每个归档带清单 `.kwey/backup-manifest.json` 与 `.sha256` 侧车校验。恢复必须 `confirm=true`，先自动创建 `pre-restore` 备份并校验路径/大小/符号链接（拒绝目录穿越与保留目录条目），在写锁内换入文件（带 journal，交换中断会在下次打开自动回滚）后整库重建索引。接口：`GET /api/backup`（列表）、`POST /api/backup`（创建）、`POST /api/backup/restore`、`POST /api/backup/restore-upload`、`GET /api/backup/file?name=`（下载）。**启动一致性检查**：打开知识库时自动清理崩溃残留的 `*.kwey-tmp`、回滚中断的恢复；`index.db` 损坏（SQLite 报 not a database / malformed）会被隔离为 `index.db.corrupt-<时间>` 并自动整库重建，自愈情况通过 `GET /api/vault/info` 的 `maintenance` 字段透出。

**默认精简预设与首启用途向导（2026-12-15）**：首次被 Kwey 打开的全新知识库（尚无 `.kwey/`）默认只开启「核心 + 视图/画布」，其余扩展组分在设置页「扩展与精简模式」里可随时开启；已有 `.kwey/` 的老库不写预设文件、保持全部启用零变化。首启向导扩为四步（选择知识库 → **使用方式** → 开启快照 → 模型接入）：按「写作与笔记 / 研究与阅读 / Agent 自动化」调用 `POST /api/extensions/preset` 切换预设，可跳过保留精简默认；预设定义唯一真源在 `app/extensions.py` 的 `PRESET_ENABLED`，设置页提供五个一键预设（精简默认 / 写作 / 研究 / Agent / 全部开启）。`GET /api/extensions` 返回 `presets` 与 `default_preset`；`PUT /api/extensions` 也接受 `preset` 字段。

**待我审（值班统一入口，2026-12-15）**：值班 ribbon 按钮与命令面板入口统一名为「待我审」，打开默认落在「待我审」提案队列（同面板页签：职责 / 待我审 / 运行记录）。提案详情在批准前同屏展示**来源、变更 diff、受影响文件与成本预算**：`GET /api/duty/proposals/{id}` 新增 `limits`（职责每轮预算）、`model_usage`（关联运行的真实用量）与 `run_status`，前端新增「成本与预算」一条线与批准前两步确认框中的成本摘要；运行记录 `GET /api/duty/runs` 新增 `error`（失败原因，取自 `summary.reason`），失败/超预算运行行提供「重试」按钮（复用费用确认与配置版本检查，按当前职责重新入队，新运行不改旧记录）。

**本地使用指标与使用回顾（2026-12-15）**：新增 `app/vault/usage_stats.py`：事件只写 `<vault>/.kwey/usage-events.jsonl`（事件名 + 时间 + 白名单数值 meta；**不记录笔记内容、路径或查询词，默认不上传**，位于 `.kwey/` 因此不进整库备份）。前端 `static/js/usage.js` 埋点：`app_open`（启动/打开库）、`note_open`（显式打开）、`search`（停稳 0.9s 计一次，meta 仅 mode/hits/total）、`search_open`、`rag_ask`、`rag_citation`。`GET /api/usage/summary?weeks=4` 汇总活跃（DAU/WAU/活跃天数）、次周留存、搜索后 30 秒内打开率、RAG 引用点击率、值班提案采纳率、人工审阅耗时中位数、值班周复用率与估算费用（从 `duty.db` 只读聚合）；返回带口径 `definitions`。设置页「关于 → 我的使用回顾（本地）」展示摘要；本地周报：`python tools/usage_report.py --vault "<库路径>" [--out report.md] [--json]`。接口 `POST /api/usage/event`（写令牌）与 `GET /api/usage/summary`（读令牌）。

## 快捷键

| 组合 | 动作 | 组合 | 动作 |
|---|---|---|---|
| `Ctrl+O` | 快速切换 | `Ctrl+P` | 命令面板 |
| `Ctrl+Shift+F` | 搜索 | `Ctrl+N` | 新建笔记 |
| `Ctrl+S` | 保存 | `Ctrl+W` | 关闭标签 |
| `Ctrl+Shift+D` | 每日笔记 | `Ctrl+Shift+T` | 插入模板 |
| `Ctrl+Shift+G` | 全局图谱 | `Ctrl+Shift+E` | 导出 MD |
| `Ctrl+Shift+B` | 收藏 | `Ctrl+Shift+O` | 大纲面板 |
| `Ctrl+Shift+Space` | 快速捕获 | `Ctrl+Shift+S` | 分屏（同一篇并排） |

全部可在「设置 → 快捷键」重新录制。M2 的三个入口（Agent Link 设置、整理 diff、快照时间线）走命令面板。

## 启动方式

```bash
python -m pip install -r requirements.txt
python main.py --server                       # 浏览器模式（自动打开）
python main.py                                # pywebview 桌面模式（WebView2）
python main.py --server --vault D:/my/notes --port 17630 --no-browser

# MCP Server（供外部 Agent 以 stdio 接入）
python kwey_mcp.py --vault "D:/my/notes"

# Agent REST 示例（先在设置页生成 admin token）
curl -H "X-Kwey-Token: <token>" "http://127.0.0.1:17630/api/agent/health"
```

默认端口 `17630`。未指定 `--vault` 时，启动会自动恢复上次打开的知识库；没有可恢复项时，在开屏「选择你的知识库」层选择或注册文件夹（也可稍后在设置页/标题栏切换）。

### MCP Streamable HTTP（挂在运行中的服务上）

除独立 stdio 进程外，MCP 也直接暴露在 `python main.py --server` 的同一进程里：
带文件监听与 EventBus，`tools/call` 的写入会像 UI 操作一样实时刷新。鉴权复用
Kwey token（设置页生成），read token 只能调读工具，写工具需 write，`kwey.trash.purge`
需 admin。

```bash
# tools/list（把 <token> 换成设置页生成的 token）
curl -s http://127.0.0.1:<port>/api/agent/mcp \
  -H "X-Kwey-Token: <token>" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'

# tools/call：kwey.search
curl -s http://127.0.0.1:<port>/api/agent/mcp \
  -H "X-Kwey-Token: <token>" -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"kwey.search","arguments":{"query":"计划","limit":5}}}'
```

MCP 客户端配置：传输选 **Streamable HTTP**，URL 填
`http://127.0.0.1:<port>/api/agent/mcp`，请求头带 `X-Kwey-Token: <token>`
（也接受 `Authorization: Bearer <token>`）。支持 `initialize` / `tools/list` /
`tools/call` / `ping`；JSON-RPC 错误（如未知方法 `-32601`、畸形 JSON `-32700`）
仍在 HTTP 200 响应体的 `error` 字段返回。

## 打包分发（Windows / Linux / macOS）

```bash
python -m pip install -r requirements.txt pyinstaller
python build.py                    # onedir + release/Kwey-<ver>-<平台>.(zip|tar.gz)；找到私钥时自动签名
python build.py --installer        # Windows 额外生成 Inno Setup 安装包（需 ISCC 6）
python build.py --console          # 带控制台的调试版，便于看 traceback
python build.py --skip-build       # 只重打归档/安装器，不重新跑 PyInstaller
python build.py --sign-key release-signing.key   # 显式指定发布签名私钥
```

- **平台标签**：Windows `win64`（zip）、Linux `linux-x64` / `linux-arm64`（tar.gz）、macOS `macos-arm64` / `macos-x64`（tar.gz）；tar.gz 保留主程序 `Kwey` 的 0755 可执行位。
- **发布面收窄（提高逆向成本）**：`build.py` 打包时自动做两件事（任一失败自动回退、不阻断）——① `node tools/frontend-build.mjs --prod` 产出 minify + 代码分块、无 source map 的 bundle（90 个模块 → 约 14 个文件），替换包内 `static/js`，并剔除 `leibox-preview.html` 等开发演示页；② `python tools/build_native.py`（需 `pip install nuitka`，Windows 无 MSVC/SDK 时自动用 zig 后端）把信任根与签名（`update_trust` / `update_sign`）和核心算法（`wikilink` / `linkgraph` / `store_model`）编译为原生 `.pyd` 放进 `_internal/app/...`，这些模块不再以字节码存在于 PYZ，`pyinstxtractor` 抽不到对应源逻辑。开发调试仍直载 `static/js` 源码，不受影响。
- **跨平台运行**：`--server`（纯服务模式）是跨平台核心路径，三端源码与冻结包都可直接用；桌面模式依赖 pywebview（Linux 需系统 GTK3 + WebKitGTK，如 `python3-gi` / `gir1.2-webkit2-4.1`；macOS 用系统 WKWebView），缺失时自动降级为浏览器模式，`--server` 不受影响。
- **签名发布与更新验签**：`build.py` 找到私钥（`--sign-key` > `KWEY_SIGN_KEY` > 仓库根 `release-signing.key`）会生成 `release/SHA256SUMS` 与 `release/SHA256SUMS.sig`（Ed25519，纯 Python 实现零依赖）；更新器 `GET /api/update/check` 必须读到这两个文件并用 `app/update_trust.py` 公钥验签，通过后才返回下载链接与产物 SHA-256，缺签名/验签失败/哈希条目不匹配一律返回 `ok=false, has_update=false, verification=missing|failed` 拒绝提示下载。密钥生成/轮换与发布检查单见 [`docs/RELEASE-SIGNING.md`](./docs/RELEASE-SIGNING.md)。
- **CI 跨平台产物**：`.github/workflows/ci.yml` 的 `build` job 在 `workflow_dispatch` / `v*` tag 时为 Ubuntu 与 macOS 打包、跑 `--server` 冒烟并以 artifact 上传（配置 `KWEY_SIGN_KEY` secret 时自动写入私钥并签名）；Windows 安装包仍在本地/Windows runner 用 `build.py --installer` 生成。
- **编辑器内核**：默认 CodeMirror 6（`static/vendor/codemirror6/kwey-codemirror6.min.js`，一次性 IIFE、运行期零构建；产物由 `tools/editor` 的 esbuild 构建：`cd tools/editor && npm install && npm run build`）；设置页「常规 → 外观 → 编辑器内核」可切 `CodeMirror 5（兼容回退）`（`editor_engine: cm5`，刷新页面生效）。CM6 vendor 加载失败会自动回退 CM5，再失败降级增强 textarea；CM5 vendor 文件保留。

- 安装包支持**自定义安装位置**（默认 `%LOCALAPPDATA%\Programs\Kwey`，向导中可改到任意当前用户可写目录，并记住上次位置）；安装标记写入 `HKCU\Software\Kwey`（`InstallDir` / `Version` / `InstalledAt`），安装器启动时读取标记（并兼容 Inno 自动维护的 Uninstall 项）判断已安装，提示重新安装/升级，**避免重复部署**。
- 分发时**整个 `release/Kwey/` 目录一起给**（`Kwey.exe` 与 `_internal/` 必须同级）；或直接发 zip / 安装包。
- 目标机要求：Windows 10 1809+ / Windows 11；**WebView2 Runtime**（Win11 自带，Win10 需装 Evergreen Runtime）；`.NET Framework 4.7.2+`（系统自带）。缺 WebView2 时自动降级为浏览器模式。
- **语义检索开箱可用**：`sqlite-vec` 与 `onnxruntime` 随包分发，`bge-small-zh-v1.5`（24MB）打进 `_internal/models/`，无需联网下载。若换机器/删了模型，设置页可一键重新下载（hf-mirror → huggingface.co 双源）。
- 可选依赖：`git` 仅 F2 自动推送与快照回滚需要，缺失时相关功能自动降级；`chromadb` / `sentence-transformers` 已非必需（仅作为后端/embedder 的备选）。
- 用户数据位置：vault 内 `.kwey/`（索引、设置、token 哈希、自定义 CSS、`vector.db`）；日志 `%LOCALAPPDATA%\Kwey\logs\kwey.log`；自检报告 `%LOCALAPPDATA%\Kwey\diag.json`。安装器卸载**不删** `%LOCALAPPDATA%\Kwey`。
- 更新检查：启动 4 秒后静默查一次（6 小时缓存），只在设置页「关于 → 检查更新」展示结果，**不静默替换**二进制。
- 打包后同样支持全部命令行能力：

```bash
Kwey.exe                                   # 桌面窗口（默认 17630，端口占用时自动顺延）
Kwey.exe --vault "D:/notes" --port 17631
Kwey.exe --server --no-browser             # 纯服务模式
Kwey.exe --mcp --vault "D:/notes"          # MCP stdio，供外部 Agent 直接接入
Kwey.exe --diag                            # 环境自检，排障时先跑这个
```

## 目录说明

```
Kwey/
├── main.py                 # 唯一入口：--server / pywebview / --mcp / --diag 四模式
├── build.py                # 一键打包（PyInstaller）+ zip + 可选安装器 + 产物自检
├── kwey.spec               # 打包配置：onedir、static/models、sqlite-vec/onnxruntime 二进制、图标
├── kwey_mcp.py             # MCP stdio 入口（薄封装，实现见 app/agent/mcp_stdio.py）
├── installer/kwey.iss      # Inno Setup 6 脚本（自定义安装位置 + 注册表已安装标记 + 卸载保留数据）
├── tools/make_icon.py      # 从 kwey-appicon.svg/png 生成 static/icons/kwey.ico（7 尺寸）
├── models/bge-small-zh-v1.5/  # 本地 embedding 模型（ONNX，24MB，随包分发）
├── app/
│   ├── config.py           # .kwey/settings.json 读写（P1 + M2 + Wave B 设置字段）
│   ├── runtime.py          # 冻结包适配：资源根 / 用户数据目录 / 标准流重定向
│   ├── paths.py / models.py / events.py / server.py / update.py / diagnose.py
│   ├── agent/              # M2：mcp_server / auth / provider / ops / registry / journal
│   ├── views/              # B1：query（内存查询引擎）/ schema（字段推断）/ store（*.base）
│   ├── index/              # SQLite FTS5 + 链接图 + sqlite_vec / onnx_embedder / models
│   ├── parser/             # frontmatter / wikilink / tags / renderer / outline
│   ├── vault/              # VaultService 统一写路径 + watcher + 链接重写 + 回收站 + snapshots + registry（最近知识库）
│   └── api/                # REST 路由（system/vaults/notes/files/search/graph/trash/templates/export/
│                           #   agent/organize/history/provider/views/vector/update/diagnose/inbox）
├── static/
│   ├── index.html          # 三栏 + ribbon + 面板 + 浮层 + 设置页 + 选择知识库/开屏
│   ├── css/                # themes/base/layout/panels/shell/editor/splash
│   ├── js/                 # 84 个自有 ES Module（无构建链，tools/check_frontend.py 统计），含 bases / diagnose / capture / inbox
│   └── vendor/codemirror/  # vendored CM5（缺失时自动降级增强 textarea）
├── tests/                  # pytest：解析器/索引/写路径/API/P1/M2/契约矩阵/视图/向量/体检
└── docs/                   # ARCHITECTURE.md / PRD.md / PRODUCT-PLAN.md / QA-REPORT.md / 图
```

## 架构硬约束

1. **磁盘 Markdown = 唯一事实源**：删掉 `.kwey/` 后重启，索引自动整库重建，内容零丢失（G4）。
2. **统一写路径**：一切写操作经 `VaultService`：`RLock → 原子写盘 → 自写记录 → 防抖增量索引 → EventBus 广播`；UI、REST、MCP、ops apply 共用此通道。git 快照是写路径的可选挂钩，失败只记日志、绝不阻断写入。
3. **路径约定**：API 全程 vault 相对正斜杠路径；`.kwey/` `.trash/` `.git/` `templates/` 不可经普通路径 API 写入。
4. **API 响应**：统一 `{code, data, message}`；错误码 400/401/403/404/409/500。
5. **性能**：1000 笔记全文搜索（含操作符）稳态 ≤200ms。

## 测试

```bash
python -m pytest tests/ -v            # 全量：tests/ 下全部用例（约 1700+，含 docx/图片编辑/OCR 集成测试）
python tools/run_tests.py perf        # 仅性能基准（等价 pytest tests/ -m perf）
python tools/bench.py                 # 规模基准（1k/10k/50k 合成库：建索引/搜索/重开/内存），见 docs/benchmarks/README.md
```

## 已知限制 / 未实现

- **docx 应用内编辑面向基础排版**：分栏、文本框、浮动图片、页眉页脚正文等复杂排版会在写回时简化或丢失（保存前自动备份原文件到 `.kwey/backups/`，可随时找回）；需要完整排版请用查看器「外部打开」走 Word/WPS。`.doc` 老格式保持只读 + 外部打开。
- **图片编辑仅覆盖静态位图**（png/jpg/jpeg/webp/bmp/tif/tiff）；gif 动图、svg、heic/avif 不提供写回，避免动画丢失或编码缺失。OCR 为本地小模型，手写体/复杂版式识别率有限。
- ⚠️ **值班「试跑」会真调模型、真计费**：配置了 Provider 时，值班试跑会发起真实补全请求（按你的 endpoint 计费）；会话蒸馏只做规则抽取，不调用模型。只想验证流程时，请先在设置页把 endpoint 清空——此时值班走规则版，不产生任何调用。质检与演示前务必确认这一点。
- **值班 / 会话蒸馏的人工审批**：提案不会自动落盘。批准是两步——先返回改动清单，人确认后才签发一次性凭据并写入；凭据绑定提案 id + 版本 + 哈希，用后即废。桌面端与浏览器走同一套应用内确认框。
- 编辑器为 **CodeMirror 5**（vendored）；`split` 指同一篇笔记的源码+预览并排；**P1-19 两篇独立笔记对照编辑已实现**：`Ctrl+Shift+S` / 工具栏分屏按钮 / 文件树与标签右键「在右屏打开」，副屏有独立标签栏、独立编辑器实例与独立保存（`splitview.js` + `tabs.paneState('secondary')`）。
- FTS5 中文为按字切分；`/api/search?mode=hybrid` 已做 FTS+向量+链接图 RRF 融合，但默认无 `chromadb`，此时**自动降级为纯 FTS**（结果等价、返回 `data.vector.backend="null"`）。设置页「向量检索」可开启并重建索引；模型填 `hashing` 用免下载词向量，填 `bge-small-zh-v1.5` 需先装 `sentence-transformers`（首次联网下载）。
- **PDF 导出已落地**：`format=pdf` 走 reportlab（已在 requirements，纯 Python 开箱可用）或 weasyprint（可选，保真更高）；命令面板「导出当前笔记为 PDF」「打印 / 另存为 PDF」。无引擎时明确 400 并引导 `format=print`。
- **F2 每日自动推送已接线**：设置页「每日自动推送」区块（仓库地址 + 绑定按钮、开关、远端、分支、时间、提交模板、包含目录）+ 命令面板入口；启动与切换 vault 时自动补推，`pull --rebase` 冲突暂停。远端地址在应用内绑定（写入仓库 `.git/config`），凭据交给系统 git credential helper；分支留空自动跟随当前分支。
- **未实现**：F4 中的「会话式批量整理」已有 M2 organize 近似能力；真正未做的仅**移动端原生**。F1 编译、F2 推送、F3 记忆、F4 RAG/复习/剪藏/pulse、P2 Canvas/周期/插件/自定义 CSS/**Slides 幻灯片**均已落地（Slides：命令面板「演示当前笔记（幻灯片）」，按 `---` / `##` / `#` 分页，←→/空格翻页、Esc 退出）。
- MCP 为自研最小 JSON-RPC（未装 `mcp` SDK 也可运行），29 个工具；提供两种传输：**stdio**（`kwey_mcp.py`，本地管道无 token，父进程即信任边界）与 **Streamable HTTP**（`POST /api/agent/mcp`，运行中的服务上复用 Kwey token 鉴权，写入实时进 watcher/EventBus）。HTTP 与 stdio 共用 `KweyMCPServer.handle`，工具结果一致；JSON-RPC 错误仍以 HTTP 200 + `error` 返回。
- **写入归因**：写类工具都会把 `{role, name, action, path, ts}` 落到 `.kwey/agent-journal.jsonl`，可用 `GET /api/agent/audit?actor=<token名>` 或工具 `kwey.audit` 查询——外部 agent 用自己的 token 写入后可按名字定位它改过什么。
- `/ws/events` 渐进式鉴权：带 `?token=` 严格校验三级 token（无效 close 4401 / 权限不足 4403）；无 token 仅本地回环放行（浏览器 UI / TestClient）。远端Exposure 前务必启用 token。
- Provider 需在设置页配置 endpoint 才能用「指令生成 ops」；未配置时整理面板的本地规则（标签 / 建链）仍可用。
- **API Key 输入框**：用可换行的 textarea（长 key 完整可见、默认圆点遮盖、可切「显示」）；设置页本地 UI 会自动 bootstrap token 并带 token 保存 Provider 配置——A4 鉴权后不带 token 会 401，已修复。
- git 快照**默认关闭**（不擅自在用户 vault 里 `git init`）；开启后每次写盘自动提交，可用 `/api/history` 查时间线与回滚。
- SSE `/api/agent/events` 需 `X-Kwey-Token` 头；浏览器内 UI 用 `/ws/events`（可选 `?token=`），EventSource 无法带自定义头。
- 图谱为自研 SVG 力导向（非 D3），节点 >500 时 O(n²) 计算偏重；支持滚轮缩放、拖拽平移与双击复位。
- `templates/` 被索引忽略，模板 frontmatter 占位符须加引号（`title: "{{title}}"`）；大纲基于已落盘正文。
- pywebview 模式依赖系统 WebView2 运行时；不可用时自动降级浏览器模式。

## 工程闸门（Phase 2 / Phase 4）

- **分层测试入口**：`python tools/run_tests.py fast`（日常改动，15 个核心测试文件白名单）、`full`（发版前全量）、`e2e`（真实浏览器）、`frontend`（静态检查 + E2E）、`perf`（仅性能基准，1000 笔记搜索 ≤200ms / 切换器 ≤300ms，约 45s；同样包含在 full 与 CI 中）。直接跑 `python -m pytest tests/ -q` 等价 `full`；真实浏览器 E2E 默认跳过，不影响单测速度。CI 见 `.github/workflows/ci.yml`（Windows + Linux × Python 3.11/3.12 矩阵）。
- **fast 提速（实测 51s → pytest 内 13.4s / 含启动总墙钟约 16s）**：`run_tests.py fast` 设置 `KWEY_FAST_FIXTURES=1`，`tests/conftest.py` 据此启用三项加速——① 预建一份含完整索引的 vault 模板，每个用例只写笔记并复制 `index.db`/`duty.db`（`open_vault()` 命中 `index_ready_at` 后只做 `restore_graph`，省掉建表与全量扫描）；② session 级复用 app 与 HTTP 客户端，省掉每用例的路由注册；③ 快速模式跳过完整 lifespan（白名单不含 WS / 生命周期用例），每个用例仍复制到**独立** `tmp_path`，磁盘隔离不变。未设该变量时 fixture 逻辑与原来完全一致。`tools/check_frontend.py` 的 84 个模块语法检查改为并发（12 workers），5.8s → 1.5s，并用故意损坏的探针验证过不漏报、不误报。
- **Phase 3 结构**：`app/runtime_context.py` 用不可变 `VaultRuntimeContext` 原子替换整组 vault 实例（`app.state.runtime` 是永不缓存旧实例的代理）；`VaultService` 门面只保留锁/索引/事件编排，笔记、文件、富文本三组操作分别在 `app/vault/{note_ops,file_ops,doc_ops}.py`；Agent 契约框架在 `app/agent/contract.py`，29 个工具实现由 `app/agent/tools/handlers.py` 提供，`registry.py` 只保留注册表与 `invoke` 编排。第二批：`app/duty/schema.py`（值班 DDL 与状态机常量）、`app/agent/session_distill_{text,store}.py`（会话蒸馏算法层 / 草案存储层，原文件为 11 行门面）、`static/js/duty/normalize.js`（15 个纯归一化函数）、`static/js/graph-layout.js`（13 个力导向/几何函数）、`static/js/canvas-geometry.js`（缩放、包围盒、坐标与框选纯几何）。对外签名全部不变。
- **面板级 E2E**：`tests/e2e/test_panels.py` 对值班 / 画布 / 图谱三类重面板做「点开 → 读 DOM → 关掉」验收，并在真实浏览器里动态 import 三个抽出的前端模块直接断言纯函数结果；同时收集 `pageerror`，拆分后出现未定义引用会立即失败。
- **前端静态检查**：`python tools/check_frontend.py`，检查 84 个自有 ES module 的语法（`node --input-type=module --check`）、`innerHTML` 等危险 DOM sink 分类，并与 `tools/frontend-baseline.json` 对比防止膨胀/新增未转义插值；已由 `tests/test_frontend_lint.py` 纳入每次全量 pytest。基线按内容指纹记录，插入行号不会误报。
- **前端工程链（devDependency，轻量）**：`package.json` 只声明 `esbuild` 与 Node 脚本，运行时仍直载 `static/js` 原生 ES Module（零构建不变）。`npm install && npm test` 用 Node 内置 `node:test` 跑 `tests/js/*.test.mjs` 纯函数单测（值班格式、Bases 逻辑、聊天上下文、画布几何、图谱工具）；`npm run check`（`tools/frontend-build.mjs --check`）对 `app/splash/slides` 三个入口做真实 bundle（不落盘），能发现单文件语法检查漏掉的断导入（已借此修掉 `editor.refresh()` 未定义导出）。`tests/test_frontend_units.py` 已纳入 fast 与全量 pytest，CI 另跑 `npm ci / npm test / npm run check`。
- **文档口径校验**：`python tools/check_docs.py` 校验 README 中的模块数、MCP 工具数、fast 白名单文件数、E2E 用例数与仓库实际一致，已由 `tests/test_docs_consistency.py` 纳入 fast 与全量 pytest；改这些数字时同步 README 即可。
- **真实浏览器冒烟**：`KWAY_E2E=1 python -m pytest tests/e2e -q`（15 个用例，约 20 秒，起真实 `main.py --server`；覆盖文件树、双链预览、改名重写、Ctrl+O/P/Shift+F、主题与标签刷新恢复、XSS 回归、精简模式边界）。**每次大改前端后必跑** `python tools/check_frontend.py --e2e`（lint + E2E 一次跑完）。
- **结构化日志**：`%LOCALAPPDATA%\Kwey\logs\telemetry.jsonl`（JSON Lines）。记录 `/api/*` 按模块的耗时与状态、慢请求、LLM 调用耗时/失败类型、SQLite 连接与锁等待、前端未捕获异常。测试可用 `KWEY_TELEMETRY_DIR` 重定向。
- **核心内核 vs 扩展层**：清单唯一真源在 `app/extensions.py`（核心层始终启用、零回归；扩展层 8 组）。开关按 vault 存 `.kwey/extensions.json`，API 为 `GET/PUT /api/extensions`；设置页「常规 → 扩展与精简模式」可一键开启精简模式或单独关闭分组，收起对应命令面板入口，不删数据、不改后端路由。默认全部启用。
- **仓库边界**：三套官网（`site/` `site-v2/` `site-v3/`）、LeiBox 演示源与技能配置（`tools/leibox/` `.agents/` `skills-lock.json` `static/leibox-preview.html`）已移出主仓跟踪（磁盘保留、已忽略），归档分支 `archive/website-and-agents-20261215` 保存移出时的完整状态；运行时产物 `static/js/leibox/*.js` 与 `static/css/leibox.css` 仍入库。`.workbuddy/` 为工具数据目录，保留磁盘、勿删除。
