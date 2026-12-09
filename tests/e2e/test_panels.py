"""Phase 3 前置条件：值班 / 画布 / 图谱三类重面板的真实浏览器验收集。

大文件拆分前先固定「点开 → 读 DOM → 关掉」的基线：单测与 node --check
盖不住 ES module 的运行时未定义引用，拆分后这套用例必须继续全绿。
"""

from __future__ import annotations


def run_command(page, keyword: str) -> None:
    """命令面板模糊匹配并执行第一条结果。"""
    page.keyboard.press("Control+p")
    page.locator("#palette-input").wait_for(state="visible", timeout=5000)
    page.locator("#palette-input").fill(keyword)
    page.wait_for_function(
        "() => document.getElementById('palette-results')"
        ".querySelectorAll('.result-item').length > 0",
        timeout=5000,
    )
    page.locator("#palette-results .result-item").first.click()


def close_overlay(page, selector: str) -> None:
    page.keyboard.press("Escape")
    page.locator(selector).wait_for(state="hidden", timeout=5000)


def collect_errors(page):
    """收集未捕获的浏览器异常：拆分后的模块若存在未定义引用会在这里暴露。"""
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    return errors


def test_duty_panel_opens_renders_and_closes(page):
    errors = collect_errors(page)
    run_command(page, "值班")
    page.locator("#overlay-duty").wait_for(state="visible", timeout=8000)
    body = page.locator("#duty-body").inner_text()
    assert body.strip(), "值班面板正文不应为空"
    assert "失败" not in body[:80] or len(body) > 20, "值班面板应完成渲染而非只剩错误提示"
    # 抽出的归一化模块必须在真实浏览器里可加载且行为正确
    norm = page.evaluate("""async () => {
        const m = await import('/static/js/duty/normalize.js');
        const list = m.normalizeList({ items: [1, 2, 3], total: 3 }, 'items');
        return { count: list.items.length, total: list.total, str: m.str(null), num: m.num('7') };
    }""")
    assert norm == {"count": 3, "total": 3, "str": "", "num": 7}
    close_overlay(page, "#overlay-duty")
    assert not errors, f"值班面板出现未捕获异常：{errors}"


def test_canvas_panel_opens_renders_and_closes(page):
    errors = collect_errors(page)
    run_command(page, "画布")
    page.locator("#overlay-canvas").wait_for(state="visible", timeout=8000)
    assert page.locator("#canvas-viewport").count() == 1
    assert page.locator("#canvas-world").count() == 1
    # 工具按钮仍可点击（无异常）；几何函数直接动态 import 验证
    page.locator("#btn-canvas-fit").click()
    page.locator("#btn-canvas-zoom-in").click()
    page.locator("#btn-canvas-zoom-out").click()
    geom = page.evaluate("""async () => {
        const m = await import('/static/js/canvas-geometry.js');
        const fit = m.computeFit([{ x: 0, y: 0, width: 100, height: 80 }], 800, 600, 0.2, 4);
        const zoom = m.zoomTransform(1, 0, 0, 1.2, 400, 300, 0.2, 4);
        return {
            scale: fit.scale, tx: fit.tx,
            zoomScale: zoom && zoom.scale,
            clamp: m.clamp(9, 0, 3),
            hit: m.rectsIntersect({ x: 0, y: 0, w: 10, h: 10 }, { x: 5, y: 5, w: 10, h: 10 }),
        };
    }""")
    assert 0 < geom["scale"] <= 4
    assert abs(geom["zoomScale"] - 1.2) < 1e-6
    assert geom["clamp"] == 3 and geom["hit"] is True
    close_overlay(page, "#overlay-canvas")
    assert not errors, f"画布面板出现未捕获异常：{errors}"


def test_graph_panel_renders_svg_and_closes(page):
    errors = collect_errors(page)
    run_command(page, "图谱")
    page.locator("#overlay-graph").wait_for(state="visible", timeout=8000)
    svg = page.locator("#overlay-graph svg")
    assert svg.count() >= 1, "图谱应渲染 SVG 容器"
    page.wait_for_function(
        "() => document.querySelectorAll('#overlay-graph svg circle, "
        "#overlay-graph svg g.node, #overlay-graph svg .graph-node').length > 0",
        timeout=8000,
    )
    layout = page.evaluate("""async () => {
        const m = await import('/static/js/graph-layout.js');
        const nodes = [
            { x: 100, y: 100, vx: 0, vy: 0, r: 16, charge: 1 },
            { x: 200, y: 150, vx: 0, vy: 0, r: 16, charge: 1 },
        ];
        m.simulate(nodes, [{ a: nodes[0], b: nodes[1] }], 400, 300, 800, 600);
        const box = m.computeBounds(nodes, 10);
        return { finite: Number.isFinite(nodes[0].x) && Number.isFinite(nodes[0].y), width: box.x1 - box.x0 };
    }""")
    assert layout["finite"] is True and layout["width"] > 0
    page.keyboard.press("Escape")
    assert not errors, f"图谱面板出现未捕获异常：{errors}"
