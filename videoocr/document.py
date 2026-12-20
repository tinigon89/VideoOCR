"""Dựng file .docx từ văn bản đã biên tập, trình bày theo lối bài tạp chí.

Trang mở đầu chỉ có tít lớn. Phần thân một cột căn đều, giữa bài có tiêu đề mục
và câu trích in to.

Phải đọc được cả trên điện thoại. Trình xem trên điện thoại (Xem nhanh của iPhone,
các app đọc sách) chỉ hiểu một phần định dạng Word, nên ở đây tránh những thứ nó
làm hỏng: chữ hoa thả (chữ cái đứng riêng một dòng), đường kẻ phía trên và bên
trái đoạn (mất hẳn), nền tô màu, thụt treo kèm tab (lệch dòng). Font là Georgia
và Arial - có sẵn cả trên Windows lẫn iPhone, đủ dấu tiếng Việt - nên hai nơi
hiện giống nhau, không bị thay bằng Times. Câu trích là **nguyên văn** trong bài, đã kiểm bằng máy ở
``editor.verbatim_quotes`` - nó chỉ nhắc lại, không thêm lời.

Lề trái phải bằng nhau. Word không gạch chân xanh đỏ: tài liệu đánh dấu tiếng
Việt và tắt hiển thị lỗi chính tả, ngữ pháp - bộ kiểm của Word hay bắt nhầm
tên riêng và chữ nước ngoài trong lời nói.

Trang cuối là phần tóm tắt.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .editor import DocLayout, DocSummary

BODY_FONT = "Georgia"
DISPLAY_FONT = "Arial"                           # tít, đề mục, số trang
BODY_SIZE = 11.5
BODY_SPACING = 1.3                               # bội số dòng: co giãn được khi xem trên điện thoại

INK = RGBColor(0x1C, 0x24, 0x23)
ACCENT = RGBColor(0x0E, 0x6A, 0x5F)     # xanh mực, cùng sắc với nút chính của app
MUTED = RGBColor(0x5F, 0x6D, 0x6A)
ACCENT_HEX = "0E6A5F"
RULE_HEX = "C5D1CE"

PAGE_W, PAGE_H = 21.0, 29.7
MARGIN_X = 2.2                           # lề trái = lề phải; điện thoại thu cả trang
                                         # cho vừa màn hình, lề hẹp thì chữ to hơn
PARAGRAPH_GAP = 8                        # pt giữa hai đoạn
QUOTE_INDENT = 1.0                       # câu trích thụt vào hai bên
QUOTE_MIN_PARAGRAPHS = 4

POINT_STYLE = "Key Point"
SUMMARY_HEADING = "Tóm tắt ý chính"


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
        fmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        fmt.line_spacing = BODY_SPACING
        # Tách đoạn bằng khoảng trống, không thụt đầu dòng: lối sách báo (đoạn đầu
        # mục không thụt, đoạn sau thụt) trông như canh lề lệch, nhất là trên điện thoại.
        fmt.space_after = Pt(PARAGRAPH_GAP)
    else:
        # Kiểu đơn giản: một cột rộng, chữ to hơn, cách đoạn rõ.
        normal.font.size = Pt(12)
        fmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
        fmt.line_spacing = 1.4
        fmt.space_after = Pt(PARAGRAPH_GAP)

    title = styles["Title"]
    _strip_borders(title)
    _fonts(title.element, DISPLAY_FONT)
    title.font.size = Pt(30 if magazine else 26)
    title.font.bold = True
    title.font.color.rgb = INK
    title.paragraph_format.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    title.paragraph_format.line_spacing = Pt(36 if magazine else 31)
    title.paragraph_format.space_after = Pt(10)
    title.paragraph_format.keep_with_next = True

    # Heading 2: tiêu đề mục trong bài. Heading 3: đề mục nhỏ ở trang tóm tắt.
    for name, size, before, after in (("Heading 1", 22, 24, 14), ("Heading 2", 13, 14, 5),
                                      ("Heading 3", 11.5, 16, 6)):
        heading = styles[name]
        _fonts(heading.element, DISPLAY_FONT)
        heading.font.size = Pt(size)
        heading.font.bold = True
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
    # Không thụt treo kèm tab: trình xem trên điện thoại làm lệch dòng thứ hai.
    pfmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
    pfmt.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    pfmt.line_spacing = BODY_SPACING
    pfmt.space_after = Pt(9)


def _page(document, title: str, magazine: bool) -> None:
    section = document.sections[0]
    section.page_width, section.page_height = Cm(PAGE_W), Cm(PAGE_H)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.2)
    section.left_margin = section.right_margin = Cm(MARGIN_X)
    section.footer_distance = Cm(1.0)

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

def _head(document, info: DocInfo):
    """Chỉ có tít, kèm đường kẻ mảnh ngăn với thân bài."""
    title = document.add_paragraph(info.title, style="Title")
    title.paragraph_format.space_after = Pt(18)
    _border(title, "bottom", RULE_HEX, 6, space=12)
    return title


def _pull_quote(document, quote: str) -> None:
    paragraph = document.add_paragraph()
    fmt = paragraph.paragraph_format
    fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
    fmt.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    fmt.line_spacing = Pt(20)
    fmt.space_before = Pt(16)
    fmt.space_after = Pt(16)
    fmt.left_indent = fmt.right_indent = Cm(QUOTE_INDENT)
    fmt.keep_together = True
    # Chỉ kẻ dưới: điện thoại bỏ mất đường kẻ phía trên đoạn.
    _border(paragraph, "bottom", ACCENT_HEX, 12, space=8)
    _run(paragraph, f"“{quote}”", size=15, colour=ACCENT, italic=True)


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
        # Không phân biệt hoa thường: câu trích lấy giữa câu được viết hoa chữ đầu.
        source = next((i for i, text in enumerate(paragraphs)
                       if quote.lower() in " ".join(text.split()).lower()), None)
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
        return last

    layout = layout or DocLayout()
    headings = layout.headings
    slots = _place_quotes(paragraphs, layout.quotes, avoid=headings)
    last = None
    for index, text in enumerate(paragraphs):
        if index in headings:
            _section_heading(document, headings[index])
        last = document.add_paragraph(text)
        last.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        if index + 1 in slots:
            _pull_quote(document, slots[index + 1])
    return last


def _summary(document, summary: DocSummary) -> None:
    heading = document.add_paragraph(SUMMARY_HEADING, style="Heading 1")
    heading.paragraph_format.page_break_before = True
    # Kẻ dưới chứ không kẻ trên: điện thoại bỏ mất đường kẻ phía trên đoạn.
    _border(heading, "bottom", ACCENT_HEX, 12, space=6)

    if summary.overview:
        document.add_paragraph("Tổng quan", style="Heading 3")
        box = document.add_paragraph(summary.overview)
        fmt = box.paragraph_format
        # Không tô nền, không kẻ trái: điện thoại bỏ cả hai, còn lại một khối
        # thụt lề lạc lõng. Chữ to và nghiêng là đủ tách khỏi phần dưới.
        fmt.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        fmt.space_after = Pt(8)
        for run in box.runs:
            run.font.size = Pt(12.5)
            run.italic = True

    if summary.points:
        document.add_paragraph("Các ý chính", style="Heading 3")
        for number, point in enumerate(summary.points, 1):
            item = document.add_paragraph(style=POINT_STYLE)
            _run(item, f"{number}.  ", font=DISPLAY_FONT, size=12, colour=ACCENT, bold=True)
            item.add_run(point)



def render_docx(info: DocInfo, paragraphs: list[str],
                summary: DocSummary | None = None,
                layout: DocLayout | None = None,
                magazine: bool = True) -> bytes:
    """Nội dung file .docx. Trả về bytes để bên gọi tự ghi cho an toàn.

    ``magazine``: dàn trang kiểu tạp chí (tiêu đề mục và câu trích theo ``layout``
    do AI đề xuất). Tắt thì ra bản đơn giản. Cả hai đều một cột.
    """
    document = Document()
    _styles(document, magazine)
    _language(document)
    _quiet_proofing(document)
    _page(document, info.title, magazine)

    props = document.core_properties
    props.title = info.title
    props.author = "VideoOCR"
    props.subject = f"Chép lời từ {info.source}"
    props.language = "vi-VN"

    _head(document, info)
    _body(document, paragraphs, layout if magazine else None, magazine)

    if summary is not None and (summary.overview or summary.points):
        _summary(document, summary)

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _is_pull_quote(paragraph) -> bool:
    """Câu trích in to do chính app dàn trang: có kẻ viền, thụt hai bên, chữ nghiêng."""
    ppr = paragraph._p.pPr
    runs = [run for run in paragraph.runs if run.text.strip()]
    return (ppr is not None and ppr.find(qn("w:pBdr")) is not None
            and paragraph.paragraph_format.left_indent is not None
            and bool(runs) and all(run.italic for run in runs))


def read_docx(path: Path) -> tuple[str, list[str]]:
    """Tiêu đề và các đoạn thân bài của một file .docx, để tóm tắt và dàn trang lại.

    Bỏ những gì sẽ làm lại: đề mục cũ, câu trích, trang tóm tắt của chính app.
    Chữ hoa thả của bản cũ (một chữ cái nằm riêng trong khung) được nối lại vào
    đoạn sau nó.
    """
    document = Document(str(path))
    title = ""
    body: list[str] = []
    carry = ""
    for paragraph in document.paragraphs:
        text = " ".join(paragraph.text.split())
        ppr = paragraph._p.pPr
        if ppr is not None and ppr.find(qn("w:framePr")) is not None:
            carry += text
            continue
        if not text:
            continue
        style = paragraph.style.name if paragraph.style is not None else ""
        if style == "Title":
            title = title or text
            continue
        if style == "Heading 1" and text == SUMMARY_HEADING:
            break
        if style.startswith("Heading") or _is_pull_quote(paragraph):
            continue
        body.append((carry + text).removesuffix("■").strip())
        carry = ""
    return title, body


def title_from_filename(video: Path) -> str:
    """Tiêu đề dự phòng khi không có tóm tắt: tên file, bỏ gạch nối gạch dưới."""
    name = video.stem.replace("_", " ").replace("-", " ")
    return " ".join(name.split()) or video.name
