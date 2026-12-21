"""Khung Xem trước: chọn cách xem theo file có trên đĩa, ghép câu gốc với câu dịch."""

from pathlib import Path

import pytest

from videoocr.preview import (BOTH, EDITED, ORIGINAL, TRANSCRIPT, TRANSLATED, clock,
                              cue_rows, pair, read_paragraphs, views_for)
from videoocr.scanner import scan_entries
from videoocr.subtitle import Cue

ZH = "1\n00:00:01,200 --> 00:00:03,400\n吉米，大家都去赶集了\n\n2\n00:00:03,600 --> 00:00:06,000\n你怎么还在这里\n"
VI = "1\n00:00:01,200 --> 00:00:03,400\nJimmy ơi, mọi người đi chợ\n\n2\n00:00:03,600 --> 00:00:06,000\nSao em còn ở đây\n"


def entry_for(folder: Path, name: str):
    return next(e for e in scan_entries(folder, documents=True) if e.video.name == name)


@pytest.fixture
def folder(tmp_path):
    for name in ("a.mp4", "b.mp4", "c.mp4", "d.mp4"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "a.stt").write_text(ZH, encoding="utf-8")
    (tmp_path / "a.srt").write_text(VI, encoding="utf-8")
    (tmp_path / "b.srt").write_text(VI, encoding="utf-8")
    (tmp_path / "c.stt").write_text(ZH, encoding="utf-8")
    return tmp_path


class TestViews:
    def test_both_files(self, folder):
        assert views_for(entry_for(folder, "a.mp4"), "srt") == [BOTH, ORIGINAL, TRANSLATED]

    def test_only_srt_is_one_view_named_after_file(self, folder):
        views = views_for(entry_for(folder, "b.mp4"), "srt")
        assert [v.label for v in views] == ["b.srt"]

    def test_only_stt(self, folder):
        assert views_for(entry_for(folder, "c.mp4"), "srt") == [ORIGINAL]

    def test_nothing(self, folder):
        assert views_for(entry_for(folder, "d.mp4"), "srt") == []

    def test_documents(self, folder):
        (folder / "a.txt").write_text("chép lời", encoding="utf-8")
        assert views_for(entry_for(folder, "a.mp4"), "docx") == [TRANSCRIPT]
        from docx import Document
        doc = Document()
        doc.add_paragraph("Đã biên tập")
        doc.save(folder / "a.docx")
        assert views_for(entry_for(folder, "a.mp4"), "docx") == [TRANSCRIPT, EDITED]


def test_clock():
    assert clock(5.7) == "00:05"
    assert clock(65) == "01:05"
    assert clock(3725) == "1:02:05"


def cues(*starts):
    return [Cue(s, s + 1, f"c{s}") for s in starts]


class TestPair:
    def test_same_count_by_order(self):
        assert [(o.text, t.text) for o, t in pair(cues(1, 2), cues(1.05, 2.2))] == [
            ("c1", "c1.05"), ("c2", "c2.2")]

    def test_different_count_by_start(self):
        result = pair(cues(1, 2, 3), cues(1, 3))
        assert [(o.text, t.text if t else None) for o, t in result] == [
            ("c1", "c1"), ("c2", None), ("c3", "c3")]


class TestRows:
    def test_both_puts_original_above_translation(self):
        rows = cue_rows(cues(1), [Cue(1, 2, "dịch")], "both")
        assert rows == [("00:01", "dịch", "c1")]

    def test_missing_translation_is_marked(self):
        rows = cue_rows(cues(1, 2), cues(1), "both")
        assert rows[1] == ("00:02", "(chưa có câu dịch)", "c2")

    def test_labels_join_the_clock(self):
        rows = cue_rows([Cue(1, 2, "a"), Cue(3, 4, "b")], None, "original", ["N1 nữ", None])
        assert rows[0][0].endswith("· N1 nữ") and "·" not in rows[1][0]

    def test_labels_in_both_view(self):
        rows = cue_rows([Cue(1, 2, "a")], [Cue(1, 2, "x")], "both", ["N2 nam"])
        assert rows[0][0] == "00:01 · N2 nam"

    def test_single_views(self):
        assert cue_rows(cues(1), None, "original") == [("00:01", "c1", "")]
        assert cue_rows(None, cues(2), "translated") == [("00:02", "c2", "")]


def test_read_paragraphs_txt(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("Đoạn một\ncòn tiếp.\n\n\nĐoạn hai.\n", encoding="utf-8")
    assert read_paragraphs(path) == ["Đoạn một còn tiếp.", "Đoạn hai."]


def test_read_paragraphs_docx(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_paragraph("Một")
    doc.add_paragraph("")
    doc.add_paragraph("Hai")
    doc.save(tmp_path / "a.docx")
    assert read_paragraphs(tmp_path / "a.docx") == ["Một", "Hai"]


# ----- trong cửa sổ ----------------------------------------------------------

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app(folder, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("không có màn hình để dựng cửa sổ")
    from videoocr.gui import App
    application = App(window)
    application.var_dir.set(str(folder))
    application._apply_scan(application.scan_generation, scan_entries(folder, documents=True))
    yield application
    try:
        window.destroy()
    except tk.TclError:
        pass


def text_of(app):
    return app.preview.text.get("1.0", "end")


def key(app, name):
    return next(k for k in app.order if Path(k).name == name)


def test_nothing_selected(app):
    assert "Chọn một dòng" in text_of(app)


def test_selected_row_shows_both(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    shown = text_of(app)
    assert "吉米，大家都去赶集了" in shown and "Jimmy ơi, mọi người đi chợ" in shown
    app.preview._choose("translated")
    assert "吉米" not in text_of(app) and "Jimmy" in text_of(app)
    # Lựa chọn được nhớ khi sang dòng khác cũng có đủ hai bản.
    app.tree.selection_set(key(app, "c.mp4"))
    app._preview_selected()
    assert "吉米" in text_of(app)          # c chỉ có bản gốc


def test_row_without_subtitles(app):
    app.tree.selection_set(key(app, "d.mp4"))
    app._preview_selected()
    assert "Chưa có phụ đề" in text_of(app)


def test_finished_file_shows_when_nothing_selected(app, folder):
    app.tree.selection_remove(app.tree.selection())
    app.tree.focus("")
    app._preview_finished(folder / "b.mp4")
    assert "Sao em còn ở đây" in text_of(app)


def test_finished_file_does_not_steal_selection(app, folder):
    app.tree.selection_set(key(app, "c.mp4"))
    app.tree.focus(key(app, "c.mp4"))
    app._preview_selected()
    app._preview_finished(folder / "b.mp4")
    assert "吉米" in text_of(app) and "Sao em" not in text_of(app)


def test_redraws_when_file_changes(app, folder):
    app.tree.selection_set(key(app, "b.mp4"))
    app._preview_selected()
    (folder / "b.srt").write_text(VI.replace("Sao em còn ở đây", "Câu đã sửa"),
                                  encoding="utf-8")
    app._preview_finished(folder / "b.mp4")
    assert "Câu đã sửa" in text_of(app)


def test_hint_to_keep_original(app):
    app.var_translate.set(True)
    app.var_keep_stt.set(False)
    app.tree.selection_set(key(app, "b.mp4"))
    app._preview_selected()
    assert "Giữ bản nguyên ngữ .stt" in app.preview.var_caption.get()


def test_combined_cues_put_original_above_translation():
    from videoocr.preview import combined_cues
    # Khác số khối: ghép theo mốc bắt đầu, câu không có bản dịch giữ nguyên.
    result = combined_cues(cues(1, 2), [Cue(1, 2, "một")])
    assert [c.text for c in result] == ["c1\nmột", "c2"]
    same = combined_cues(cues(1), [Cue(1, 2, "một")])
    assert same[0].text == "c1\nmột" and same[0].start == 1


def test_cue_follows_video_time(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    pv = app.preview
    assert pv.cue_at(0.5) is None              # trước câu đầu
    assert pv.cue_at(2.0) == 0
    assert pv.cue_at(3.5) == 0                 # vừa hết câu: giữ tô sáng thêm chút
    assert pv.cue_at(30.0) is None             # đã qua câu cuối
    assert pv.cue_at(4.0) == 1
    pv._on_time(4.0)
    start, end = pv.text.tag_ranges("now")
    assert "你怎么还在这里" in pv.text.get(start, end)


def test_both_view_writes_combined_subtitle(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    entry = app.preview.entry
    sub = app.preview._render(entry, BOTH)
    text = sub.read_text(encoding="utf-8")
    assert "吉米，大家都去赶集了\nJimmy ơi, mọi người đi chợ" in text
    assert app.preview._render(entry, ORIGINAL) == entry.stt


def test_expand_window_follows_selection(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    pv = app.preview
    pv.expand()
    assert pv.big is not None and pv.suspended
    assert "吉米" in pv.big.text.get("1.0", "end")
    pv._choose("translated")
    assert "吉米" not in pv.big.text.get("1.0", "end")
    app.tree.selection_set(key(app, "b.mp4"))
    app._preview_selected()
    assert pv.big.entry.video.name == "b.mp4"
    pv.collapse()
    assert pv.big is None and not pv.suspended


def test_volume_shared_with_expand_window_and_saved(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    pv = app.preview
    pv.pane._on_volume_drag("30")
    pv.expand()
    assert (pv.big.pane.volume, pv.big.pane.muted) == (30, False)
    pv.big.pane.toggle_mute()
    assert pv.pane.muted and pv.muted
    pv.collapse()
    settings = app._collect_settings()
    assert (settings.preview_volume, settings.preview_muted) == (30, True)


def test_m_key_toggles_mute(app):
    pv = app.preview

    class Key:
        keysym, state = "m", 0

    assert pv._readonly(Key()) == "break"
    assert pv.pane.muted


def test_render_shows_speaker_labels_from_file(app, folder):
    from videoocr import speakers
    smap = speakers.SpeakerMap({"N1": speakers.Speaker("female", 230, 2.0)}, ["N1", None])
    speakers.save_file(folder / "a.speakers.json", smap,
                       [Cue(1.2, 3.4, "x"), Cue(3.6, 6.0, "y")])
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    shown = text_of(app)
    assert "00:01 · N1 nữ" in shown and "00:03 ·" not in shown
    app.preview._choose("translated")
    assert "00:01 · N1 nữ" in text_of(app)


def test_render_without_speaker_file_has_no_labels(app):
    app.tree.selection_set(key(app, "a.mp4"))
    app._preview_selected()
    assert "·" not in text_of(app)
