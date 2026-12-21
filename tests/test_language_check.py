"""Cảnh báo khi ô Ngôn ngữ nói khác tiếng Whisper nghe được ở đầu video."""

import wave
from types import SimpleNamespace as NS

import numpy as np

from videoocr import transcriber as T


def write_wav(path, seconds, rate=16000):
    samples = (0.2 * np.sin(np.arange(int(seconds * rate)) / rate * 2 * np.pi * 200))
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((samples * 32767).astype("<i2").tobytes())


class FakeModel:
    def __init__(self, result=("en", 0.97), fail=False):
        self.result, self.fail, self.calls = result, fail, []

    def detect_language(self, audio=None, **kwargs):
        self.calls.append((len(audio), kwargs))
        if self.fail:
            raise RuntimeError("hỏng")
        return self.result[0], self.result[1], [self.result]


def make(model):
    tr = T.Transcriber(device="cpu", compute_type="int8")
    tr._model = model
    return tr


def test_detect_language_returns_code_and_probability(tmp_path):
    write_wav(tmp_path / "a.wav", 3)
    model = FakeModel(("en", 0.97))
    assert make(model).detect_language(tmp_path / "a.wav") == ("en", 0.97)
    length, kwargs = model.calls[0]
    assert length == 3 * 16000 and kwargs.get("vad_filter") is True


def test_detect_language_reads_only_the_start(tmp_path):
    write_wav(tmp_path / "a.wav", T.LANGUAGE_CHECK_SECONDS + 5)
    model = FakeModel()
    make(model).detect_language(tmp_path / "a.wav")
    assert model.calls[0][0] == T.LANGUAGE_CHECK_SECONDS * 16000


def test_detect_language_failure_is_none(tmp_path):
    write_wav(tmp_path / "a.wav", 1)
    assert make(FakeModel(fail=True)).detect_language(tmp_path / "a.wav") is None
    assert make(FakeModel()).detect_language(tmp_path / "khong-co.wav") is None
