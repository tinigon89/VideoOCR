"""Nghe trọn âm thanh theo từng đoạn ngắn cắt ở quãng lặng, và lọc câu bịa."""

from types import SimpleNamespace as NS

import numpy as np

from videoocr import transcriber as T
from videoocr.subtitle import Word


def seg(start, end, text, ns=0.05, lp=-0.4, cr=1.0, words=None):
    words = words if words is not None else [NS(start=start, end=end, word=text)]
    return NS(start=start, end=end, text=text, no_speech_prob=ns, avg_logprob=lp,
              compression_ratio=cr, words=words)


class TestPlanClips:
    def test_covers_everything_without_holes(self):
        clips = T.plan_clips([(3.0, 20.0), (24.0, 50.0), (80.0, 95.0)], 100.0, longest=30.0)
        assert clips[0][0] == 0.0 and clips[-1][1] == 100.0
        assert all(clips[i][1] == clips[i + 1][0] for i in range(len(clips) - 1))
        assert all(b - a <= 30.0 for a, b in clips)

    def test_cuts_in_the_middle_of_the_widest_silence(self):
        # Lời 3–20 và 24–50: trong 30 s đầu chỉ có quãng lặng 20–24 → cắt ở 22.
        clips = T.plan_clips([(3.0, 20.0), (24.0, 50.0), (80.0, 95.0)], 100.0, longest=30.0)
        assert clips[0] == (0.0, 22.0)
        assert clips[1] == (22.0, 51.0)      # cửa sổ 27–52 chỉ chạm quãng lặng 50–80 ở 50–52

    def test_never_cuts_through_speech_when_silence_exists(self):
        spans = [(0.5, 9.0), (10.0, 28.0), (29.0, 58.0), (59.0, 70.0)]
        clips = T.plan_clips(spans, 70.0, longest=30.0)
        for a, _ in clips[1:]:
            assert not any(s < a < e for s, e in spans)

    def test_no_speech_info_cuts_evenly(self):
        clips = T.plan_clips([], 75.0)
        assert clips == [(0.0, 20.0), (20.0, 40.0), (40.0, 60.0), (60.0, 75.0)]

    def test_last_clip_is_not_a_sliver(self):
        clips = T.plan_clips([], 40.5)
        assert all(b - a >= T.CLIP_SHORTEST for a, b in clips)

    def test_short_audio_is_one_clip(self):
        assert T.plan_clips([(0.2, 3.0)], 4.0) == [(0.0, 4.0)]
        assert T.plan_clips([], 0.0) == []


    def test_stretch_without_speech_is_heard_in_short_pieces(self):
        spans = [(10.0, 18.0), (60.0, 75.0)]
        clips = T.split_quiet(T.plan_clips(spans, 100.0), spans)
        quiet = [(a, b) for a, b in clips if T._overlap(a, b, spans) == 0]
        assert quiet and all(b - a <= T.QUIET_CLIP for a, b in quiet)
        assert clips[0][0] == 0.0 and clips[-1][1] == 100.0
        assert all(clips[i][1] == clips[i + 1][0] for i in range(len(clips) - 1))


class TestMissedSpeech:
    def test_finds_speech_whisper_skipped(self):
        words = [Word(10.0, 12.0, "a"), Word(18.0, 20.0, "b")]
        assert T.missed_speech([(10.0, 20.0)], words) == [(12.0, 18.0)]

    def test_short_holes_and_covered_speech_are_fine(self):
        words = [Word(10.0, 12.0, "a"), Word(13.0, 20.0, "b")]
        assert T.missed_speech([(10.0, 20.0)], words) == []
        assert T.missed_speech([(30.0, 33.0)], words) == [(30.0, 33.0)]


class TestMadeUp:
    def test_flags_hallucinations(self):
        assert not T.looks_made_up(seg(66, 68, "姐,他不会在吃村里的人吧?"))
        assert T.looks_made_up(seg(4, 27, "中文字幕由 Amara.org 社群提供"))      # câu rác
        assert T.looks_made_up(seg(2, 3, "Thank you.", ns=0.82, lp=-0.93))     # chỉ có nhạc
        assert T.looks_made_up(seg(162, 181, "不过, 这次的练习是不错的", lp=-1.64))
        assert T.looks_made_up(seg(257, 280, "哼哼哼哼哼哼"))                   # lặp
        assert T.looks_made_up(seg(140, 159, "一二一二一二", cr=2.6))

    def test_keeps_a_confident_line_under_loud_music(self):
        # Hsin's Trail: Whisper chấm "không có lời" 0,74 vì nhạc, nhưng chữ rất chắc.
        assert not T.looks_made_up(seg(92, 108, "Hm? Little Sprout?", ns=0.74, lp=-0.15))


class FakeBatched:
    """Lượt đầu trả ``segments``; các lượt sau (nghe lại) trả ``again``."""

    def __init__(self, segments, again=()):
        self.segments, self.again, self.calls = segments, list(again), []

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        found = self.segments if len(self.calls) == 1 else self.again
        return iter(found), NS(language=kwargs.get("language") or "en", duration=100.0)


class FakeModel(FakeBatched):
    pass


def make(segments, spans, monkeypatch, batched=True, again=()):
    tr = T.Transcriber(device="cpu", compute_type="int8")
    fake = FakeBatched(segments, again)
    tr._model = FakeModel(segments, again)
    tr._batched = fake if batched else None
    monkeypatch.setattr(T, "load_audio", lambda wav: np.zeros(100 * T.SAMPLE_RATE, np.float32))
    monkeypatch.setattr(T, "speech_spans", lambda audio: list(spans))
    monkeypatch.setattr(tr, "detect_language", lambda wav: ("vi", 0.9))
    return tr, (fake if batched else tr._model)


SPANS = [(10.0, 20.0), (40.0, 50.0)]
HEARD = [seg(10, 20, "câu một"), seg(40, 50, "câu hai")]


class TestTranscribe:
    def test_hears_the_whole_audio_in_unstitched_clips(self, tmp_path, monkeypatch):
        tr, fake = make(HEARD, SPANS, monkeypatch)
        tr.transcribe(tmp_path / "a.wav", language="en")
        call = fake.calls[0]
        clips = call["clip_timestamps"]
        assert call["vad_filter"] is False
        assert clips[0]["start"] == 0.0 and clips[-1]["end"] == 100.0
        assert all(c["end"] - c["start"] <= T.CLIP_LONGEST for c in clips)

    def test_keeps_lines_vad_heard_and_filters_the_rest(self, tmp_path, monkeypatch):
        tr, _ = make([
            seg(10, 20, "nằm trong lời VAD nghe thấy", ns=0.9, lp=-1.5),
            seg(25, 28, "Thank you.", ns=0.8, lp=-0.9),        # nhạc, bịa
            seg(30, 33, "câu thật VAD bỏ sót", ns=0.3, lp=-0.3),
            seg(40, 50, "câu hai"),
        ], SPANS, monkeypatch)
        words, lang = tr.transcribe(tmp_path / "a.wav", language="en")
        assert [w.text for w in words] == ["nằm trong lời VAD nghe thấy", "câu thật VAD bỏ sót",
                                           "câu hai"]
        assert lang == "en"

    def test_gap_fill_off_skips_clips_without_speech(self, tmp_path, monkeypatch):
        tr, fake = make([], [(10.0, 20.0)], monkeypatch)
        tr.gap_fill = False
        tr.transcribe(tmp_path / "a.wav", language="en")
        clips = fake.calls[0]["clip_timestamps"]
        assert all(c["start"] < 20.0 and c["end"] > 10.0 for c in clips)

    def test_nothing_to_hear_returns_nothing(self, tmp_path, monkeypatch):
        tr, fake = make([], [], monkeypatch)
        tr.gap_fill = False
        assert tr.transcribe(tmp_path / "a.wav", language="en") == ([], "en")
        assert not fake.calls

    def test_vad_off_cuts_evenly_and_still_runs(self, tmp_path, monkeypatch):
        tr, fake = make([seg(1, 2, "x")], SPANS, monkeypatch)
        tr.vad_filter = False
        monkeypatch.setattr(T, "speech_spans", lambda audio: (_ for _ in ()).throw(AssertionError))
        words, _ = tr.transcribe(tmp_path / "a.wav", language="en")
        assert [c["start"] for c in fake.calls[0]["clip_timestamps"]] == [0.0, 20.0, 40.0, 60.0, 80.0]
        assert [w.text for w in words] == ["x"] and len(fake.calls) == 1

    def test_unknown_language_is_detected_without_the_music(self, tmp_path, monkeypatch):
        tr, fake = make(HEARD, SPANS, monkeypatch)
        _, lang = tr.transcribe(tmp_path / "a.wav", language=None)
        assert fake.calls[0]["language"] == "vi" and lang == "vi"

    def test_sequential_model_gets_flat_clip_list(self, tmp_path, monkeypatch):
        tr, model = make([seg(12, 14, "a")], [], monkeypatch, batched=False)
        tr.vad_filter = False
        tr.transcribe(tmp_path / "a.wav", language="en")
        assert model.calls[0]["clip_timestamps"][:4] == [0.0, 20.0, 20.0, 40.0]

    def test_progress_follows_segments(self, tmp_path, monkeypatch):
        tr, _ = make(HEARD, SPANS, monkeypatch)
        seen = []
        tr.transcribe(tmp_path / "a.wav", language="en", on_progress=seen.append)
        assert seen == [20, 50]

    def test_hears_skipped_speech_again_without_the_prompt(self, tmp_path, monkeypatch):
        # Whisper bỏ qua nửa đầu đoạn 40-50 dù VAD nghe thấy tiếng nói.
        tr, fake = make([seg(10, 20, "câu một"), seg(46, 50, "nửa sau")], SPANS, monkeypatch,
                        again=[seg(40.5, 45.5, "nửa đầu"), seg(47, 49, "trùng nửa sau")])
        words, _ = tr.transcribe(tmp_path / "a.wav", language="zh", initial_prompt="以下是普通话的句子。")
        assert [w.text for w in words] == ["câu một", "nửa đầu", "nửa sau"]
        retry = fake.calls[1]
        assert retry["initial_prompt"] is None and retry["language"] == "zh"
        clip = retry["clip_timestamps"][0]
        assert clip["start"] < 40.0 and 46.0 < clip["end"] < 47.0

    def test_no_second_pass_when_nothing_was_skipped(self, tmp_path, monkeypatch):
        tr, fake = make(HEARD, SPANS, monkeypatch)
        tr.transcribe(tmp_path / "a.wav", language="en")
        assert len(fake.calls) == 1


def test_japanese_line_keeps_its_kanji(monkeypatch):
    from videoocr import pipeline
    from videoocr.config import Settings
    words = [Word(0.0, 1.0, "またすれ違いだよ。"), Word(2.0, 3.0, "天氣很好。")]
    cues = pipeline._build_subtitle(words, "zh", Settings())
    assert [c.text for c in cues] == ["またすれ違いだよ。", "天气很好。"]
