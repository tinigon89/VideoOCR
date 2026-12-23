"""Hai ô tích nhận người nói ở trang nhận dạng."""

import pytest

tk = pytest.importorskip("tkinter")


def make_app(tmp_path, monkeypatch, installed):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr("videoocr.speakers.available", lambda: installed)
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("không có màn hình để dựng cửa sổ")
    from videoocr.gui import App
    return window, App(window)


@pytest.fixture
def app(tmp_path, monkeypatch):
    window, application = make_app(tmp_path, monkeypatch, installed=True)
    yield application
    try:
        window.destroy()
    except tk.TclError:
        pass


def test_speaker_checkboxes_default_on(app):
    assert app.var_speakers.get() is True and app.var_speaker_file.get() is True


def test_speaker_checkboxes_roundtrip(app):
    app.var_speakers.set(False)
    app.var_speaker_file.set(True)
    settings = app._collect_settings()
    assert settings.speaker_detection is False and settings.speaker_export is True


def test_speaker_file_disabled_when_detection_off(app):
    app.var_speakers.set(False)
    assert app.chk_speaker_file.instate(["disabled"])
    app.var_speakers.set(True)
    assert not app.chk_speaker_file.instate(["disabled"])


def test_speaker_file_disabled_when_not_installed(app):
    # Dựng thêm cửa sổ Tk thứ tư trong cùng tiến trình hay làm Tcl hỏng, kéo theo
    # test libmpv thật bị crash; nên giả lập "chưa cài" trên chính cửa sổ đang có.
    assert app.speakers_installed is True
    app.speakers_installed = False
    app._sync_speaker_file()
    assert app.chk_speaker_file.instate(["disabled"])
    app.var_speakers.set(True)
    assert app.chk_speaker_file.instate(["disabled"])


# --- Nút "Chỉ nhận người nói" ---

@pytest.fixture
def film(app, tmp_path):
    """Một phim đã có .srt, đang hiện và được tích trên bảng."""
    from videoocr.scanner import scan_entries
    folder = tmp_path / "phim"
    folder.mkdir()
    (folder / "a.mp4").write_bytes(b"x")
    (folder / "a.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nChào\n", encoding="utf-8")
    app.var_dir.set(str(folder))
    app.entries = scan_entries(folder)
    app.by_path = {str(e.video): e for e in app.entries}
    return folder / "a.mp4"


def test_label_button_launches_without_api_key(app, film, monkeypatch):
    from videoocr import pipeline
    launched = []
    monkeypatch.setattr(app, "_launch", lambda action, status, mode: launched.append((action, mode)))
    app.btn_label.invoke()
    assert launched == [(pipeline.label_speakers, "speakers")]


def test_label_button_needs_the_library(app, film, monkeypatch):
    shown = []
    monkeypatch.setattr("videoocr.gui.messagebox.showinfo", lambda *a: shown.append(a))
    monkeypatch.setattr(app, "_launch", lambda *a: pytest.fail("chưa cài thì không được chạy"))
    app.speakers_installed = False
    app.btn_label.invoke()
    assert "setup_gpu.bat" in shown[0][1]


def test_label_button_disabled_while_busy(app):
    app._busy(True)
    assert app.btn_label.instate(["disabled"])
    app._busy(False)
    assert not app.btn_label.instate(["disabled"])


def test_label_events_leave_subtitle_columns_as_they_are(app, film):
    """Nhận người nói không tạo phụ đề: cột .srt không được thành "Xong · n khối"."""
    from videoocr.pipeline import Event
    before = {k: dict(v) for k, v in app.cells.items()}
    finished = {k: dict(v) for k, v in app.finished.items()}
    for kind, level in (("file_start", "info"), ("file_done", "success"), ("file_done", "error")):
        app._handle(Event(kind=kind, level=level, index=1, total=1, path=film, cues=5,
                          message="a.mp4", stage="speakers"))
        if kind == "file_start":
            assert "người nói" in app.var_status.get()
    assert {k: dict(v) for k, v in app.cells.items()} == before
    assert {k: dict(v) for k, v in app.finished.items()} == finished


def test_label_steps():
    from videoocr.gui import steps_for
    assert [key for key, *_ in steps_for("speakers", True, True)] == ["scan", "speakers"]
