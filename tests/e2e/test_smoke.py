"""Phase 2-A：把 QA-REPORT §5 的 10 项手工清单收敛为真实浏览器用例。

一轮共享同一个 server / browser，每个用例用独立 context（localStorage 隔离），
目标 30–60 秒内跑完。用例只断言用户可见结果，不碰内部实现细节。
"""

from __future__ import annotations

import json


def open_note(page, name: str) -> None:
    """点文件树打开笔记（走真实 UI 事件链，而不是直接调 API）。"""
    page.locator(f'#filetree .tree-row[data-path="{name}"]').first.click()
    page.wait_for_timeout(350)


def api(page, server: str, method: str, path: str, body=None):
    """经页面同源 fetch 调 API，复用浏览器上下文，避免额外 HTTP 客户端依赖。"""
    return page.evaluate(
        """async ({base, method, path, body}) => {
            const tk = localStorage.getItem('kwey.agent.token') || '';
            const opts = {method, headers: {
                'Content-Type': 'application/json', 'X-Kwey-Token': tk,
            }};
            if (body !== null) opts.body = JSON.stringify(body);
            const res = await fetch(base + path, opts);
            return await res.json();
        }""",
        {"base": server, "method": method, "path": path, "body": body},
    )


# 1. 已有 vault → 文件树渲染（QA §5-1 / §5-4 的骨架部分）
def test_file_tree_renders_notes(page):
    text = page.locator("#filetree").inner_text()
    assert "欢迎.md" in text
    assert "目标.md" in text
    assert "中文 文件名.md" in text


# 2. 预览渲染双链 / 断链 / 标签（QA §5-2 / §5-3）
def test_preview_renders_wikilink_broken_link_and_tag(page):
    open_note(page, "引用.md")
    page.wait_for_selector("#editor-preview .kwey-wikilink", timeout=10000)
    html = page.locator("#editor-preview").inner_html()
    assert 'data-exists="1"' in html, "已存在的双链应被解析为实链"
    assert 'data-exists="0"' in html, "断链应保留可点击创建提示"
    assert "kwey-tag" in html, "行内 #tag 应渲染为标签 span"
    assert "#读书/2026" in page.locator("#editor-preview").inner_text()


# 3. 改名 → 引用方重写 + 前端 Tab 标题同步（QA §5-4）
def test_rename_rewrites_backlinks_and_tab_title(page, server):
    open_note(page, "改名源.md")
    resp = api(page, server, "POST", "/api/files/rename",
               {"path": "改名源.md", "new_name": "改名源-已改.md"})
    assert resp.get("code") == 0, resp

    note = api(page, server, "GET", "/api/note?path=" + "改名引用.md")
    assert "改名源-已改" in json.dumps(note, ensure_ascii=False), "引用方双链应被自动重写"

    page.wait_for_function(
        "() => document.getElementById('tabs').innerText.includes('改名源-已改')",
        timeout=8000,
    )


# 4. Ctrl+O 快速切换（QA §5-5）
def test_ctrl_o_switcher(page):
    page.keyboard.press("Control+o")
    page.locator("#switcher-input").wait_for(state="visible", timeout=5000)
    page.locator("#switcher-input").fill("欢迎")
    page.wait_for_function(
        "() => document.getElementById('switcher-results').innerText.includes('欢迎')",
        timeout=8000,
    )


# 5. Ctrl+P 命令面板（QA §5-6）+ Phase 4 精简模式边界
def test_ctrl_p_palette_and_core_only(page):
    page.keyboard.press("Control+p")
    page.locator("#palette-input").wait_for(state="visible", timeout=5000)
    text = page.locator("#palette-results").inner_text()
    assert "搜索笔记" in text
    assert "新建笔记" in text
    assert "问我库" in text, "扩展命令默认应可见（零回归）"

    # 通过真实设置页开关开启精简模式，再确认扩展入口被收起、核心命令仍在
    page.keyboard.press("Escape")
    page.locator("#btn-settings").click()
    page.locator("#ext-core-only").check()
    page.wait_for_function(
        "() => { const el = document.getElementById('ext-core-only'); return !!el && el.checked; }",
        timeout=8000,
    )
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.keyboard.press("Control+p")
    page.locator("#palette-input").wait_for(state="visible", timeout=5000)
    narrowed = page.locator("#palette-results").inner_text()
    assert "搜索笔记" in narrowed
    assert "问我库" not in narrowed, "精简模式应收起扩展命令"

    # 复原到全部开启，并验证一键预设：精简默认（仅核心+视图）收起扩展命令
    page.keyboard.press("Escape")
    page.locator("#btn-settings").click()
    page.locator("#ext-core-only").uncheck()
    page.wait_for_function(
        "() => { const el = document.getElementById('ext-core-only'); return !!el && !el.checked; }",
        timeout=8000,
    )
    page.locator('#extensions-section [data-ext-preset="focused"]').click()
    page.wait_for_function(
        "() => (document.getElementById('extensions-section')?.innerText || '').includes('1/8')",
        timeout=8000,
    )
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.keyboard.press("Control+p")
    page.locator("#palette-input").wait_for(state="visible", timeout=5000)
    focused_text = page.locator("#palette-results").inner_text()
    assert "搜索笔记" in focused_text and "新建笔记" in focused_text
    assert "问我库" not in focused_text, "精简默认应只保留核心与视图入口"

    # 一键全开恢复扩展命令，避免污染同 session 后续用例
    page.keyboard.press("Escape")
    page.locator("#btn-settings").click()
    page.locator('#extensions-section [data-ext-preset="full"]').click()
    page.wait_for_function(
        "() => (document.getElementById('extensions-section')?.innerText || '').includes('全部 8 组扩展入口')",
        timeout=8000,
    )
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    page.keyboard.press("Control+p")
    page.locator("#palette-input").wait_for(state="visible", timeout=5000)
    assert "问我库" in page.locator("#palette-results").inner_text()
    page.keyboard.press("Escape")


# 6. Ctrl+Shift+F 全文检索（QA §5-8 的检索部分）
def test_ctrl_shift_f_search(page):
    page.keyboard.press("Control+Shift+F")
    page.locator("#search-input").wait_for(state="visible", timeout=5000)
    page.locator("#search-input").fill("冒烟测试")
    page.wait_for_function(
        "() => document.getElementById('search-results').innerText.includes('欢迎')",
        timeout=8000,
    )


# 7. 主题切换 + 刷新后保持（QA §5-9）
def test_theme_toggle_persists_after_reload(page):
    before = page.evaluate("document.documentElement.dataset.theme")
    page.locator("#btn-theme").click()
    page.wait_for_timeout(800)
    after = page.evaluate("document.documentElement.dataset.theme")
    assert after and after != before

    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#filetree .tree-row", timeout=20000)
    assert page.evaluate("document.documentElement.dataset.theme") == after


# 8. 预览区 XSS 回归：脚本不弹窗、危险节点不落地（Phase 1 消毒的真浏览器复核）
def test_preview_xss_is_inert(page, dialogs):
    open_note(page, "脚本注入.md")
    page.wait_for_function(
        "() => document.getElementById('editor-preview').innerHTML.length > 0",
        timeout=10000,
    )
    page.wait_for_timeout(300)
    html = page.locator("#editor-preview").inner_html()
    assert not dialogs, f"预览触发了原生弹窗：{dialogs}"
    assert "<script" not in html.lower()
    # 危险 URL 会被降级成纯文本（字面仍可见），所以按「是否形成可执行节点」断言，
    # 而不是按字符串出现与否 —— 否则会把安全的消毒结果误报为漏洞。
    assert page.locator('#editor-preview a[href*="javascript:"]').count() == 0
    assert page.locator("#editor-preview [onerror], #editor-preview [onclick]").count() == 0
    assert page.evaluate("window.__kwey_xss__ === undefined")


# 9. 多标签 + 刷新后 localStorage 恢复（QA §5-7）
def test_tabs_restore_after_reload(page):
    open_note(page, "欢迎.md")
    open_note(page, "引用.md")
    assert "欢迎" in page.locator("#tabs").inner_text()

    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#filetree .tree-row", timeout=20000)
    page.wait_for_function(
        "() => document.getElementById('tabs').children.length > 0",
        timeout=8000,
    )
    assert "欢迎" in page.locator("#tabs").inner_text()


# 10. 三栏布局、状态栏与中文路径（QA §5-10）
def test_layout_statusbar_and_chinese_path(page):
    assert page.locator("#ribbon").is_visible()
    assert page.locator("#statusbar").is_visible()
    open_note(page, "中文 文件名.md")
    page.wait_for_function(
        "() => document.getElementById('status-path').innerText.includes('中文')",
        timeout=8000,
    )
    assert "字数" in page.locator("#status-words").inner_text()
