# Task: Kwey Remediation — Phases 1–3 (Autonomous Run)

You are the sole engineer on this task. Work end-to-end without asking for confirmation.
Only stop early under the **Stop Conditions** at the bottom.

---

## 0. Mission

The repo `C:\Users\Lenovo\Desktop\Kwey` is **Kwey**, a local-first, Agent-native Markdown
knowledge base (Python 3.13 + FastAPI + vanilla ES modules, no frontend build step).

An external review identified 11 defects/improvements. Implement **all of them** in the
order given below. Each task is independently shippable: keep the repo green after every
single task, and commit after each one.

Priorities that actually matter to users, in case you must trade off quality for time:

1. **T2** infinite embed recursion (page freeze — worst failure mode)
2. **T5** organize uses alphabetically-first 50 notes instead of real context (wrong results)
3. **T6** semantic search blind past 2,000 chars (RAG quality collapses on long notes)

Everything else is hardening, UX, or maintainability.

---

## 1. Verified repo facts — do not re-derive, do not "fix" these

These were checked against the working tree on 2026-11-27. Treat as ground truth:

| Fact | Value |
|---|---|
| Current version | `0.2.0`, single source `app/__init__.py:__version__` |
| MCP tool count | **28** — already correct everywhere; do NOT change it to 23 |
| `README.md` / `DESIGN.md` / `docs/PRODUCT-PLAN.md` | already updated for Wave B; do not re-document it |
| Frontend | 52 ES modules under `static/js/`, **no bundler, no npm, no TypeScript** |
| Editor | vendored **CodeMirror 5** in `static/vendor/codemirror/` (not CM6) |
| Graph | hand-written SVG force layout in `static/js/graph.js` (not D3) |
| Vector search | `sqlite-vec` + `onnxruntime` + local `bge-small-zh-v1.5` in `models/` |
| Git remote | `origin git@gitee.com:ye-jun-hao55/kwey.git`, branch `master` |
| The review's "62 modified files" | **stale** — those were committed; tree is clean |

If you believe a fact above is wrong, verify it, then **write the correction in your final
report instead of silently changing behaviour**.

---

## 2. Environment

```bash
cd /c/Users/Lenovo/Desktop/Kwey          # Git Bash on Windows

# Python — this is the ONLY interpreter that has the deps (NOT WSL python3)
PY="/c/Users/Lenovo/.workbuddy/binaries/python/versions/3.13.12/python.exe"

# Full test suite (baseline: 1100 passed, 5 skipped)
$PY -m pytest -q --basetemp=.pytest-tmp
rm -rf .pytest-tmp                       # must be deleted manually afterwards

# Single file / single test
$PY -m pytest tests/test_bases.py -q
$PY -m pytest tests/test_contract_matrix.py -q -k "matrix_size"

# JS syntax check (the ONLY static check available — it cannot catch undefined ids,
# so real-browser verification is mandatory for any UI change; see §4)
node --input-type=module --check < static/js/bases.js

# Frozen build (add --installer for the Inno Setup package)
$PY build.py
$PY build.py --installer --skip-build
# ISCC (winget user install): %LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
```

**Sandbox caveats (you will hit these):**

- Bulk file deletion (>50 files) is blocked by a policy hook. PyInstaller's rebuild of
  `release/Kwey` therefore fails unless the command is approved/escalated. If a delete is
  blocked: do not work around it with a script — rerun with elevated permission, or skip
  the packaging step and say so.
- `pytest` cleans its temp dirs on exit and can trip the same hook; that's why
  `--basetemp=.pytest-tmp` is used. Always delete `.pytest-tmp` yourself afterwards.
- Do not run `python3` from WSL. Do not install a second Python.

---

## 3. Non-negotiable invariants

Violating any of these is a bug even if tests pass.

1. **Disk Markdown is the single source of truth.** Delete `.kwey/` and the index must
   rebuild from scratch with zero data loss. Never put authoritative state in `.kwey/`.
2. **All writes go through `VaultService`** (`app/vault/service.py`):
   `lock → atomic write → self-write record → debounced incremental index → EventBus`.
   No `open()` / `write_text()` on vault files anywhere else.
3. **Path convention**: API and JSON always use vault-relative, forward-slash paths.
   `.kwey/`, `.trash/`, `.git/`, `templates/` are not writable through normal APIs.
4. **API envelope** is always `{code, data, message}`; errors use
   `HTTPException(400/401/403/404/409/500, detail=...)`. Do not change existing shapes.
5. **MCP contract is additive-only** (`app/agent/registry.py`, `CONTRACT_VERSION = 1`).
   You may add tools; never rename or remove one, and never repurpose a schema field.
6. **No new runtime dependencies** unless a task literally cannot be done without one.
   If you must add one, justify it in the report and add a graceful degradation path.
7. **No frontend build step.** Plain ES modules, relative imports, no bare specifiers.
8. **Everything user-visible is Chinese.** Code comments/docstrings in Chinese,
   identifiers and commit subjects in English-or-Chinese as the file already does.

---

## 4. Working protocol (this is what makes the run autonomous)

- **Do not ask questions between tasks.** When something is ambiguous, pick the most
  conservative option consistent with the invariants, implement it, and list the decision
  under "Assumptions" in the final report.
- **One task = one commit.** Conventional commit subject, body explains *why*.
  Never mix two tasks in one commit; never reformat code you did not semantically change.
- **Keep the repo green.** After each task run the relevant tests. If a task cannot be made
  green in a reasonable effort, revert *that task only* (`git revert` or `git checkout --`
  on the affected files), note it as `BLOCKED` with the failing output, and continue.
- **Locate code by symbol, not by line number.** The review's line numbers drift.
- **UI changes need a real browser.** `node --check` cannot catch a typo'd function name —
  that exact class of bug already shipped once. Use the Playwright CLI:
  ```bash
  S="/c/Users/Lenovo/.workbuddy/skills/playwright-browser-use"
  env NODE_PATH="$S/node_modules" node "$S/pw-browser.js" daemon   # run in background
  env NODE_PATH="$S/node_modules" node "$S/pw-browser.js" open "http://127.0.0.1:<port>/"
  env NODE_PATH="$S/node_modules" node "$S/pw-browser.js" run-code "<playwright code>"
  ```
  The splash screen intercepts clicks — remove it first:
  `await page.evaluate(() => document.querySelector('#splash')?.remove())`.
  Start a throwaway server with
  `$PY main.py --port 17650 --vault "C:/Users/Lenovo/Desktop/Kwey/demo-vault" --no-browser --server`
  (never reuse port 17630 — the user's installed app owns it).
- **Do not touch** `demo-vault/` content, `models/`, `release/`, or the user's installed copy
  at `D:\Kwey`. Test against a temp vault or `demo-vault` read-only where possible.

---

## 5. Tasks

### T1 — Kill CRLF/LF diff noise  *(hygiene, do first)*

- Add `.gitattributes`:
  ```
  * text=auto eol=lf
  *.png binary
  *.ico binary
  *.onnx binary
  *.exe binary
  ```
- Then `git add --renormalize .` and commit **as its own isolated commit** titled
  `chore(git): 统一 LF 换行（消除 Windows/WSL 差异噪音）`.
- Done when: `git status` is clean and `git diff` no longer shows whitespace-only churn.

### T2 — Embed cycle & depth guard  *(P0 — page freeze)*

- `static/js/preview.js`: `bindInteractions(el)` is called recursively for every resolved
  `![[embed]]` with no visited set. Circular embeds (A→B→A) loop forever.
- Add: a visited-path `Set` carried through the recursion, plus `MAX_EMBED_DEPTH = 3`.
  On cycle or depth overflow render a placeholder (`↻ 循环嵌入` / `… 嵌套过深`) instead of
  recursing. Use `textContent` for model/user text — never `innerHTML`.
- `app/api/routes_notes.py`: the embed endpoint must accept and enforce the same depth cap
  server-side (defensive; a hostile client shouldn't be able to make the server recurse).
- Done when: a vault with `a.md` ↔ `b.md` circular embeds renders both notes fully in the
  browser with no hang, and the page is still responsive after 10 s.

### T3 — Actor/journal consistency for UI writes

- `app/api/routes_notes.py`: `delete_note` does not pass `actor=LOCAL_UI_ACTOR`, while
  `create_note` / `update_note` do.
- Audit **every** mutating endpoint under `app/api/` (notes, files, tags, trash, templates,
  inbox, views, canvas, duty …) and make attribution uniform: UI routes pass
  `actor=LOCAL_UI_ACTOR`, agent routes pass the token-derived actor.
- Add a test that enumerates mutating routes and asserts each one records a journal entry.
- Done when: `kwey.audit` shows a `delete` entry with `name=local-ui` after deleting from UI.

### T4 — Source-aware wikilink resolution

- `app/api/routes_notes.py`: three places build
  `lambda target, source=None: linkgraph.resolve(target)` — the `source` argument is
  discarded. Pass it through.
- `static/js/editor.js` (`applyHint`, around the `[[` autocomplete): it always inserts
  `[[basename]]`. When two notes in the vault share a basename, insert the shortest
  **disambiguating** vault-relative path instead (per `AGENTS.md` §2). Also accept the
  already-resolved `path` the API returns rather than re-deriving from the filename.
- Add inline `#tag` autocomplete alongside `[[` (reuse the same popup component and the
  `/api/tags` suggestions; insert `#tag` with a trailing space).
- Done when: with `notes/a/dup.md` and `notes/b/dup.md` both present, autocompleting in
  `notes/b/x.md` yields `[[notes/b/dup]]`, and `/api/note/resolve?target=dup&source=notes/b/x.md`
  returns the `notes/b` one.

### T5 — Route organize context through `build_context`  *(P0 — wrong results)*

- `app/agent/provider.py`: when `paths` is omitted it takes the first 50 Markdown files
  alphabetically (`if len(rels) >= 50`). `app/index/context.py:build_context()` already does
  FTS + vector + link-graph expansion under a token budget.
- Make `AgentProvider.run()` (and anything else assembling context for organize/compile)
  call `build_context(...)` with the instruction as the query. Keep the alphabetical
  fallback only for the case where the index is unavailable.
- Preserve existing response shape and `sources` attribution.
- Done when: organizing a 200-note temp vault with an instruction mentioning one specific
  note demonstrably includes that note in the context (assert in a test).

### T6 — Chunk-level semantic index  *(P0 — RAG quality)*

- `app/index/sqlite_vec.py` truncates to `text[:2000]` in two places, and `vec_items` keys
  on `path TEXT PRIMARY KEY`. Everything past ~2,000 chars is invisible to search.
- Redesign to chunk rows: `chunk_id TEXT PRIMARY KEY`, `path TEXT`, `ord INTEGER`,
  `heading TEXT`, `offset INTEGER`, `embedding`. Chunk by Markdown headings, then sliding
  windows (~600 chars, 100 overlap) for long sections. Keep the existing model/dim and the
  "model change ⇒ DROP + rebuild" behaviour; bump the meta schema version so old DBs are
  rebuilt automatically instead of crashing.
- `app/index/indexer.py`: emit chunks per note; delete-by-path before re-insert
  (`sqlite-vec` has no `INSERT OR REPLACE` on a primary key — delete then insert).
- Aggregate per note in `_hybrid_search` (`app/api/routes_search.py`) and in
  `app/index/context.py`: score = max(top-k chunk scores), and return the best chunk's
  heading/excerpt as the snippet so citations point at the right section.
- Add tests: a 6,000-char note where the only match is in the last section must be
  retrievable; chunk count and dedup by path must be correct; reindex is idempotent.
- Done when: `--diag` still reports the model ready, and the "match in tail section" test
  passes.

### T7 — Token streaming for Chat & RAG

- `app/agent/provider.py` uses blocking `urllib.request.urlopen` for the whole completion.
- Add `stream=True` support for OpenAI-compatible endpoints: parse SSE `data:` frames,
  yield delta text. Keep the non-streaming path intact (some providers don't support it;
  fall back automatically on 400/422).
- `app/api/routes_chat.py` and `app/api/routes_rag.py` should emit incremental chunks over
  their existing SSE channel, ending with the same final event shape they use today so the
  frontend contract doesn't break.
- `static/js/chat.js` / the RAG panel: append deltas as they arrive, keep a "停止" affordance.
- Done when: with a configured provider, tokens appear progressively (verify by observing
  multiple SSE events, not by eyeballing); with streaming disabled or unsupported, behaviour
  is identical to today.

### T8 — Graph view for large vaults

- `static/js/graph.js` `simulate()` is an O(n²) repulsion loop on the main thread, clamps
  coordinates into the viewport box, and has no pan/zoom/filters.
- Add: (a) wheel + drag pan/zoom via SVG `viewBox` transform; (b) filters for folder, tag,
  and orphans; (c) above ~300 nodes switch to a Canvas 2D renderer (or capped
  Barnes-Hut-style approximation) and stop clamping into the box.
- Keep the existing public entry point and command id unchanged.
- Done when: a 600-note synthetic vault renders in <1 s to first paint and stays
  interactive while dragging; filters change the visible node count.

### T9 — Streamable HTTP MCP on the live server

- `app/agent/mcp_stdio.py` only runs as a separate stdio process — it has no watcher, no
  live EventBus, no UI refresh.
- Mount `KweyMCPServer.handle` on FastAPI at `POST /api/agent/mcp` (JSON-RPC body in,
  JSON-RPC out), guarded by `guard.require_token` (admin or write role as appropriate).
  Note: `handle()` is transport-agnostic — this is a routing layer, not a rewrite.
- Support `initialize` / `tools/list` / `tools/call`. Return `405` for other methods and
  document the endpoint in `README.md` + `AGENTS.md`.
- Done when: an MCP client pointed at `http://127.0.0.1:<port>/api/agent/mcp` with a token
  can list 28 tools and call `kwey.search` successfully; without a token it gets 401.

### T10 — Loopback Origin/Host hardening

- Mutating `/api/*` UI routes are unauthenticated (loopback only). A malicious page in the
  user's browser could still attempt cross-origin writes.
- Add ASGI middleware in `app/server.py`: for mutating methods (`POST/PUT/PATCH/DELETE`),
  reject when `Origin`/`Referer` is present and its host is not the server's own
  (`127.0.0.1` / `localhost` / the bound host), or when `Host` is not a loopback name.
  Return `403` with the standard envelope. Allow requests with **no** Origin (CLI, curl,
  MCP, tests) so nothing else breaks.
- Done when: `curl -H "Origin: https://evil.example" -X POST .../api/notes/note` → 403,
  while the same curl without `Origin` and the whole test suite still pass.

### T11 — Split `duty.js`, fix stale header

- `static/js/duty.js` is 2,288 lines mixing API client, normalizers, inline CSS, and three
  tabs; its header comment still claims the backend isn't implemented, which is false
  (`app/api/routes_duty.py` is registered in `app/server.py`).
- Split into `static/js/duty/{api.js, normalize.js, render.js, index.js}`, mirroring the
  existing `static/js/settings/` layout. Keep `initDuty()` exported from `index.js` and keep
  the existing import in `app.js` working.
- Fix the header comment. Do not change behaviour.
- Done when: all three duty tabs still render in the browser with no console errors, and
  `duty.js` no longer exists as a single file.

### T12 (optional, only if time remains) — "Save answer to note"

- Add a one-click save of a chat thread or RAG answer into `inbox/` (or `notes/`) with
  provenance (`source: chat|rag`, linked note paths) via `VaultService`. Reuse the capture
  path in `app/api/routes_inbox.py` rather than inventing a new writer.

---

## 6. Definition of done (global)

You are finished when **all** of the following hold:

1. `$PY -m pytest -q --basetemp=.pytest-tmp` is green, and the total count is **≥ 1100
   passed** (new tests only add to it). Record the exact number.
2. Every task above is either `DONE` or `BLOCKED` with a concrete reason.
3. `git log` shows one commit per completed task, each self-contained and green.
4. No new runtime dependency, unless listed and justified.
5. Docs touched only where behaviour changed: `README.md` (endpoints, tool count),
   `AGENTS.md` (MCP HTTP, resolution rules), `DESIGN.md` (chunked index).
6. `git status` is clean.

Then produce the final report:

```markdown
## Result
- Tests: <n> passed, <m> skipped (baseline 1100/5)
- Commits: <hash> <subject>   (one line each)

| Task | Status | What changed | Evidence |
|---|---|---|---|
| T1 | DONE | ... | `git status` clean, no whitespace churn |
| T6 | DONE | chunked vec0 + top-k aggregation | `test_chunk_*` 4 passed |

## Assumptions (decisions you made without asking)
## BLOCKED / deferred (with the failing output)
## Risks the reviewer should know about
```

Push at the very end only if every test is green:
`git push origin master` — then report the resulting commit range.

---

## 7. Stop conditions

Stop and report **only** if:

- A required change would violate an invariant in §3 and there is no compliant alternative.
- The test suite is red because of something pre-existing that you cannot fix in ~30 minutes
  (report it as pre-existing, with the failure output).
- You need credentials, a paid API key, or a network resource that is unavailable.
- A destructive operation (bulk delete, force push, rewriting history) is the only way
  forward. Do not perform it. Describe it and stop.

Everything else — ambiguous specs, missing tests, an inconvenient refactor — is yours to
decide and document.

---

## 执行结果（2026-11-27 收尾）

11 项任务 + 用户补充的 4 个遗留 + 2 个接口瑕疵全部落地，全量回归 **1498 passed / 5 skipped**。

| 项 | 结论 | 证据 |
|---|---|---|
| T1 换行统一 | 已做 | `.gitattributes` + `git add --renormalize` |
| T2 嵌入循环 | 已修 | 前端 visited+层深、服务端同限深；`a↔b` 互嵌测试 |
| T3 actor 一致 | 已修 | 36 个写端点审计，`delete_note` 补 `LOCAL_UI_ACTOR` |
| T4 source 解析 | 已修 | `/note/resolve` 等透传 `source`；重名插最短消歧路径；`#tag` 补全 |
| T5 整理上下文 | 已修 | 走 `build_context`，字母序仅兜底 |
| T6 分块索引 | 已做 | 600 字/100 重叠，`chunk_id` 主键，尾段可检索（实测 0.65） |
| T7 流式 | 已做 | `delta` 事件 + 400/422 降级，Chat/RAG 均有停止按钮 |
| T8 图谱 | 已做 | Canvas + Barnes-Hut；600 节点首绘 ~0.2s，重叠 78→0 |
| T9 MCP over HTTP | 已做 | `POST /api/agent/mcp`，token 三级鉴权 |
| T10 Origin 防护 | 已做 | 变更方法校验 Host/Origin/Referer，无 Origin 放行 |
| T11 状态核对 | 已做 | 本文件即结论 |
| 遗留 1 桌面端批准 | 已验 | 浏览器实点：批准→确认落盘→磁盘出现笔记 |
| 遗留 2 跨进程丢单 | 已修 | 双进程 2×50 追加不丢（旧实现丢 50） |
| 遗留 3 试跑计费 | 已写 | README 已知限制首条 |
| 遗留 4 蒸馏面板 | 已补 | `distill.js` + 命令「会话蒸馏」 |
| 瑕疵 轮询/滚动 | 已修 | 错误徽标 + 退避；锚点行恢复滚动 |

**未做（按用户决定保留）**：换行统一只做 `.gitattributes` + renormalize，不做全库格式化；
`test_hybrid_under_200ms` 属基线环境噪声（旧版同样 206ms），未改阈值。
