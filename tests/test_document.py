"""File .docx dựng ra mở được và đúng bố cục."""

import io

from docx import Document

from videoocr.document import AI_NOTE, DocInfo, render_docx, title_from_filename
from videoocr.editor import DocSummary


def build(summary=None):
    info = DocInfo(title="Vòng luẩn quẩn", source="phim.mp4", duration="6 phút 45 giây",
                   model="gemini-test")
    data = render_docx(info, ["Đoạn một.", "Đoạn hai."], summary)
    return Document(io.BytesIO(data))


def texts(document):
    return [p.text for p in document.paragraphs]


def test_title_meta_and_body_in_order():
    document = build()
    paragraphs = texts(document)
    assert paragraphs[0] == "Vòng luẩn quẩn"
    assert document.paragraphs[0].style.name == "Title"
    assert "Nguồn: phim.mp4" in paragraphs[1]
    assert "6 phút 45 giây" in paragraphs[1]
    assert paragraphs[2:4] == ["Đoạn một.", "Đoạn hai."]


def test_no_summary_page_without_summary():
    assert "Tóm tắt ý chính" not in texts(build())


def test_summary_page_comes_last():
    document = build(DocSummary(title="T", overview="Tổng quan ngắn.",
                                points=["Ý một.", "Ý hai."]))
    paragraphs = texts(document)
    start = paragraphs.index("Tóm tắt ý chính")
    assert start > paragraphs.index("Đoạn hai.")
    assert document.paragraphs[start].style.name == "Heading 1"
    assert "Tổng quan ngắn." in paragraphs[start:]
    bullets = [p.text for p in document.paragraphs[start:] if p.style.name == "List Bullet"]
    assert bullets == ["Ý một.", "Ý hai."]
    assert paragraphs[-1] == AI_NOTE


def test_body_is_marked_vietnamese():
    xml = build().styles["Normal"].element.xml
    assert 'w:val="vi-VN"' in xml


def test_page_numbers_in_footer():
    footer_xml = build().sections[0].footer._element.xml
    assert "PAGE" in footer_xml and "NUMPAGES" in footer_xml


def test_title_from_filename(tmp_path):
    assert title_from_filename(tmp_path / "bai_giang-so_1.mp4") == "bai giang so 1"
