"""编辑器撤销历史：载入笔记不算一次改动。

回归背景：刚打开的笔记切到「源码」后不做任何输入，按一次 Ctrl+Z 会把整篇正文撤掉
（编辑器把载入内容记进了撤销历史），随后自动保存把空正文写盘。
用例只看用户可见的结果：编辑器里的文字、保存状态与磁盘上的文件。
"""

from __future__ import annotations

import json

NOTE = "目标.md"
BODY_LINE = "被双链指向的目标笔记"


def _open_in_source(page, name: str) -> None:
    """点文件树打开笔记并切到源码模式，焦点放进编辑器。"""
    page.locator(f'#filetree .tree-row[data-path="{name}"]').first.click()
    page.wait_for_timeout(350)
    page.locator('#mode-switch [data-mode="source"]').click()
    page.wait_for_selector(".CodeMirror, .cm-editor", state="visible", timeout=8000)
    page.locator(".CodeMirror-code, .cm-content").first.click()


def _editor_text(page) -> str:
    # 兼容 CM6（默认 .cm-content）与设置回退的 CM5（.CodeMirror-code）
    body = page.locator(".cm-content")
    if body.count() > 0 and body.first.is_visible():
        return body.first.inner_text()
    return page.locator(".CodeMirror-code").inner_text()


def _disk_content(page, server: str, name: str) -> str:
    """经页面同源请求读取磁盘上的正文。"""
    data = page.evaluate(
        """async ({base, path}) => {
            const tk = localStorage.getItem('kwey.agent.token') || '';
            const res = await fetch(base + '/api/note?path=' + encodeURIComponent(path),
                {headers: {'X-Kwey-Token': tk}});
            return await res.json();
        }""",
        {"base": server, "path": name},
    )
    return json.dumps(data, ensure_ascii=False)


def _restore_default_mode(page, server: str) -> None:
    """切到源码会经设置接口持久化 editor_mode：用例结束恢复默认的分屏，避免影响同会话后续用例。"""
    page.evaluate(
        """async ({base}) => {
            const tk = localStorage.getItem('kwey.agent.token') || '';
            await fetch(base + '/api/settings', {
                method: 'PUT',
                headers: {'Content-Type': 'application/json', 'X-Kwey-Token': tk},
                body: JSON.stringify({editor_mode: 'split'}),
            });
        }""",
        {"base": server},
    )


def test_undo_right_after_opening_keeps_the_note(page, server):
    before = _disk_content(page, server, NOTE)
    _open_in_source(page, NOTE)
    assert BODY_LINE in _editor_text(page)

    for _ in range(5):
        page.keyboard.press("Control+z")
        page.wait_for_timeout(120)

    assert BODY_LINE in _editor_text(page), "刚打开的笔记按 Ctrl+Z 不应改动正文"
    assert "编辑中" not in page.locator("#status-save").inner_text(), "没有输入就不应进入编辑中状态"
    page.wait_for_timeout(1500)   # 超过自动保存的等待时间
    assert _disk_content(page, server, NOTE) == before, "磁盘上的笔记不应被改写"
    _restore_default_mode(page, server)


def test_typing_can_still_be_undone(page, server):
    _open_in_source(page, NOTE)
    page.keyboard.press("Control+End")
    page.keyboard.type("临时输入")
    assert "临时输入" in _editor_text(page)

    page.keyboard.press("Control+z")
    page.wait_for_timeout(200)

    assert "临时输入" not in _editor_text(page)
    assert BODY_LINE in _editor_text(page), "撤销自己输入的内容后，原有正文应保持完整"
    _restore_default_mode(page, server)
