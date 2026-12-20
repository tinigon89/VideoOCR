"""File .txt và .docx lẻ (không có video): bỏ bước nhận dạng, chỉ biên tập/dàn trang."""

import unicodedata

import pytest
from docx import Document

from videoocr import transcript
from videoocr.document import DocInfo, read_docx, render_docx
from videoocr.editor import DocLayout, DocSummary
from videoocr.scanner import (
    doc_job_for,
    find_text_sources,
    layout_path_for,
    scan_entries,
)


def make_docx(path, paragraphs, **kwargs):
    path.write_bytes(render_docx(DocInfo(title="Tiêu đề cũ", source="x"), paragraphs, **kwargs))


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "phim.mp4").write_bytes(b"x")
    (tmp_path / "phim.txt").write_text("câu của video\n", encoding="utf-8")
    (tmp_path / "phim.docx").write_bytes(b"x")
    (tmp_path / "ghi chep.txt").write_text("câu một.\ncâu hai.\n", encoding="utf-8")
    make_docx(tmp_path / "bai viet.docx", ["Đoạn một của bài.", "Đoạn hai của bài."])
    (tmp_path / "bai viet (dàn trang).docx").write_bytes(b"x")    # đầu ra cũ
    (tmp_path / "~$tam.docx").write_bytes(b"x")                    # file tạm của Word
    (tmp_path / "ban nhap.txt").write_text("thô\n", encoding="utf-8")
    make_docx(tmp_path / "ban nhap.docx", ["Đã biên tập từ .txt"])  # đầu ra của ban nhap.txt
    return tmp_path


class TestFindTextSources:
    def test_only_standalone_text_files(self, folder):
        names = [p.name for p in find_text_sources(folder)]
        assert names == ["bai viet.docx", "ban nhap.txt", "ghi chep.txt"]

    def test_scan_lists_them_after_videos_only_when_asked(self, folder):
        assert [e.kind for e in scan_entries(folder)] == ["video"]
        entries = scan_entries(folder, documents=True)
        assert [e.kind for e in entries] == ["video", "docx", "txt", "txt"]
        docx_entry = entries[1]
        assert docx_entry.docx == layout_path_for(folder / "bai viet.docx")
        assert docx_entry.has_docx                 # đã có bản dàn trang từ trước

    def test_jobs_never_transcribe(self, folder):
        txt_job = doc_job_for(folder / "ghi chep.txt")
        assert txt_job.txt == folder / "ghi chep.txt"
        assert txt_job.docx == folder / "ghi chep.docx"
        assert not txt_job.needs_transcribe and txt_job.source_docx is None
        docx_job = doc_job_for(folder / "bai viet.docx")
        assert docx_job.source_docx == folder / "bai viet.docx"
        assert docx_job.docx.name == "bai viet (dàn trang).docx"


class TestReadDocx:
    def test_drops_old_headings_quotes_and_summary(self, tmp_path):
        body = [f"Đoạn số {n} của bài này đủ dài để làm câu trích." for n in range(1, 8)]
        path = tmp_path / "cu.docx"
        make_docx(path, body,
                  summary=DocSummary(title="T", overview="Tổng quan.", points=["Ý."]),
                  layout=DocLayout(headings={3: "Mục cũ"},
                                   quotes=["Đoạn số 6 của bài này đủ dài để làm câu trích."]))
        title, paragraphs = read_docx(path)
        assert title == "Tiêu đề cũ"
        assert paragraphs == body

    def test_rejoins_old_drop_cap(self, tmp_path):
        document = Document()
        frame = document.add_paragraph("N")
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        element = OxmlElement("w:framePr")
        element.set(qn("w:dropCap"), "drop")
        frame._p.get_or_add_pPr().append(element)
        document.add_paragraph("hững điều gì càng biết sớm càng tốt.  ■")
        path = tmp_path / "drop.docx"
        document.save(str(path))
        assert read_docx(path)[1] == ["Những điều gì càng biết sớm càng tốt."]


def cp1258(text: str) -> bytes:
    """Mã hoá như Windows: nguyên âm có mũ/móc dựng sẵn, dấu thanh tách riêng."""
    tones = {"\u0300", "\u0301", "\u0303", "\u0309", "\u0323"}
    out = b""
    for char in text:
        try:
            out += char.encode("cp1258")
            continue
        except UnicodeEncodeError:
            pass
        parts = unicodedata.normalize("NFD", char)
        base = unicodedata.normalize("NFC", "".join(c for c in parts if c not in tones))
        out += base.encode("cp1258") + "".join(c for c in parts if c in tones).encode("cp1258")
    return out


class TestReadTxt:
    def test_other_encodings(self, tmp_path):
        path = tmp_path / "a.txt"
        path.write_text("Xin chào các bạn.\n", encoding="utf-16")
        assert transcript.read_txt(path) == ["Xin chào các bạn."]
        path.write_bytes(cp1258("Tiếng Việt có dấu.\n"))
        assert transcript.read_txt(path) == ["Tiếng Việt có dấu."]

    def test_one_huge_line_is_split_at_sentences(self, tmp_path):
        sentence = "Đây là một câu khá dài trong bài viết dồn hết vào một dòng duy nhất."
        path = tmp_path / "b.txt"
        path.write_text(" ".join([sentence] * 40), encoding="utf-8")
        lines = transcript.read_txt(path)
        assert len(lines) > 1
        assert " ".join(lines) == " ".join([sentence] * 40)
