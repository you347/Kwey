"""可编辑 docx 写回：消毒后的 HTML 片段 → docx（python-docx）。

以原文件为模板打开（保留样式表/字体/页面设置），清空正文后按 HTML 重建。
支持标题、段落、加粗/斜体/下划线/删除线/上下标、行内代码、超链接、
有序/无序列表（含嵌套）、表格、引用、代码块、图片（data URI）与分隔线。

复杂排版（分栏、文本框、浮动图片、页眉页脚正文等）不在应用内编辑能力内；
调用方必须在写回前备份原文件（VaultService 已保证）。
"""

from __future__ import annotations

import base64
import io
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("kwey.docx")

# 单张内嵌图片上限（base64 解码后）；超过则跳过该图片，防止巨型文档撑爆内存
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# 图片默认版心宽度上限：约 6 英寸（EMU）
MAX_PICTURE_WIDTH_EMU = 5_486_400
# 编辑内容上限：与文档预览同源，防止异常请求体拖垮转换
MAX_HTML_CHARS = 4_000_000

_HEADING_STYLES = {f"h{i}": f"Heading {i}" for i in range(1, 7)}
_FORMAT_TAGS = {
    "b": "bold",
    "strong": "bold",
    "i": "italic",
    "em": "italic",
    "u": "underline",
    "s": "strike",
    "strike": "strike",
    "del": "strike",
    "code": "code",
    "sub": "subscript",
    "sup": "superscript",
}
_CONTAINER_TAGS = {"article", "div", "section", "figure", "figcaption", "body", "main"}


class DocxBuildError(RuntimeError):
    """HTML → docx 转换失败（路由层转 400）。"""


def _add_hyperlink(paragraph, url: str, text: str) -> None:
    """python-docx 无官方超链接 API，按 OOXML 关系手工挂载。"""
    from docx.oxml.shared import OxmlElement, qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.shared import RGBColor

    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    run = paragraph.add_run(text)
    run.font.color.rgb = RGBColor(0x05, 0x63, 0xC1)
    run.underline = True
    paragraph._p.remove(run._r)
    hyperlink.append(run._r)
    paragraph._p.append(hyperlink)


class _HTMLToDocx(HTMLParser):
    """流式解析消毒后的 HTML，顺序写入 docx 正文。"""

    def __init__(self, doc) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = doc
        self.paragraph = None
        self.formats: List[str] = []
        self.hrefs: List[Optional[str]] = []
        self.list_stack: List[str] = []
        self.pre = False
        self.pre_parts: List[str] = []
        self.in_table = False
        self.rows: List[List[Tuple[str, bool]]] = []
        self.current_row: Optional[List[Tuple[str, bool]]] = None
        self.cell_parts: Optional[List[str]] = None
        self.cell_header = False
        self._cell_had_content = False

    # ---------------------------------------------------------------- paragraph
    def _open_paragraph(self, style: Optional[str] = None):
        if self.paragraph is not None:
            return self.paragraph
        try:
            self.paragraph = self.doc.add_paragraph(style=style) if style else self.doc.add_paragraph()
        except KeyError:
            # 模板缺少该样式（如 Intense Quote / List Number 2）时退回普通段落
            self.paragraph = self.doc.add_paragraph()
        return self.paragraph

    def _close_paragraph(self) -> None:
        self.paragraph = None

    def _list_style(self) -> str:
        kind = self.list_stack[-1] if self.list_stack else "ul"
        depth = min(len(self.list_stack), 3)
        base = "List Number" if kind == "ol" else "List Bullet"
        return base if depth <= 1 else f"{base} {depth}"

    # ---------------------------------------------------------------- inline
    def _apply_formats(self, run) -> None:
        for fmt in self.formats:
            if fmt == "bold":
                run.bold = True
            elif fmt == "italic":
                run.italic = True
            elif fmt == "underline":
                run.underline = True
            elif fmt == "strike":
                run.font.strike = True
            elif fmt == "code":
                run.font.name = "Consolas"
            elif fmt == "subscript":
                run.font.subscript = True
            elif fmt == "superscript":
                run.font.superscript = True

    def _write_text(self, data: str) -> None:
        if not data:
            return
        if self.paragraph is None:
            if not data.strip():
                return  # 块间空白忽略
            self._open_paragraph()
        href = self.hrefs[-1] if self.hrefs else None
        if href:
            _add_hyperlink(self.paragraph, href, data)
            return
        run = self.paragraph.add_run(data)
        self._apply_formats(run)

    # ---------------------------------------------------------------- table
    def _flush_table(self) -> None:
        rows = [row for row in self.rows if row]
        self.rows = []
        self.in_table = False
        if not rows:
            return
        cols = max(len(row) for row in rows)
        table = self.doc.add_table(rows=len(rows), cols=cols)
        try:
            table.style = "Table Grid"
        except KeyError:
            pass
        for r, row in enumerate(rows):
            for c, (text, bold) in enumerate(row):
                cell = table.cell(r, c)
                cell.text = text
                if bold:
                    for para in cell.paragraphs:
                        for run in para.runs:
                            run.bold = True

    # ---------------------------------------------------------------- image
    def _add_image(self, attrs: Dict[str, str]) -> None:
        src = attrs.get("src", "")
        match = re.match(r"^data:image/[\w.+-]+;base64,(.+)$", src, re.DOTALL)
        if not match:
            return  # 仅内嵌 data URI；外部链接图片不写入
        try:
            data = base64.b64decode(match.group(1))
        except (ValueError, TypeError):
            return
        if not data or len(data) > MAX_IMAGE_BYTES:
            return
        stream = io.BytesIO(data)
        width_emu = MAX_PICTURE_WIDTH_EMU
        try:
            from PIL import Image

            with Image.open(stream) as im:
                width_emu = min(int(im.width) * 9525, MAX_PICTURE_WIDTH_EMU)  # px → EMU
            stream.seek(0)
        except Exception:  # noqa: BLE001 —— 尺寸探测失败按版心宽度插入
            stream.seek(0)
        try:
            from docx.shared import Emu

            paragraph = self._open_paragraph()
            paragraph.add_run().add_picture(stream, width=Emu(width_emu))
        except Exception:  # noqa: BLE001 —— 单张坏图不拖垮整篇保存
            logger.warning("docx 内嵌图片写入失败，已跳过", exc_info=True)

    # ---------------------------------------------------------------- handlers
    def handle_starttag(self, tag: str, attrs_list: List[Tuple[str, Optional[str]]]) -> None:
        attrs = {k: (v or "") for k, v in attrs_list}
        if self.in_table and tag not in {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup", "col"}:
            # 单元格内只保留纯文本，忽略内联标签（br 转为空格）
            if tag == "br" and self.cell_parts is not None:
                self.cell_parts.append(" ")
            return
        if tag in _FORMAT_TAGS:
            self.formats.append(_FORMAT_TAGS[tag])
            return
        if tag == "a":
            self.hrefs.append(attrs.get("href") or None)
            return
        if tag == "br":
            self._open_paragraph()
            self.paragraph.add_run().add_break()
            return
        if tag == "img":
            self._add_image(attrs)
            return
        if tag == "hr":
            self._close_paragraph()
            self._open_paragraph()
            self.paragraph.add_run("─" * 30)
            self._close_paragraph()
            return
        if tag in ("ul", "ol"):
            self._close_paragraph()
            self.list_stack.append(tag)
            return
        if tag == "li":
            self._close_paragraph()
            self._open_paragraph(self._list_style())
            return
        if tag == "table":
            self._close_paragraph()
            self.in_table = True
            self.rows = []
            return
        if tag == "tr":
            self.current_row = []
            return
        if tag in ("td", "th"):
            self.cell_parts = []
            self.cell_header = tag == "th"
            return
        if tag == "pre":
            self._close_paragraph()
            self.pre = True
            self.pre_parts = []
            return
        if tag in _HEADING_STYLES or tag in ("p", "blockquote"):
            self._close_paragraph()
            style = _HEADING_STYLES.get(tag) or ("Intense Quote" if tag == "blockquote" else None)
            self._open_paragraph(style)
            return
        if tag in _CONTAINER_TAGS:
            self._close_paragraph()

    def handle_endtag(self, tag: str) -> None:
        if self.in_table and tag not in {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup", "col"}:
            return
        if tag in _FORMAT_TAGS:
            fmt = _FORMAT_TAGS[tag]
            if fmt in self.formats:
                # 从栈顶向下找最近一次同名格式，容忍不严格嵌套
                for i in range(len(self.formats) - 1, -1, -1):
                    if self.formats[i] == fmt:
                        self.formats.pop(i)
                        break
            return
        if tag == "a":
            if self.hrefs:
                self.hrefs.pop()
            return
        if tag in ("ul", "ol"):
            self._close_paragraph()
            if self.list_stack:
                self.list_stack.pop()
            return
        if tag in ("td", "th"):
            if self.current_row is not None and self.cell_parts is not None:
                text = "".join(self.cell_parts).strip()
                self.current_row.append((text, self.cell_header))
            self.cell_parts = None
            self.cell_header = False
            return
        if tag == "tr":
            if self.current_row is not None:
                self.rows.append(self.current_row)
            self.current_row = None
            return
        if tag == "table":
            self._flush_table()
            return
        if tag == "pre":
            self.pre = False
            text = "".join(self.pre_parts)
            for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
                paragraph = self._open_paragraph()
                run = paragraph.add_run(line)
                run.font.name = "Consolas"
                self._close_paragraph()
            self.pre_parts = []
            return
        if tag in _HEADING_STYLES or tag in ("p", "blockquote", "li") or tag in _CONTAINER_TAGS:
            self._close_paragraph()

    def handle_data(self, data: str) -> None:
        if self.in_table:
            if self.cell_parts is not None:
                self.cell_parts.append(data)
            return
        if self.pre:
            self.pre_parts.append(data)
            return
        self._write_text(data)


def html_to_docx_bytes(fragment: str, template: Optional[Path] = None) -> bytes:
    """消毒后的 HTML → docx 字节流；template 为原文件路径时保留其样式与页面设置。"""
    if len(fragment) > MAX_HTML_CHARS:
        raise DocxBuildError("编辑内容过大，请拆分文档或改用外部应用编辑")
    import docx

    try:
        # 用内存字节流作为模板：python-docx 1.2 会持有传入路径的文件句柄，
        # 在 Windows 上导致随后的 os.replace 覆盖原文件时报 WinError 5。
        doc = docx.Document(io.BytesIO(template.read_bytes())) if template else docx.Document()
        body = doc.element.body
        for child in list(body):
            # 保留 sectPr（页面尺寸/页边距），其余正文全部重建
            if child.tag.endswith("}sectPr"):
                continue
            body.remove(child)
        parser = _HTMLToDocx(doc)
        parser.feed(fragment)
        parser.close()
        if not doc.paragraphs and not doc.tables:
            doc.add_paragraph("")
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    except DocxBuildError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 统一转成带 HTTP 语义的构建错误
        raise DocxBuildError(f"docx 生成失败: {exc}") from exc