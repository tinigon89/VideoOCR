"""Bộ tách giọng: dựng đúng lệnh, dọn file tạm, báo rõ khi chưa cài thư viện."""

import sys
import types
from pathlib import Path

import pytest

from videoocr import separator as sep


class FakeAudioSeparator:
    made = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.model = None
        FakeAudioSeparator.made.append(self)

    def load_model(self, model_filename):
        self.model = model_filename

    def separate(self, path, custom_output_names=None):
        out = Path(self.kwargs["output_dir"]) / f"{custom_output_names['Vocals']}.wav"
        out.write_bytes(b"vocals-44k")
        return [out.name]                     # audio-separator trả tên file tương đối


@pytest.fixture
def fake_library(monkeypatch):
    FakeAudioSeparator.made = []
    package = types.ModuleType("audio_separator")
    module = types.ModuleType("audio_separator.separator")
    module.Separator = FakeAudioSeparator
    monkeypatch.setitem(sys.modules, "audio_separator", package)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", module)
    monkeypatch.setattr(sep, "available", lambda: True)
    calls = []

    def fake_ffmpeg(args, what):
        calls.append(args)
        Path(args[-1]).write_bytes(b"wav")

    monkeypatch.setattr(sep, "_ffmpeg", fake_ffmpeg)
    return calls


def test_separates_to_16k_mono_and_cleans_up(fake_library, tmp_path):
    separator = sep.VocalSeparator(tmp_path / "models")
    out = separator.separate(tmp_path / "phim.mp4", tmp_path / "giong.wav")
    assert out == tmp_path / "giong.wav" and out.exists()
    made = FakeAudioSeparator.made[0]
    assert made.model == sep.MODEL
    assert made.kwargs["output_single_stem"] == "Vocals"
    to_model, to_whisper = fake_library
    assert to_model[to_model.index("-ar") + 1] == str(sep.MODEL_RATE)
    assert to_whisper[to_whisper.index("-ac") + 1] == "1"
    assert to_whisper[to_whisper.index("-ar") + 1] == "16000"
    work = separator._work
    assert list(work.iterdir()) == []         # không để lại file 44.1kHz
    separator.unload()
    assert not work.exists() and not separator.loaded


def test_model_loads_once_for_a_whole_batch(fake_library, tmp_path):
    separator = sep.VocalSeparator(tmp_path)
    for name in ("a.mp4", "b.mp4"):
        separator.separate(tmp_path / name, tmp_path / f"{name}.wav")
    assert len(FakeAudioSeparator.made) == 1
    separator.unload()


def test_missing_library_says_how_to_install(monkeypatch, tmp_path):
    monkeypatch.setattr(sep, "available", lambda: False)
    with pytest.raises(sep.SeparationError, match="setup_tach_nen.bat"):
        sep.VocalSeparator(tmp_path).load()


def test_transcriber_unload_releases_separator():
    from videoocr.transcriber import Transcriber

    class Probe:
        released = False

        def unload(self):
            Probe.released = True

    tr = Transcriber(device="cpu", compute_type="int8")
    tr.separator = Probe()
    tr.unload()
    assert Probe.released and tr.separator is None
