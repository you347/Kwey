"""导出路由：把笔记导出为原始 Markdown、独立 HTML、打印 HTML 或服务端 PDF。"""

from __future__ import annotations

import base64
import importlib.util
import io
import mimetypes
import re
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException

from app.api import deps
from app.parser.renderer import render_markdown
from app.paths import normalize_rel

router = APIRouter(prefix="/api", tags=["export"])

# 独立 HTML 的基础排版样式（不依赖任何外部 CSS / 字体 / 网络资源）
# 与主应用「纸墨」皮肤同源：暖纸底、衬线标题、单一强调色、克制圆角。
_BASE_CSS = """
:root{
  --page:#fffdf8;
  --ink:#221e18;
  --ink-2:#5d5549;
  --ink-3:#867d6e;
  --line:#e7dfd1;
  --line-2:#d8cebc;
  --code-bg:#f6f2e9;
  --accent:#b5452c;
  --accent-soft:rgba(181,69,44,.09);
  --mark:#f3e6c8;
  --font-body:"PingFang SC","HarmonyOS Sans SC","Source Han Sans SC","Noto Sans SC","Microsoft YaHei","Segoe UI",system-ui,sans-serif;
  --font-display:"Source Han Serif SC","Noto Serif SC","Songti SC","STSong",SimSun,Georgia,serif;
  --font-mono:"Cascadia Code","JetBrains Mono",Consolas,"Courier New",monospace;
}
*{box-sizing:border-box;}
html{-webkit-text-size-adjust:100%;}
body{
  max-width:760px;margin:0 auto;padding:56px 28px 72px;
  background:var(--page);color:var(--ink);
  font-family:var(--font-body);font-size:16px;line-height:1.78;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
}
::selection{background:var(--accent-soft);}
body>h1{
  margin:0 0 1.4em;padding-bottom:.42em;
  font-family:var(--font-display);font-size:2rem;font-weight:600;
  line-height:1.28;letter-spacing:.01em;
  border-bottom:1px solid var(--line-2);
}
h2,h3,h4,h5,h6{line-height:1.35;letter-spacing:.005em;}
h2{font-family:var(--font-display);font-size:1.5rem;font-weight:600;margin:1.9em 0 .65em;}
h3{font-family:var(--font-display);font-size:1.2rem;font-weight:600;margin:1.6em 0 .55em;}
h4{font-size:1.02rem;font-weight:600;margin:1.5em 0 .5em;}
h5,h6{font-size:.94rem;font-weight:600;margin:1.3em 0 .4em;}
p{margin:0 0 1.05em;}
small{color:var(--ink-3);}
a{color:var(--accent);text-decoration:underline;text-underline-offset:3px;text-decoration-thickness:1px;}
a:hover{text-decoration-thickness:2px;}
ul,ol{margin:0 0 1.05em;padding-left:1.5em;}
li{margin:.28em 0;}
li>ul,li>ol{margin:.28em 0 .4em;}
hr{border:0;border-top:1px solid var(--line-2);margin:2.2em 0;}
mark{background:var(--mark);color:inherit;padding:0 .12em;border-radius:2px;}
kbd{
  font-family:var(--font-mono);font-size:.78em;padding:.1em .4em;
  border:1px solid var(--line-2);border-bottom-width:2px;border-radius:4px;
  background:var(--code-bg);color:var(--ink-2);
}
/* ---- 代码 ---- */
code,kbd,pre,samp{font-family:var(--font-mono);}
code{
  font-size:.88em;padding:.12em .36em;border-radius:4px;
  background:var(--code-bg);border:1px solid var(--line);color:var(--ink);
}
pre{
  margin:0 0 1.2em;padding:14px 16px;overflow:auto;
  background:var(--code-bg);border:1px solid var(--line);border-radius:8px;
  font-size:.84em;line-height:1.7;tab-size:2;
}
pre code{background:none;border:0;padding:0;font-size:1em;color:inherit;}
/* ---- 引用 ---- */
blockquote{
  margin:1.4em 0;padding:.15em 1.15em;
  border-left:3px solid var(--accent);background:var(--accent-soft);
  color:var(--ink-2);border-radius:0 6px 6px 0;
}
blockquote>:last-child{margin-bottom:0;}
/* ---- 表格 ---- */
table{
  width:100%;margin:1.4em 0;border-collapse:collapse;
  font-size:.92em;line-height:1.6;
}
th,td{
  border:1px solid var(--line-2);padding:8px 12px;
  text-align:left;vertical-align:top;
}
th{background:var(--code-bg);font-weight:600;color:var(--ink);}
tbody tr:nth-child(even){background:#fbf8f1;}
/* ---- 图片 ---- */
img{display:block;max-width:100%;height:auto;margin:1.4em auto;border-radius:6px;}
figure{margin:1.4em 0;}
figure>img{margin:0 auto;}
figcaption{margin-top:.5em;text-align:center;font-size:.82em;color:var(--ink-3);}
/* ---- 双链 / 标签（与预览渲染产物同名类） ---- */
.kwey-wikilink{
  color:var(--accent);text-decoration:none;
  border-bottom:1px solid var(--line-2);
  padding-bottom:1px;cursor:pointer;
}
.kwey-wikilink:hover{border-bottom-color:var(--accent);}
.kwey-wikilink--broken{
  color:var(--ink-3);border-bottom:1px dashed var(--line-2);
  cursor:not-allowed;
}
.kwey-wikilink--broken:hover{border-bottom-color:var(--ink-3);}
.kwey-embed{
  display:inline-block;padding:.1em .55em;border-radius:4px;
  background:var(--code-bg);border:1px dashed var(--line-2);
  color:var(--ink-3);font-size:.85em;
}
.kwey-tag,.kwey-tag[data-tag]{
  display:inline-block;padding:.06em .5em;border-radius:999px;
  background:var(--accent-soft);color:var(--accent);
  font-family:var(--font-mono);font-size:.78em;letter-spacing:.02em;
  white-space:nowrap;
}
/* ---- 小屏阅读 ---- */
@media (max-width:640px){
  body{padding:34px 18px 52px;font-size:15.5px;}
  body>h1{font-size:1.6rem;}
  h2{font-size:1.3rem;}
  h3{font-size:1.1rem;}
  pre{padding:12px;font-size:.8em;}
  th,td{padding:6px 9px;}
}
/* ---- 屏幕端深色（打印始终走浅色） ---- */
@media screen and (prefers-color-scheme:dark){
  :root{
    --page:#14161a;--ink:#ece7dc;--ink-2:#a9a396;--ink-3:#8a8377;
    --line:#2b2f36;--line-2:#3b414b;--code-bg:#1c1f24;
    --accent:#e2b15f;--accent-soft:rgba(226,177,95,.12);--mark:#4a3d22;
  }
  tbody tr:nth-child(even){background:#191c21;}
}
"""

_IMG_SRC_RE = re.compile(r'<img\s+([^>]*?)src="([^"]+)"', re.IGNORECASE)

# 打印/PDF 追加样式：A4 分页 + 页边距/页码 + 避免标题/代码/图片/表格被跨页截断
# 打印时强制浅色，保证黑白打印机也有足够对比、不出现大面积深色底。
_PRINT_CSS = """
@page{
  size:A4;
  margin:18mm 16mm 20mm;
  @bottom-center{
    content:counter(page) " / " counter(pages);
    font-size:9pt;
    color:#666;
  }
}
@media print{
  :root{
    --page:#fff;--ink:#111;--ink-2:#333;--ink-3:#555;
    --line:#e0e0e0;--line-2:#bbb;--code-bg:#f4f4f4;
    --accent:#000;--accent-soft:#f2f2f2;--mark:#eee;
  }
  html,body{background:#fff !important;color:#111 !important;}
  body{max-width:none;margin:0;padding:0;font-size:11pt;line-height:1.65;}
  body>h1{font-size:20pt;border-bottom:1px solid #bbb;}
  h1,h2,h3,h4,h5,h6{page-break-after:avoid;break-after:avoid;color:#000;}
  h2{font-size:15pt;}
  h3{font-size:13pt;}
  pre,blockquote,table,img,figure{page-break-inside:avoid;break-inside:avoid;}
  pre{
    white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;
    background:#f4f4f4 !important;border-color:#ddd;font-size:9pt;line-height:1.5;
  }
  code{background:#f4f4f4 !important;border-color:#ddd;color:#111;}
  pre code{background:none !important;border:0;}
  a{color:#111;text-decoration:none;}
  .kwey-wikilink{color:#111;border-bottom:1px dotted #999;text-decoration:none;}
  .kwey-wikilink--broken{
    color:#666;text-decoration:line-through;text-decoration-thickness:1px;
  }
  .kwey-tag,.kwey-tag[data-tag]{
    background:none !important;border:1px solid #bbb;color:#333;
  }
  blockquote{background:none !important;border-left:2px solid #999;color:#333;}
  table{font-size:9.5pt;}
  thead{display:table-header-group;}
  tr{page-break-inside:avoid;break-inside:avoid;}
  th,td{border-color:#bbb;padding:5px 8px;}
  tbody tr:nth-child(even){background:#fafafa !important;}
  img{max-width:100% !important;height:auto;border-radius:0;}
  p,li{orphans:3;widows:3;}
}
"""

_FORMATS = ("md", "html", "print", "pdf")

_PDF_HINT = "请改用 format=print 在浏览器中打印/另存为 PDF"


def _inline_images(html: str, root) -> str:
    """把 render_markdown 产出的 /file/<rel> 图片内联为 base64 data URI。

    设计取舍：导出的是「完整独立 HTML 文档」，若保留 /file/ 相对路由，脱离 Kwey
    服务后图片便无法解析；改为 base64 内联后离线可解析、零外部依赖，最可靠。
    re.sub 仅替换匹配到的 <img ...src="..."> 前缀，标签尾部属性（alt 等）原样保留。
    已知限制：wikilink 嵌入 ![[图]] 按既有 renderer 渲染为占位 <span>，不在内联范围。
    """

    def _sub(m: re.Match) -> str:
        attrs, src = m.group(1), m.group(2)
        if not src.startswith("/file/"):
            return m.group(0)
        rel = unquote(unescape(src[len("/file/"):]))
        try:
            abs_path = (root / rel).resolve()
            abs_path.relative_to(root.resolve())
        except (ValueError, OSError):
            return m.group(0)
        if not abs_path.is_file():
            return m.group(0)
        mime = mimetypes.guess_type(abs_path.name)[0] or "application/octet-stream"
        try:
            data = base64.b64encode(abs_path.read_bytes()).decode("ascii")
        except OSError:
            return m.group(0)
        return f'<img {attrs}src="data:{mime};base64,{data}"'

    return _IMG_SRC_RE.sub(_sub, html)


def _document(title: str, body_html: str, extra_css: str = "") -> str:
    """完整独立 HTML 文档（html/print/pdf 共用同一渲染产物，保证与预览一致）。"""
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<meta name=\"color-scheme\" content=\"light dark\">\n"
        f"<title>{escape(title)}</title>\n"
        f"<style>{_BASE_CSS}{extra_css}</style>\n</head>\n<body>\n"
        f"<h1>{escape(title)}</h1>\n"
        f"{body_html}\n</body>\n</html>\n"
    )


def _payload(filename: str, content: str, mime: str, encoding: str | None = None) -> dict:
    data = {"filename": filename, "content": content, "mime": mime}
    if encoding:
        data["encoding"] = encoding
    return {"code": 0, "data": data, "message": "ok"}


def _pdf_engine() -> str | None:
    """可用 PDF 引擎：weasyprint 优先（HTML 保真），reportlab 降级；都无则 None。"""
    if importlib.util.find_spec("weasyprint") is not None:
        return "weasyprint"
    if importlib.util.find_spec("reportlab") is not None:
        return "reportlab"
    return None


class _BlockCollector(HTMLParser):
    """把渲染 HTML 拆为 (kind, text) 块序列，供 reportlab 降级引擎排版。

    仅保留块级结构（标题/段落/代码/列表/引用/图片/分隔线），行内标签剥掉取文本；
    表格按行压平为段落。保真度低于 weasyprint，故仅作无 weasyprint 时的兜底。
    """

    _TEXT_BLOCKS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "pre", "li", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._kind: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._TEXT_BLOCKS:
            self._flush()
            self._kind = tag
        elif tag == "img":
            src = dict(attrs).get("src", "")
            if src.startswith("data:"):
                self.blocks.append(("img", src))
        elif tag == "hr":
            self.blocks.append(("hr", ""))
        elif tag == "br":
            self._buf.append("\n")
        elif tag == "tr":
            self._flush()
            self._kind = "p"
        elif tag in ("td", "th") and self._buf:
            self._buf.append(" | ")

    def handle_endtag(self, tag):
        if tag == self._kind or (tag == "tr" and self._kind == "p"):
            self._flush()

    def handle_data(self, data):
        if self._kind is not None:
            self._buf.append(data)

    def _flush(self):
        if self._kind is not None:
            text = "".join(self._buf).strip()
            if text:
                self.blocks.append((self._kind, text))
        self._kind = None
        self._buf = []

    def close(self):
        super().close()
        self._flush()


def _collect_blocks(html: str) -> list[tuple[str, str]]:
    collector = _BlockCollector()
    collector.feed(html)
    collector.close()
    return collector.blocks


# 中文 TTF 候选：嵌入后 PDF 自包含、任意查看器可渲染；都无则退回内置 CID 字体
_CJK_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def _register_cjk_font() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for path in _CJK_FONT_CANDIDATES:
        if not Path(path).is_file():
            continue
        try:
            pdfmetrics.registerFont(TTFont("KweyCJK", path, subfontIndex=0))
            return "KweyCJK"
        except Exception:  # noqa: BLE001 —— 字体损坏/格式不支持时尝试下一个
            continue
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def _pdf_via_reportlab(html: str) -> bytes:
    """reportlab 兜底：块式排版，中文优先嵌入系统 TTF（无则内置 STSong CID）。"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        HRFlowable, Image, Paragraph, Preformatted, SimpleDocTemplate, Spacer,
    )

    font = _register_cjk_font()
    base = dict(fontName=font)
    styles = {
        "h1": ParagraphStyle("h1", **base, fontSize=18, leading=24, spaceAfter=10),
        "h2": ParagraphStyle("h2", **base, fontSize=15, leading=20, spaceBefore=8, spaceAfter=6),
        "h3": ParagraphStyle("h3", **base, fontSize=13, leading=18, spaceBefore=6, spaceAfter=4),
        "p": ParagraphStyle("p", **base, fontSize=10.5, leading=16, spaceAfter=6),
        "li": ParagraphStyle("li", **base, fontSize=10.5, leading=16, leftIndent=12, spaceAfter=3),
        "blockquote": ParagraphStyle("q", **base, fontSize=10.5, leading=16, leftIndent=12,
                                     textColor=colors.grey, spaceAfter=6),
    }
    pre_style = ParagraphStyle("pre", fontName=font, fontSize=9, leading=13,
                               backColor=colors.whitesmoke, borderPadding=4, spaceAfter=6)

    body = html.split("<body>", 1)[-1].rsplit("</body>", 1)[0]
    story = []
    max_w = A4[0] - 32 * mm
    for kind, text in _collect_blocks(body):
        if kind == "img":
            m = re.match(r"data:[^;]+;base64,(.+)", text, re.DOTALL)
            if not m:
                continue
            try:
                img = Image(io.BytesIO(base64.b64decode(m.group(1))))
                if img.drawWidth > max_w:
                    scale = max_w / img.drawWidth
                    img.drawWidth *= scale
                    img.drawHeight *= scale
                story.append(img)
                story.append(Spacer(1, 6))
            except Exception:  # noqa: BLE001 —— 兜底引擎：图片失败不阻断文本导出
                continue
        elif kind == "hr":
            story.append(HRFlowable(width="100%", thickness=0.5, color=colors.grey))
        elif kind == "pre":
            story.append(Preformatted(escape(text), pre_style))
        else:
            style = styles.get(kind, styles["p"])
            if kind in ("h4", "h5", "h6"):
                style = styles["h3"]
            story.append(Paragraph(escape(text).replace("\n", "<br/>"), style))

    buf = io.BytesIO()
    SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
    ).build(story)
    return buf.getvalue()


def _render_pdf(html: str) -> bytes:
    """服务端 HTML→PDF。weasyprint 走打印 CSS 保真分页；reportlab 块式兜底。"""
    if _pdf_engine() == "weasyprint":
        from weasyprint import HTML

        return HTML(string=html).write_pdf()
    return _pdf_via_reportlab(html)


@router.get("/export")
async def export_note(path: str, format: str = "md"):
    """导出笔记。md=原始全文（含 frontmatter）；html=完整独立 HTML 文档；
    print=带分页 CSS 的打印 HTML；pdf=服务端直出（需 weasyprint/reportlab）。"""
    if format not in _FORMATS:
        raise HTTPException(status_code=400, detail="format 仅支持 md/html/print/pdf")
    vault = deps.require_vault()
    linkgraph = deps.require_linkgraph()
    doc = vault.read_note(path)  # 路径校验 + 404 + 取 title/body
    rel = normalize_rel(doc["path"])
    abs_path = vault.paths.root / rel
    basename = rel.rsplit("/", 1)[-1]
    stem = basename.rsplit(".", 1)[0]

    if format == "md":
        content = abs_path.read_text(encoding="utf-8-sig")
        return _payload(basename, content, "text/markdown; charset=utf-8")

    resolver = lambda target, source=None: linkgraph.resolve(target)  # noqa: E731
    body_html = render_markdown(doc["content"], resolve=resolver)
    body_html = _inline_images(body_html, vault.paths.root)

    if format == "html":
        return _payload(f"{stem}.html", _document(doc["title"], body_html), "text/html; charset=utf-8")

    print_html = _document(doc["title"], body_html, _PRINT_CSS)
    if format == "print":
        return _payload(f"{stem}.html", print_html, "text/html; charset=utf-8")

    if _pdf_engine() is None:
        raise HTTPException(
            status_code=400,
            detail=f"当前环境未安装 weasyprint/reportlab，无法服务端生成 PDF；{_PDF_HINT}",
        )
    try:
        pdf_bytes = _render_pdf(print_html)
    except (ImportError, OSError) as exc:
        # weasyprint 在 Windows 缺 GTK 依赖时导入即失败，同样引导改用 print
        raise HTTPException(status_code=400, detail=f"PDF 引擎不可用（{exc}）；{_PDF_HINT}") from exc
    return _payload(
        f"{stem}.pdf",
        base64.b64encode(pdf_bytes).decode("ascii"),
        "application/pdf",
        encoding="base64",
    )
