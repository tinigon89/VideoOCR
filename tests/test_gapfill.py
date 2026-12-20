"""Nghe lại những quãng dài bộ lọc khoảng lặng (VAD) bỏ qua, và lọc câu bịa."""

from types import SimpleNamespace as NS

from videoocr import transcriber as T
from videoocr.subtitle import Word


def seg(start, end, text, ns=0.05, lp=-0.4, cr=1.0, words=None):
    words = words if words is not None else [NS(start=start, end=end, word=text)]
    return NS(start=start, end=end, text=text, no_speech_prob=ns, avg_logprob=lp,
              compression_ratio=cr, words=words)


class TestHelpers:
    def test_find_gaps(self):
        spans = [(23.5, 30.0), (34.0, 43.0), (81.0, 86.0)]               # 30–34: chỉ 4 s
        assert T.find_gaps(spans, 100.0) == [(0.0, 23.5), (43.0, 81.0), (86.0, 100.0)]
        assert T.find_gaps(spans, 90.0) == [(0.0, 23.5), (43.0, 81.0)]   # 4 s cuối: quá ngắn

    def test_split_clips_keeps_each_clip_short(self):
        clips = T.split_clips([(10.0, 40.0)], 100.0)
        assert clips[0][0] == 10.0 - T.GAP_PAD and clips[-1][1] == 40.0 + T.GAP_PAD
        assert all(b - a <= T.CLIP_MAX for a, b in clips)
        assert all(clips[i][1] == clips[i + 1][0] for i in range(len(clips) - 1))

    def test_keep_segment_drops_hallucinations(self):
        assert T.keep_segment(seg(66, 68, "姐,他不会在吃村里的人吧?"))
        assert not T.keep_segment(seg(4, 27, "中文字幕由 Amara.org 社群提供"))     # câu rác
        assert not T.keep_segment(seg(60, 61, "by bwd6", ns=0.84))              # chỉ có nhạc
        assert not T.keep_segment(seg(162, 181, "不过, 这次的练习是不错的", lp=-1.64))
        assert not T.keep_segment(seg(257, 280, "哼哼哼哼哼哼"))                  # lặp
        assert not T.keep_segment(seg(140, 159, "一二一二一二", cr=2.6))


class FakeModel:
    def __init__(self, segments):
        self.segments = segments
        self.calls = []

    def transcribe(self, path, **kwargs):
        self.calls.append(kwargs)
        return iter(self.segments), NS(language="zh", duration=100.0)


def make(main, gap_segments, batched=False):
    tr = T.Transcriber(device="cpu", compute_type="int8")
    tr._model = FakeModel(main)
    tr._batched = None
    gap_model = FakeModel(gap_segments)
    # Lượt chính đi qua _run, lượt nghe lại gọi thẳng model tuần tự.
    tr._run = lambda wav, language, prompt: (iter(main), NS(language="zh", duration=100.0))
    tr._model = gap_model
    return tr, gap_model


class TestFillGaps:
    MAIN = [seg(23.5, 30.0, "所有人都去市场了"), seg(38.0, 43.0, "好像到了")]

    def test_adds_speech_found_in_gaps_only(self, tmp_path):
        tr, gap_model = make(self.MAIN, [
            seg(66.0, 68.5, "他不会在吃村里的人吧"),
            seg(29.0, 29.8, "trùng với lượt chính"),       # nằm trong vùng đã có chữ
            seg(4.0, 20.0, "中文字幕由 Amara.org 社群提供"),
        ])
        words, _ = tr.transcribe(tmp_path / "a.wav", language="zh")
        texts = [w.text for w in words]
        assert texts == ["所有人都去市场了", "好像到了", "他不会在吃村里的人吧"]
        call = gap_model.calls[0]
        assert call["vad_filter"] is False and call["clip_timestamps"]

    def test_can_be_turned_off(self, tmp_path):
        tr, gap_model = make(self.MAIN, [seg(66.0, 68.5, "他不会在吃村里的人吧")])
        tr.gap_fill = False
        words, _ = tr.transcribe(tmp_path / "a.wav", language="zh")
        assert len(words) == 2 and not gap_model.calls

    def test_no_gaps_no_second_pass(self, tmp_path):
        tr, gap_model = make([seg(0.0, 50.0, "a"), seg(50.0, 99.0, "b")], [])
        tr.transcribe(tmp_path / "a.wav", language="zh")
        assert not gap_model.calls


def test_japanese_line_keeps_its_kanji(monkeypatch):
    from videoocr import pipeline
    from videoocr.config import Settings
    words = [Word(0.0, 1.0, "またすれ違いだよ。"), Word(2.0, 3.0, "天氣很好。")]
    cues = pipeline._build_subtitle(words, "zh", Settings())
    assert [c.text for c in cues] == ["またすれ違いだよ。", "天气很好。"]
