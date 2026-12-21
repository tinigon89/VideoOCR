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
