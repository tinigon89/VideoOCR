"""Dựng file .docx từ văn bản đã biên tập, trình bày theo lối bài tạp chí.

Trang mở đầu có dòng chuyên mục, tít lớn chữ không chân hẹp ngang, dòng
nguồn nhỏ. Phần thân chia hai cột căn đều - cột hẹp chừng 45-50 chữ cái một
dòng là độ dài mắt đọc nhanh nhất, và tiếng Việt toàn tiếng ngắn nên căn đều
trong cột hẹp không bị hở lỗ. Đoạn đầu có chữ hoa thả (drop cap), giữa bài có
câu trích in to. Câu trích là **nguyên văn** trong bài, đã kiểm bằng máy ở
``editor.verbatim_quotes`` - nó chỉ nhắc lại, không thêm lời.

Lề trái phải bằng nhau. Word không gạch chân xanh đỏ: tài liệu đánh dấu tiếng
Việt và tắt hiển thị lỗi chính tả, ngữ pháp - bộ kiểm của Word hay bắt nhầm
tên riêng và chữ nước ngoài trong lời nói.

Trang cuối là phần tóm tắt, một cột, có ghi chú rõ là do AI viết - để người
đọc không lẫn nó với lời người nói.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .editor import DocLayout, DocSummary

BODY_FONT = "Cambria"
DISPLAY_FONT = "Bahnschrift SemiBold"            # đề mục, chuyên mục, số trang
TITLE_FONT = "Bahnschrift SemiBold Condensed"    # tít lớn trang đầu
BODY_SIZE = 11
BODY_LINE = 15.5                                 # pt, cố định để chữ hoa thả khớp dòng

INK = RGBColor(0x1C, 0x24, 0x23)
ACCENT = RGBColor(0x0E, 0x6A, 0x5F)     # xanh mực, cùng sắc với nút chính của app
MUTED = RGBColor(0x5F, 0x6D, 0x6A)
ACCENT_HEX = "0E6A5F"
TINT = "EDF4F2"                          # nền ô tổng quan
RULE_HEX = "C5D1CE"

PAGE_W, PAGE_H = 21.0, 29.7
MARGIN_X = 2.0                           # lề trái = lề phải
COLUMN_GAP = 0.85
DROP_LINES = 3
DROP_MIN_CHARS = 90                      # đoạn chưa tới 3 dòng thì thả chữ trông như lỗi
QUOTE_MIN_PARAGRAPHS = 4

KICKER = "Chép lời video"
AI_NOTE = ("Trang này do AI tóm tắt từ chính nội dung phía trên. Phần thân tài liệu "
           "giữ nguyên lời người nói, chỉ sửa chính tả, dấu câu và chia đoạn.")
LAYOUT_NOTE = ("Tiêu đề các mục do AI đặt để dễ theo dõi; câu trích in to là nguyên văn "
               "trong bài.")
POINT_STYLE = "Key Point"


@dataclass
class DocInfo:
    title: str
    source: str                 # tên file video
    duration: str = ""          # "6 phút 45 giây"
    model: str = ""             # model AI đã dùng để biên tập
    created: datetime | None = None


# ----- tiện ích XML -------------------------------------------------------

def _el(tag: str, **attrs) -> OxmlElement:
    element = OxmlElement(tag)
    for name, value in attrs.items():
        element.set(qn(f"w:{name}"), str(value))
    return element


def _fonts(rpr_owner, name: str) -> None:
    """Đặt font cho mọi bảng chữ, và gỡ font theo theme.

    Kiểu có sẵn trỏ font về theme (asciiTheme...), mà thuộc tính theme thắng
    thuộc tính tên font - không gỡ đi thì đặt tên font cũng như không.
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


def _set_lang(rpr, code: str) -> None:
    lang = rpr.find(qn("w:lang"))
    if lang is None:
        lang = OxmlElement("w:lang")
        rpr.append(lang)
    for attr in ("val", "eastAsia"):
        lang.set(qn(f"w:{attr}"), code)


def _language(document, code: str = "vi-VN") -> None:
    """Tiếng Việt ở cả mặc định của tài liệu lẫn kiểu Normal.

    Mặc định của mẫu python-docx là en-US; chỗ nào không theo Normal (đầu
    trang, chân trang) sẽ bị Word coi là tiếng Anh và gạch đỏ cả dòng.
    """
    defaults = document.styles.element.find(qn("w:docDefaults"))
    rpr = defaults.find(qn("w:rPrDefault")).find(qn("w:rPr"))
    _set_lang(rpr, code)
    _set_lang(document.styles["Normal"].element.get_or_add_rPr(), code)


def _quiet_proofing(document) -> None:
    """Tắt gạch chân lỗi chính tả, ngữ pháp khi mở trong Word.

    Thứ tự phần tử trong settings.xml có quy định: hai cờ này đứng ngay
    trước ``proofState``.
    """
    settings = document.settings.element
    anchor = settings.find(qn("w:proofState"))
    for tag in ("w:hideSpellingErrors", "w:hideGrammaticalErrors"):
        if settings.find(qn(tag)) is not None:
            continue
        flag = OxmlElement(tag)
        if anchor is not None:
            anchor.addprevious(flag)
        else:
            settings.insert(0, flag)


def _border(paragraph, side: str, colour: str, size: int, space: int = 4) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    borders.append(_el(f"w:{side}", val="single", sz=size, space=space, color=colour))


def _shade(paragraph, fill: str) -> None:
    paragraph._p.get_or_add_pPr().append(_el("w:shd", val="clear", color="auto", fill=fill))


def _strip_borders(style) -> None:
    ppr = style.element.find(qn("w:pPr"))
    if ppr is not None:
        for borders in ppr.findall(qn("w:pBdr")):
            ppr.remove(borders)


def _run(paragraph, text: str, *, font: str | None = None, size: float | None = None,
         colour: RGBColor | None = None, bold: bool | None = None,
         italic: bool | None = None, tracking: float | None = None):
    run = paragraph.add_run(text)
    if font:
        _fonts(run._r, font)
    if size:
        run.font.size = Pt(size)
    if colour is not None:
        run.font.color.rgb = colour
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if tracking:
        run._r.get_or_add_rPr().append(_el("w:spacing", val=int(tracking * 20)))
    return run


def _field(paragraph, instruction: str, *, font: str, size: float, colour: RGBColor) -> None:
    """Chèn trường tự tính của Word, như số trang, cùng kiểu chữ với chữ quanh nó."""
    field = _el("w:fldSimple", instr=instruction)
    run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    rpr.append(_el("w:rFonts", ascii=font, hAnsi=font, eastAsia=font, cs=font))
    rpr.append(_el("w:color", val=str(colour)))
    rpr.append(_el("w:sz", val=int(size * 2)))
    run.append(rpr)
    text = OxmlElement("w:t")
    text.text = "1"
    run.append(text)
    field.append(run)
    paragraph._p.append(field)


def _section_after(document, paragraph, start):
    """Mở vùng mới ngay sau ``paragraph``.

    python-docx đặt dấu ngắt vùng vào một đoạn trống mới, thành ra hở một dòng
    giữa bài. Word thì gắn dấu ngắt vào đoạn cuối của vùng trước - làm y vậy.
    Riêng đoạn căn đều thì không: Word căn đều luôn dòng cuối của đoạn mang dấu
    ngắt vùng, chữ bị kéo giãn. Khi đó để dấu ngắt trong một đoạn riêng cao
    1 pt, gần như vô hình.
    """
    section = document.add_section(start)
    holder = document.paragraphs[-1]
    if paragraph is not None and paragraph.alignment != WD_ALIGN_PARAGRAPH.JUSTIFY:
        sect = holder._p.pPr.find(qn("w:sectPr"))
        paragraph._p.get_or_add_pPr().append(sect)
        holder._p.getparent().remove(holder._p)
    else:
        fmt = holder.paragraph_format
        fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        fmt.line_spacing = Pt(1)
        fmt.space_before = fmt.space_after = Pt(0)
    return section


def _columns(section, count: int) -> None:
    sect = section._sectPr
    cols = sect.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sect.append(cols)
    cols.set(qn("w:num"), str(count))
    cols.set(qn("w:space"), str(int(Cm(COLUMN_GAP).twips)))


# ----- kiểu chữ -----------------------------------------------------------

def _styles(document, magazine: bool) -> None:
    styles = document.styles

    normal = styles["Normal"]
    _fonts(normal.element, BODY_FONT)
    normal.font.color.rgb = INK
    fmt = normal.paragraph_format
    fmt.widow_control = True
    if magazine:
        normal.font.size = Pt(BODY_SIZE)
        fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        fmt.line_spacing = Pt(BODY_LINE)
        fmt.space_after = Pt(0)
    else:
        # Kiểu đơn giản: một cột rộng, chữ to hơn, cách đoạn rõ.
        normal.font.size = Pt(12)
        fmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        fmt.line_spacing = 1.4
        fmt.space_after = Pt(6)

    title = styles["Title"]
    _strip_borders(title)
    _fonts(title.element, TITLE_FONT)
    title.font.size = Pt(34 if magazine else 28)
    title.font.bold = False
    title.font.color.rgb = INK
    title.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    title.paragraph_format.line_spacing = Pt(38 if magazine else 32)
    title.paragraph_format.space_after = Pt(10)
    title.paragraph_format.keep_with_next = True

    # Heading 2: tiêu đề mục trong bài. Heading 3: đề mục nhỏ ở trang tóm tắt.
    for name, size, before, after in (("Heading 1", 24, 0, 14), ("Heading 2", 13, 14, 5),
                                      ("Heading 3", 11.5, 16, 6)):
        heading = styles[name]
        _fonts(heading.element, DISPLAY_FONT)
        heading.font.size = Pt(size)
        heading.font.bold = False
        heading.font.italic = False
        heading.font.color.rgb = ACCENT
        heading.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
        heading.paragraph_format.space_before = Pt(before)
        heading.paragraph_format.space_after = Pt(after)
        heading.paragraph_format.keep_with_next = True

    point = styles.add_style(POINT_STYLE, WD_STYLE_TYPE.PARAGRAPH)
    point.base_style = normal
    point.font.size = Pt(11.5)
    pfmt = point.paragraph_format
    pfmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pfmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pfmt.line_spacing = Pt(16.5)
    pfmt.left_indent = Cm(1.1)
    pfmt.first_line_indent = Cm(-1.1)
    pfmt.space_after = Pt(9)
    pfmt.tab_stops.add_tab_stop(Cm(1.1))


def _page(document, title: str) -> None:
    section = document.sections[0]
    section.page_width, section.page_height = Cm(PAGE_W), Cm(PAGE_H)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.2)
    section.left_margin = section.right_margin = Cm(MARGIN_X)
    section.footer_distance = Cm(1.0)
    _columns(section, 1)

    # Chân trang kiểu tạp chí: tên bài bên trái, số trang bên phải, gạch mảnh ở trên.
    # Kiểu Footer của mẫu có sẵn điểm dừng tab giữa trang (khổ Letter) - tên bài
    # dài quá giữa trang thì số trang bị kéo về đó, nên gỡ đi.
    footer_style = document.styles["Footer"]
    # Word tính lại trường số trang theo kiểu của đoạn, nên font đặt ở kiểu.
    _fonts(footer_style.element, DISPLAY_FONT)
    footer_style.font.size = Pt(8.5)
    footer_style.font.color.rgb = MUTED
    style_ppr = footer_style.element.find(qn("w:pPr"))
    if style_ppr is not None:
        for tabs in style_ppr.findall(qn("w:tabs")):
            style_ppr.remove(tabs)
    paragraph = section.footer.paragraphs[0]
    paragraph.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    paragraph.paragraph_format.tab_stops.add_tab_stop(
        Cm(PAGE_W - 2 * MARGIN_X), WD_TAB_ALIGNMENT.RIGHT)
    _border(paragraph, "top", RULE_HEX, 4, space=6)
    _run(paragraph, title, font=DISPLAY_FONT, size=8.5, colour=MUTED)
    _run(paragraph, "\t", size=8.5)
    _field(paragraph, "PAGE", font=DISPLAY_FONT, size=8.5, colour=ACCENT)


# ----- nội dung -----------------------------------------------------------

def _head(document, info: DocInfo, magazine: bool):
    if magazine:
        kicker = document.add_paragraph()
        kicker.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
        kicker.paragraph_format.space_after = Pt(8)
        kicker.paragraph_format.keep_with_next = True
        _border(kicker, "top", ACCENT_HEX, 36, space=10)     # vạch dày mở bài
        _run(kicker, KICKER, font=DISPLAY_FONT, size=10, colour=ACCENT, tracking=0.6)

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
    fmt = meta.paragraph_format
    fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    fmt.line_spacing = Pt(12.5)
    fmt.space_after = Pt(18)
    for index, row in enumerate(rows):
        run = _run(meta, row, font=DISPLAY_FONT, size=8.5, colour=MUTED)
        if index < len(rows) - 1:
            run.add_break()
    _border(meta, "bottom", RULE_HEX, 6, space=12)
    return meta


def _split_drop(text: str) -> tuple[str, str] | None:
    """Tách chữ thả: dấu mở đầu (nếu có) và chữ cái đầu tiên."""
    for index, char in enumerate(text):
        if char.isalnum():
            head, rest = text[: index + 1], text[index + 1:]
            return (head, rest) if rest.strip() else None
        if not (char.isspace() or char in "\"'“‘«(-–—"):
            return None
    return None


def _drop_cap(document, letter: str) -> None:
    """Đoạn chứa chữ hoa thả 3 dòng, đúng cách Word tự làm (framePr dropCap)."""
    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    ppr.append(_el("w:keepNext"))
    ppr.append(_el("w:framePr", dropCap="drop", lines=DROP_LINES, wrap="around",
                   vAnchor="text", hAnchor="text"))
    height = BODY_LINE * DROP_LINES
    ppr.append(_el("w:spacing", after=0, line=int(height * 20), lineRule="exact"))
    run = _run(paragraph, letter, font=DISPLAY_FONT, size=height * 1.22, colour=ACCENT)
    run._r.get_or_add_rPr().append(_el("w:position", val=-7))


def _pull_quote(document, quote: str) -> None:
    paragraph = document.add_paragraph()
    fmt = paragraph.paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
    fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    fmt.line_spacing = Pt(20)
    fmt.space_before = Pt(14)
    fmt.space_after = Pt(14)
    fmt.keep_together = True
    _border(paragraph, "top", ACCENT_HEX, 12, space=8)
    _border(paragraph, "bottom", ACCENT_HEX, 12, space=8)
    _run(paragraph, f"“{quote}”", size=14.5, colour=ACCENT, italic=True)


def _quote_slots(count: int, quotes: int, avoid=()) -> list[int]:
    """Sau đoạn nào thì đặt câu trích: chia đều bài, không sát đầu, không sát cuối,
    và không chen ngay trước tiêu đề mục."""
    if count < QUOTE_MIN_PARAGRAPHS or not quotes:
        return []
    slots = set()
    for k in range(quotes):
        slot = max(1, round(count * (k + 1) / (quotes + 1)))
        if slot in avoid:
            slot += 1
        if slot < count and slot not in avoid:
            slots.add(slot)
    return sorted(slots)


def _place_quotes(paragraphs: list[str], quotes: list[str], avoid=()) -> dict[int, str]:
    """Gán từng câu trích vào một chỗ, cách xa đoạn chứa nó.

    Câu trích đặt sát ngay đoạn gốc thì người đọc gặp cùng một câu hai lần liền,
    nên dời đi ít nhất hai đoạn. ``slot`` = đặt trước đoạn số ``slot``.
    """
    count = len(paragraphs)
    placed: dict[int, str] = {}
    for slot, quote in zip(_quote_slots(count, len(quotes), avoid), quotes):
        source = next((i for i, text in enumerate(paragraphs)
                       if quote in " ".join(text.split())), None)
        candidates = [slot] + [slot + d * sign for d in range(1, count) for sign in (1, -1)]
        for spot in candidates:
            if not 1 <= spot < count or spot in avoid or spot in placed:
                continue
            # Trước đoạn ``spot`` tức là ngay sau đoạn spot-1: tránh cả hai phía đoạn gốc.
            if source is not None and source - 1 <= spot <= source + 2:
                continue
            placed[spot] = quote
            break
    return placed


def _section_heading(document, title: str) -> None:
    heading = document.add_paragraph(title, style="Heading 2")
    heading.paragraph_format.keep_with_next = True


def _body(document, paragraphs: list[str], layout: DocLayout | None, magazine: bool):
    if not magazine:
        last = None
        for text in paragraphs:
            last = document.add_paragraph(text)
            last.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            last.paragraph_format.first_line_indent = Cm(0.8)
        return last

    layout = layout or DocLayout()
    headings = layout.headings
    slots = _place_quotes(paragraphs, layout.quotes, avoid=headings)
    indent_next = False
    last = None
    for index, text in enumerate(paragraphs):
        if index in headings:
            _section_heading(document, headings[index])
            indent_next = False
        drop = _split_drop(text) if index == 0 and len(text) >= DROP_MIN_CHARS else None
        if drop:
            _drop_cap(document, drop[0])
            text = drop[1]
        last = document.add_paragraph(text)
        fmt = last.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        # Lối sách báo: đoạn mở đầu, đoạn đầu mục và đoạn sau câu trích không thụt dòng.
        fmt.first_line_indent = Cm(0.5) if indent_next else None
        indent_next = True
        if index + 1 in slots:
            _pull_quote(document, slots[index + 1])
            indent_next = False
    if last is not None:
        _run(last, "  ■", size=8, colour=ACCENT)          # dấu hết bài
    return last


def _note(document, text: str, space_before: float = 16) -> None:
    note = document.add_paragraph()
    note.paragraph_format.space_before = Pt(space_before)
    note.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    note.paragraph_format.line_spacing = Pt(12)
    _border(note, "top", RULE_HEX, 4, space=8)
    _run(note, text, size=8.5, colour=MUTED, italic=True)


def _summary(document, summary: DocSummary, laid_out: bool) -> None:
    heading = document.add_paragraph("Tóm tắt ý chính", style="Heading 1")
    heading.paragraph_format.page_break_before = True
    _border(heading, "top", ACCENT_HEX, 36, space=12)

    if summary.overview:
        document.add_paragraph("Tổng quan", style="Heading 3")
        box = document.add_paragraph(summary.overview)
        fmt = box.paragraph_format
        fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        fmt.line_spacing = Pt(18)
        fmt.left_indent = Cm(0.4)
        fmt.right_indent = Cm(0.3)
        fmt.space_after = Pt(8)
        for run in box.runs:
            run.font.size = Pt(12.5)
        _shade(box, TINT)
        _border(box, "left", ACCENT_HEX, 24, space=10)
        _border(box, "top", TINT, 4, space=8)
        _border(box, "bottom", TINT, 4, space=8)

    if summary.points:
        document.add_paragraph("Các ý chính", style="Heading 3")
        for number, point in enumerate(summary.points, 1):
            item = document.add_paragraph(style=POINT_STYLE)
            _run(item, str(number), font=DISPLAY_FONT, size=14, colour=ACCENT)
            _run(item, "\t")
            item.add_run(point)

    _note(document, AI_NOTE + (" " + LAYOUT_NOTE if laid_out else ""))


def render_docx(info: DocInfo, paragraphs: list[str],
                summary: DocSummary | None = None,
                layout: DocLayout | None = None,
                magazine: bool = True) -> bytes:
    """Nội dung file .docx. Trả về bytes để bên gọi tự ghi cho an toàn.

    ``magazine``: dàn trang kiểu tạp chí (hai cột, chữ hoa thả, tiêu đề mục và câu
    trích theo ``layout`` do AI đề xuất). Tắt thì ra bản một cột đơn giản.
    """
    document = Document()
    _styles(document, magazine)
    _language(document)
    _quiet_proofing(document)
    _page(document, info.title)

    props = document.core_properties
    props.title = info.title
    props.author = "VideoOCR"
    props.subject = f"Chép lời từ {info.source}"
    props.language = "vi-VN"

    meta = _head(document, info, magazine)
    laid_out = magazine and layout is not None and bool(layout.headings or layout.quotes)

    if magazine:
        # Thân bài hai cột. Ngắt vùng "liền mạch" ở cả hai đầu để Word tự cân hai
        # cột ở trang cuối thay vì dồn hết sang cột trái.
        body = _section_after(document, meta, WD_SECTION.CONTINUOUS)
        _columns(body, 2)
        last = _body(document, paragraphs, layout, magazine)
        tail = _section_after(document, last, WD_SECTION.CONTINUOUS)
        _columns(tail, 1)
    else:
        _body(document, paragraphs, None, magazine)

    if summary is not None and (summary.overview or summary.points):
        _summary(document, summary, laid_out)
    elif laid_out and layout.headings:
        _note(document, LAYOUT_NOTE, space_before=10)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def title_from_filename(video: Path) -> str:
    """Tiêu đề dự phòng khi không có tóm tắt: tên file, bỏ gạch nối gạch dưới."""
    name = video.stem.replace("_", " ").replace("-", " ")
    return " ".join(name.split()) or video.name
