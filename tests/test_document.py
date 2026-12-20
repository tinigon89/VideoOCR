"""File .docx dựng ra mở được và đúng bố cục."""

import io
import re

from docx import Document

from docx.oxml.ns import qn
from docx.shared import Cm
from lxml import etree

from videoocr.document import (POINT_STYLE, DocInfo,
                               _place_quotes, _quote_slots, render_docx,
                               title_from_filename)
from videoocr.editor import DocLayout, DocSummary


def build(summary=None, body=("Đoạn một.", "Đoạn hai."), layout=None, magazine=True):
    info = DocInfo(title="Vòng luẩn quẩn", source="phim.mp4", duration="6 phút 45 giây",
                   model="gemini-test")
    data = render_docx(info, list(body), summary, layout=layout, magazine=magazine)
    return Document(io.BytesIO(data))


def texts(document):
    return [p.text for p in document.paragraphs]


def test_title_meta_and_body_in_order():
    document = build()
    paragraphs = texts(document)
    assert paragraphs[0] == "Vòng luẩn quẩn"
    assert document.paragraphs[0].style.name == "Title"
    assert paragraphs[1] == "Đoạn một."
    assert paragraphs[2] == "Đoạn hai."


def test_no_kicker_meta_or_ai_notes():
    document = build(DocSummary(title="T", overview="O", points=["Ý."]),
                     body=[f"Đoạn {n}." for n in range(6)],
                     layout=DocLayout(headings={2: "Mục"}))
    text = "\n".join(texts(document))
    for gone in ("Chép lời video", "Nguồn:", "Chép lời và biên tập", "do AI"):
        assert gone not in text


def test_no_summary_page_without_summary():
    assert "Tóm tắt ý chính" not in texts(build())


def test_summary_page_comes_last():
    document = build(DocSummary(title="T", overview="Tổng quan ngắn.",
                                points=["Ý một.", "Ý hai."]))
    paragraphs = texts(document)
    start = paragraphs.index("Tóm tắt ý chính")
    assert start > paragraphs.index("Đoạn một.")
    assert document.paragraphs[start].style.name == "Heading 1"
    assert document.paragraphs[start].paragraph_format.page_break_before
    assert "Tổng quan ngắn." in paragraphs[start:]
    points = [p.text for p in document.paragraphs[start:] if p.style.name == POINT_STYLE]
    assert points == ["1.  Ý một.", "2.  Ý hai."]
    assert paragraphs[-1] == "2.  Ý hai."


def test_body_is_marked_vietnamese():
    document = build()
    assert 'w:val="vi-VN"' in document.styles["Normal"].element.xml
    defaults = etree.tostring(document.styles.element.find(qn("w:docDefaults")), encoding="unicode")
    assert 'w:val="vi-VN"' in defaults and "en-US" not in defaults


def test_word_does_not_underline_spelling():
    settings = build().settings.element
    assert settings.find(qn("w:hideSpellingErrors")) is not None
    assert settings.find(qn("w:hideGrammaticalErrors")) is not None
    # Thứ tự phần tử trong settings.xml có quy định, Word kén chuyện này.
    tags = [child.tag for child in settings]
    assert tags.index(qn("w:hideGrammaticalErrors")) < tags.index(qn("w:proofState"))


def test_equal_side_margins():
    section = build().sections[0]
    assert section.left_margin == section.right_margin


def test_magazine_body_is_one_column():
    document = build()
    assert len(document.sections) == 1
    assert 'w:num="2"' not in document.element.xml
    section = document.sections[0]
    measure = section.page_width - section.left_margin - section.right_margin
    assert Cm(16) <= measure <= Cm(17)


def test_page_number_in_footer():
    footer_xml = build().sections[0].footer._element.xml
    assert "PAGE" in footer_xml and "Vòng luẩn quẩn" in footer_xml


LONG = ("Tiền của đàn ông đều dùng để nuôi phụ nữ, tiền của phụ nữ đều chảy vào túi "
        "ông chủ, đó là sự thật vì sao người nghèo khó đổi đời.")


def test_phone_safe_formatting():
    """Trình xem trên điện thoại bỏ chữ hoa thả, kẻ trên/trái, nền tô và tab thụt treo."""
    summary = DocSummary(title="T", overview="Tổng quan.", points=["Ý một.", "Ý hai."])
    body = [LONG] + [f"Đoạn số {n} đủ dài để làm câu trích giữa bài." for n in range(2, 9)]
    document = build(summary, body=body,
                     layout=DocLayout(headings={3: "Mục"}, quotes=["Đoạn số 6 đủ dài để làm câu trích giữa bài."]))
    xml = document.element.xml
    for tag in ("w:framePr", "w:top ", "w:left ", "w:shd", "w:tab "):
        assert f"<{tag}" not in xml, tag
    assert "■" not in xml
    used = ("Normal", "Title", "Heading 1", "Heading 2", "Heading 3", "Footer")
    fonts = {f for name in used
             for f in re.findall(r'w:ascii="([^"]+)"', document.styles[name].element.xml)}
    assert fonts == {"Georgia", "Arial"}
    assert texts(document)[1] == LONG               # chữ cái đầu không bị tách ra


def test_pull_quotes_are_placed_between_paragraphs():
    body = [f"Đoạn số {n}." for n in range(1, 7)]
    quote = "Một câu trích đủ dài để in to giữa trang."
    document = build(body=body, layout=DocLayout(quotes=[quote]))
    paragraphs = texts(document)
    at = paragraphs.index(f"“{quote}”")
    assert paragraphs[at - 1] == "Đoạn số 3." and paragraphs[at + 1] == "Đoạn số 4."


def test_section_headings_open_their_paragraphs():
    body = [f"Đoạn số {n}." for n in range(1, 7)]
    document = build(body=body, layout=DocLayout(headings={2: "Phần giữa", 4: "Phần cuối"}))
    paragraphs = texts(document)
    at = paragraphs.index("Phần giữa")
    assert document.paragraphs[at].style.name == "Heading 2"
    assert paragraphs[at + 1] == "Đoạn số 3."
    assert paragraphs.index("Phần cuối") + 1 == paragraphs.index("Đoạn số 5.")


def test_plain_layout_is_one_column_without_magazine_touches():
    body = [LONG] + [f"Đoạn số {n}." for n in range(2, 8)]
    document = build(body=body, magazine=False,
                     layout=DocLayout(headings={3: "Mục"}, quotes=["Đoạn số 4 dài đủ để trích."]))
    paragraphs = texts(document)
    assert paragraphs[0] == "Vòng luẩn quẩn"
    assert LONG in paragraphs and "Mục" not in paragraphs
    xml = document.element.xml
    assert "w:dropCap" not in xml
    assert len(document.sections) == 1


def test_quote_slots_spread_and_skip_short_texts():
    assert _quote_slots(3, 2) == []
    assert _quote_slots(9, 2) == [3, 6]
    assert _quote_slots(6, 0) == []
    assert _quote_slots(9, 2, avoid={3}) == [4, 6]     # không chen ngay trước tiêu đề mục


def test_title_from_filename(tmp_path):
    assert title_from_filename(tmp_path / "bai_giang-so_1.mp4") == "bai giang so 1"


def test_pull_quote_keeps_away_from_its_own_paragraph():
    body = [f"Đoạn số {n} có câu riêng của đoạn {n}." for n in range(8)]
    quote = "Đoạn số 4 có câu riêng của đoạn 4."
    placed = _place_quotes(body, [quote])
    (spot,) = placed
    assert not 3 <= spot <= 6         # không đứng sát trước hay sau đoạn số 4
