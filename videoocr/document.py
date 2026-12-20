"""Dựng file .docx từ văn bản đã biên tập.

Trình bày theo lối một bản thảo in được: khổ A4, chữ có chân cho phần thân vì
đọc đoạn dài đỡ mỏi mắt hơn, căn đều hai bên, thụt đầu dòng, giãn dòng rộng.
Tiêu đề và đề mục dùng kiểu Heading có sẵn của Word để khung Navigation và mục
lục tự động nhận ra. Ngôn ngữ đánh dấu là tiếng Việt để Word kiểm chính tả đúng.

Trang cuối là phần tóm tắt, tách riêng bằng ngắt trang, có ghi chú rõ là do AI
viết - để người đọc không lẫn nó với lời người nói.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .editor import DocSummary

BODY_FONT = "Cambria"
HEADING_FONT = "Cambria"
BODY_SIZE = 12

INK = RGBColor(0x1F, 0x2A, 0x28)
ACCENT = RGBColor(0x0F, 0x5F, 0x56)     # xanh mực, cùng sắc với nút chính của app
MUTED = RGBColor(0x5B, 0x6B, 0x68)
TINT = "EEF5F3"                          # nền ô tổng quan
ACCENT_HEX = "0F5F56"
RULE_HEX = "C9D4D1"

AI_NOTE = ("Trang này do AI tóm tắt từ chính nội dung phía trên. Phần thân tài liệu "
           "giữ nguyên lời người nói, chỉ sửa chính tả, dấu câu và chia đoạn.")


@dataclass
class DocInfo:
    title: str
    source: str                 # tên file video
    duration: str = ""          # "6 phút 45 giây"
    model: str = ""             # model AI đã dùng để biên tập
    created: datetime | None = None


# ----- tiện ích XML -------------------------------------------------------

def _fonts(rpr_owner, name: str) -> None:
    """Đặt font cho mọi bảng chữ, và gỡ font theo theme.

    Kiểu Heading có sẵn trỏ font về theme (asciiTheme...), mà thuộc tính theme
    thắng thuộc tính tên font - không gỡ đi thì đặt tên font cũng như không.
    """
    rpr = rpr_owner.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn(f"w:{attr}"), None)
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{attr}"), name)


def _language(style, code: str = "vi-VN") -> None:
    rpr = style.element.get_or_add_rPr()
    lang = rpr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        rpr.append(lang)
    lang.set(qn("w:val"), code)


def _border(paragraph, side: str, colour: str, size: int, space: int = 4) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    edge = OxmlElement(f"w:{side}")
    edge.set(qn("w:val"), "single")
    edge.set(qn("w:sz"), str(size))
    edge.set(qn("w:space"), str(space))
    edge.set(qn("w:color"), colour)
    borders.append(edge)


def _shade(paragraph, fill: str) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    ppr.append(shading)


def _strip_borders(style) -> None:
    ppr = style.element.find(qn("w:pPr"))
    if ppr is not None:
        for borders in ppr.findall(qn("w:pBdr")):
            ppr.remove(borders)


def _field(paragraph, instruction: str, placeholder: str = "1") -> None:
    """Chèn trường tự tính của Word, như số trang."""
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), instruction)
    run = OxmlElement("w:r")
    # Số trang phải cùng cỡ và màu với chữ "Trang" đứng trước nó.
    rpr = OxmlElement("w:rPr")
    colour = OxmlElement("w:color")
    colour.set(qn("w:val"), str(MUTED))
    size = OxmlElement("w:sz")
    size.set(qn("w:val"), "18")
    rpr.append(colour)
    rpr.append(size)
    run.append(rpr)
    text = OxmlElement("w:t")
    text.text = placeholder
    run.append(text)
    field.append(run)
    paragraph._p.append(field)


# ----- kiểu chữ -----------------------------------------------------------

def _styles(document) -> None:
    styles = document.styles

    normal = styles["Normal"]
    _fonts(normal.element, BODY_FONT)
    _language(normal)
    normal.font.size = Pt(BODY_SIZE)
    normal.font.color.rgb = INK
    fmt = normal.paragraph_format
    fmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    fmt.line_spacing = 1.4
    fmt.space_after = Pt(6)

    title = styles["Title"]
    _strip_borders(title)
    _fonts(title.element, HEADING_FONT)
    title.font.size = Pt(24)
    title.font.bold = True
    title.font.color.rgb = ACCENT
    title.paragraph_format.space_after = Pt(6)
    title.paragraph_format.line_spacing = 1.1

    for name, size, before, after in (("Heading 1", 18, 0, 14), ("Heading 2", 12.5, 14, 6)):
        heading = styles[name]
        _fonts(heading.element, HEADING_FONT)
        heading.font.size = Pt(size)
        heading.font.bold = True
        heading.font.italic = False
        heading.font.color.rgb = ACCENT
        heading.paragraph_format.space_before = Pt(before)
        heading.paragraph_format.space_after = Pt(after)
        heading.paragraph_format.keep_with_next = True

    bullet = styles["List Bullet"]
    _fonts(bullet.element, BODY_FONT)
    bullet.font.size = Pt(BODY_SIZE)
    bullet.paragraph_format.space_after = Pt(6)
    bullet.paragraph_format.line_spacing = 1.35


def _page(document, title: str) -> None:
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2.3)
    section.left_margin, section.right_margin = Cm(2.6), Cm(2.0)
    section.header_distance = section.footer_distance = Cm(1.2)
    # Trang đầu đã có tiêu đề to, không cần lặp lại ở đầu trang.
    section.different_first_page_header_footer = True

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = header.add_run(title)
    run.font.size = Pt(9)
    run.font.color.rgb = MUTED

    for footer in (section.footer, section.first_page_footer):
        paragraph = footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        label = paragraph.add_run("Trang ")
        label.font.size = Pt(9)
        label.font.color.rgb = MUTED
        _field(paragraph, "PAGE")
        slash = paragraph.add_run(" / ")
        slash.font.size = Pt(9)
        slash.font.color.rgb = MUTED
        _field(paragraph, "NUMPAGES")


# ----- nội dung -----------------------------------------------------------

def _head(document, info: DocInfo) -> None:
    document.add_paragraph(info.title, style="Title")

    created = info.created or datetime.now()
    rows = [f"Nguồn: {info.source}"]
    if info.duration:
        rows.append(f"Thời lượng: {info.duration}")
    edited = f"Chép lời và biên tập ngày {created:%d/%m/%Y}"
    if info.model:
        edited += f", AI biên tập: {info.model}"
    rows.append(edited)

    meta = document.add_paragraph()
    meta.paragraph_format.space_after = Pt(18)
    meta.paragraph_format.line_spacing = 1.25
    for index, row in enumerate(rows):
        run = meta.add_run(row)
        run.font.size = Pt(9.5)
        run.font.color.rgb = MUTED
        if index < len(rows) - 1:
            run.add_break()
    _border(meta, "bottom", RULE_HEX, 6, space=10)


def _body(document, paragraphs: list[str]) -> None:
    for text in paragraphs:
        paragraph = document.add_paragraph(text)
        fmt = paragraph.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        fmt.first_line_indent = Cm(0.8)
        fmt.widow_control = True


def _summary(document, summary: DocSummary) -> None:
    breaker = document.add_paragraph()
    breaker.add_run().add_break(WD_BREAK.PAGE)
    breaker.paragraph_format.space_after = Pt(0)

    document.add_paragraph("Tóm tắt ý chính", style="Heading 1")

    if summary.overview:
        document.add_paragraph("Tổng quan", style="Heading 2")
        box = document.add_paragraph(summary.overview)
        fmt = box.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        fmt.left_indent = Cm(0.35)
        fmt.right_indent = Cm(0.2)
        fmt.space_after = Pt(10)
        _shade(box, TINT)
        _border(box, "left", ACCENT_HEX, 18, space=8)

    if summary.points:
        document.add_paragraph("Các ý chính", style="Heading 2")
        for point in summary.points:
            item = document.add_paragraph(point, style="List Bullet")
            item.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    note = document.add_paragraph()
    note.paragraph_format.space_before = Pt(18)
    run = note.add_run(AI_NOTE)
    run.italic = True
    run.font.size = Pt(9)
    run.font.color.rgb = MUTED


def render_docx(info: DocInfo, paragraphs: list[str],
                summary: DocSummary | None = None) -> bytes:
    """Nội dung file .docx. Trả về bytes để bên gọi tự ghi cho an toàn."""
    document = Document()
    _styles(document)
    _page(document, info.title)

    props = document.core_properties
    props.title = info.title
    props.author = "VideoOCR"
    props.subject = f"Chép lời từ {info.source}"
    props.language = "vi-VN"

    _head(document, info)
    _body(document, paragraphs)
    if summary is not None and (summary.overview or summary.points):
        _summary(document, summary)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def title_from_filename(video: Path) -> str:
    """Tiêu đề dự phòng khi không có tóm tắt: tên file, bỏ gạch nối gạch dưới."""
    name = video.stem.replace("_", " ").replace("-", " ")
    return " ".join(name.split()) or video.name
