"""Các cờ dòng lệnh mới: đọc phụ đề trên hình và tách nền."""

import pytest

from videoocr import cli
from videoocr.config import Settings


@pytest.fixture(autouse=True)
def fresh_settings(monkeypatch):
    # Đừng đọc cấu hình thật của người dùng.
    monkeypatch.setattr(cli.Settings, "load", classmethod(lambda cls, path=None: Settings()))


def settings_for(*argv):
    return cli.settings_from_args(cli.build_parser().parse_args(["D:/Phim", *argv]))


def test_defaults_listen_to_speech():
    settings = settings_for()
    assert settings.subtitle_source == "speech" and not settings.vocal_separation


def test_ocr_with_region():
    settings = settings_for("--ocr", "--ocr-region", "0.1,0.8,0.8,0.15")
    assert settings.subtitle_source == "ocr"
    assert settings.ocr_region == [0.1, 0.8, 0.8, 0.15]


def test_bad_region_is_refused():
    with pytest.raises(SystemExit):
        settings_for("--ocr-region", "0.1,0.8")


def test_separate_vocals():
    assert settings_for("--separate-vocals").vocal_separation


def test_sidebar_step_names_follow_the_source():
    from videoocr.gui import steps_for
    assert steps_for("srt", False, False, source="ocr")[1][1] == "Đọc chữ trên hình"
    assert steps_for("srt", False, False)[1][1] == "Nhận dạng lời nói"


def test_ai_after_all():
    assert not settings_for().ai_after_all
    assert settings_for("--ai-after-all").ai_after_all


def test_speakers_on_by_default():
    settings = settings_for()
    assert settings.speaker_detection and settings.speaker_export


def test_no_speakers_flag():
    assert not settings_for("--no-speakers").speaker_detection


def test_no_speaker_file_flag():
    settings = settings_for("--no-speaker-file")
    assert not settings.speaker_export and settings.speaker_detection


def test_speakers_only_runs_label_speakers(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    called = []

    def label(settings, emit, cancel):
        called.append(settings.input_dir)
        return cli.pipeline.Summary()

    monkeypatch.setattr(cli.pipeline, "label_speakers", label)
    monkeypatch.setattr(cli.pipeline, "run", lambda *a, **k: pytest.fail("không được nhận dạng"))
    assert cli.main([str(tmp_path), "--speakers-only"]) == 0
    assert called == [str(tmp_path)]
