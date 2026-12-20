"""File .docx dựng ra mở được và đúng bố cục."""

import io

from docx import Document

from docx.oxml.ns import qn
from lxml import etree

from videoocr.document import (AI_NOTE, KICKER, POINT_STYLE, DocInfo, _quote_slots,
                               render_docx, title_from_filename)
from videoocr.editor import DocSummary


def build(summary=None, body=("Đoạn một.", "Đoạn hai.")):
    info = DocInfo(title="Vòng luẩn quẩn", source="phim.mp4", duration="6 phút 45 giây",
                   model="gemini-test")
    data = render_docx(info, list(body), summary)
    return Document(io.BytesIO(data))


def texts(document):
    return [p.text for p in document.paragraphs]


def test_title_meta_and_body_in_order():
    document = build()
    paragraphs = texts(document)
    assert paragraphs[0] == KICKER
    assert paragraphs[1] == "Vòng luẩn quẩn"
    assert document.paragraphs[1].style.name == "Title"
    assert "Nguồn: phim.mp4" in paragraphs[2]
    assert "6 phút 45 giây" in paragraphs[2]
    assert paragraphs[3] == "Đoạn một."
    assert paragraphs[4].startswith("Đoạn hai.")      # kèm dấu hết bài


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
    assert points == ["1\tÝ một.", "2\tÝ hai."]
    assert paragraphs[-1] == AI_NOTE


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


def test_body_runs_in_two_columns():
    document = build()
    cols = [s._sectPr.find(qn("w:cols")).get(qn("w:num")) for s in document.sections]
    assert cols == ["1", "2", "1"]


def test_page_number_in_footer():
    footer_xml = build().sections[0].footer._element.xml
    assert "PAGE" in footer_xml and "Vòng luẩn quẩn" in footer_xml


LONG = ("Tiền của đàn ông đều dùng để nuôi phụ nữ, tiền của phụ nữ đều chảy vào túi "
        "ông chủ, đó là sự thật vì sao người nghèo khó đổi đời.")


def test_long_opening_paragraph_gets_drop_cap():
    document = build(body=(LONG, "Đoạn hai."))
    drop = document.paragraphs[3]
    assert drop.text == "T"
    assert drop._p.pPr.find(qn("w:framePr")).get(qn("w:dropCap")) == "drop"
    assert document.paragraphs[4].text == LONG[1:]


def test_short_opening_paragraph_has_no_drop_cap():
    xml = build().element.xml
    assert "w:dropCap" not in xml


def test_pull_quotes_are_placed_between_paragraphs():
    body = [f"Đoạn số {n}." for n in range(1, 7)]
    quote = "Một câu trích đủ dài để in to giữa trang."
    document = build(DocSummary(title="T", overview="O", points=["Ý."], quotes=[quote]),
                     body=body)
    paragraphs = texts(document)
    at = paragraphs.index(f"“{quote}”")
    assert paragraphs[at - 1] == "Đoạn số 3." and paragraphs[at + 1] == "Đoạn số 4."


def test_quote_slots_spread_and_skip_short_texts():
    assert _quote_slots(3, 2) == []
    assert _quote_slots(9, 2) == [3, 6]
    assert _quote_slots(6, 0) == []


def test_title_from_filename(tmp_path):
    assert title_from_filename(tmp_path / "bai_giang-so_1.mp4") == "bai giang so 1"
