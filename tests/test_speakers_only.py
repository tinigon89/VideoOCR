"""Chỉ nhận người nói: lấy phụ đề có sẵn (.srt, .stt, track nhúng), không Whisper, không dịch."""

import json
import shutil
import subprocess
import threading

import pytest

from videoocr import audio, pipeline
from videoocr.config import Settings
from videoocr.speakers import Speaker, SpeakerError, SpeakerMap

SRT = "1\n00:00:01,000 --> 00:00:02,000\nXin chào\n\n2\n00:00:03,000 --> 00:00:04,500\nChào bạn\n"
ONE = "1\n00:00:07,000 --> 00:00:08,000\nHello\n"


class FakeDiarizer:
    instances = []
    fail = ""

    def __init__(self, model_dir, log=None):
        self.device = "cuda"
        self.loaded = False
        self.cues = []
        FakeDiarizer.instances.append(self)

    def load(self):
        self.loaded = True

    def detect(self, wav, cues):
        if FakeDiarizer.fail and FakeDiarizer.fail in wav.read_text():
            raise SpeakerError("Hết VRAM khi tách người nói.")
        self.cues.append(cues)
        return SpeakerMap({"N1": Speaker("female", 220, 1.8)}, ["N1"] * len(cues))

    def unload(self):
        self.loaded = False


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "phim.mp4").write_bytes(b"x")
    return tmp_path


@pytest.fixture
def diar(monkeypatch):
    """pyannote, ffmpeg và ffprobe giả. ``tracks``: các track phụ đề nhúng của mọi video."""
    FakeDiarizer.instances = []
    FakeDiarizer.fail = ""
    FakeDiarizer.tracks = []
    FakeDiarizer.extracted = []

    def extract_audio(video, out):
        out.write_text(video.name)
        return out

    def extract_subtitle(video, track, out):
        FakeDiarizer.extracted.append(track.place)
        out.write_text(ONE, encoding="utf-8")
        return out

    def forbidden(*args, **kwargs):
        raise AssertionError("không được nạp Whisper hay AI dịch")

    monkeypatch.setattr(pipeline.speakers_mod, "available", lambda: True)
    monkeypatch.setattr(pipeline.speakers_mod, "Diarizer", FakeDiarizer)
    monkeypatch.setattr(pipeline.audio_mod, "extract_audio", extract_audio)
    monkeypatch.setattr(pipeline.audio_mod, "subtitle_tracks", lambda video: FakeDiarizer.tracks)
    monkeypatch.setattr(pipeline.audio_mod, "extract_subtitle", extract_subtitle)
    monkeypatch.setattr(pipeline, "Transcriber", forbidden)
    monkeypatch.setattr(pipeline, "_make_translator", forbidden)
    return FakeDiarizer


def run(folder, events=None, cancel=None, videos=None, **overrides):
    settings = Settings(input_dir=str(folder), **overrides)
    emit = events.append if events is not None else (lambda _e: None)
    return pipeline.label_speakers(settings, emit, cancel, videos)


def saved(path):
    return json.loads(path.read_text(encoding="utf-8"))


def track(place, language=None, codec="subrip", forced=False):
    return audio.SubtitleTrack(place, language, codec, forced)


def test_srt_gives_speaker_file_and_is_left_alone(diar, folder):
    (folder / "phim.srt").write_text(SRT, encoding="utf-8")
    before = (folder / "phim.srt").read_bytes()
    summary = run(folder)
    data = saved(folder / "phim.speakers.json")
    assert [c["start"] for c in data["cues"]] == [1.0, 3.0]
    assert "track" not in data
    assert (folder / "phim.srt").read_bytes() == before
    assert sorted(p.name for p in folder.iterdir()) == ["phim.mp4", "phim.speakers.json", "phim.srt"]
    assert [v.name for v in summary.done] == ["phim.mp4"]
    assert not diar.instances[0].loaded          # trả pyannote khỏi card khi xong


def test_srt_wins_over_stt_and_embedded(diar, folder):
    (folder / "phim.srt").write_text(SRT, encoding="utf-8")
    (folder / "phim.stt").write_text(ONE, encoding="utf-8")
    diar.tracks = [track(1, "vie")]
    run(folder)
    assert len(saved(folder / "phim.speakers.json")["cues"]) == 2
    assert diar.extracted == []


def test_language_tagged_srt_prefers_vietnamese(diar, folder):
    (folder / "phim.en.srt").write_text(ONE, encoding="utf-8")
    (folder / "phim.vi.srt").write_text(SRT, encoding="utf-8")
    (folder / "phim.2.srt").write_text(ONE, encoding="utf-8")
    run(folder)
    assert len(saved(folder / "phim.speakers.json")["cues"]) == 2


def test_name_that_only_starts_alike_is_not_its_subtitle(diar, folder):
    (folder / "phim.2.srt").write_text(SRT, encoding="utf-8")
    (folder / "phim khac.srt").write_text(SRT, encoding="utf-8")
    run(folder)
    assert not (folder / "phim.speakers.json").exists()


def test_stt_when_no_srt(diar, folder):
    (folder / "phim.stt").write_text(ONE, encoding="utf-8-sig")
    run(folder)
    assert len(saved(folder / "phim.speakers.json")["cues"]) == 1
    assert (folder / "phim.stt").exists()


@pytest.mark.parametrize("encoding", ["utf-16", "cp1258", "gb18030"])
def test_srt_in_another_encoding(diar, folder, encoding):
    text = SRT.replace("Xin chào", "你好" if encoding == "gb18030" else "Xin chao").replace("à", "a")
    (folder / "phim.srt").write_bytes(text.replace("ạ", "a").encode(encoding))
    run(folder)
    assert len(saved(folder / "phim.speakers.json")["cues"]) == 2


def test_embedded_track_is_named_for_mc3d(diar, folder):
    """MC3D chỉ nhận file của track nhúng theo tên .track<k>.<ngôn ngữ> và trường track."""
    diar.tracks = [track(1, "eng", "hdmv_pgs_subtitle"), track(2, "eng"), track(3, "vie", "ass")]
    run(folder)
    assert diar.extracted == [3]
    data = saved(folder / "phim.track3.vie.speakers.json")
    assert data["track"] == {"index": 3, "language": "vie", "codec": "ass"}
    assert data["cues"][0]["start"] == 7.0
    assert not (folder / "phim.speakers.json").exists()


def test_embedded_first_full_text_track_when_no_vietnamese(diar, folder):
    diar.tracks = [track(1, "eng", forced=True), track(2, None), track(3, "eng")]
    run(folder)
    assert saved(folder / "phim.track2.speakers.json")["track"]["language"] is None


def test_picture_subtitles_only_is_reported_not_failed(diar, folder):
    diar.tracks = [track(1, "vie", "hdmv_pgs_subtitle")]
    events = []
    summary = run(folder, events)
    assert summary.skipped and not summary.failed and not diar.instances
    assert any(e.level == "warn" and "phim.mp4" in e.message for e in events)
    assert events[-1].kind == "finished"


def test_existing_file_kept_unless_overwrite(diar, folder):
    (folder / "phim.srt").write_text(SRT, encoding="utf-8")
    (folder / "phim.speakers.json").write_text('{"giu": 1}', encoding="utf-8")
    summary = run(folder)
    assert saved(folder / "phim.speakers.json") == {"giu": 1}
    assert len(summary.skipped) == 1 and not diar.instances
    run(folder, overwrite=True)
    assert saved(folder / "phim.speakers.json")["version"] == 1


def test_existing_embedded_file_kept(diar, folder):
    diar.tracks = [track(1, "vie")]
    (folder / "phim.track1.vie.speakers.json").write_text('{"giu": 1}', encoding="utf-8")
    assert len(run(folder).skipped) == 1 and not diar.extracted


def test_works_with_both_speaker_boxes_off(diar, folder):
    """Bấm nút này là đã nói rõ muốn có file, dù hai ô ở trang nhận dạng đang tắt."""
    (folder / "phim.srt").write_text(SRT, encoding="utf-8")
    run(folder, speaker_detection=False, speaker_export=False)
    assert (folder / "phim.speakers.json").exists()


def test_one_failure_does_not_stop_the_rest(diar, folder):
    (folder / "phim2.mp4").write_bytes(b"x")
    for name in ("phim", "phim2"):
        (folder / f"{name}.srt").write_text(SRT, encoding="utf-8")
    diar.fail = "phim.mp4"
    events = []
    summary = run(folder, events)
    assert [v.name for v, _ in summary.failed] == ["phim.mp4"]
    assert "VRAM" in summary.failed[0][1]
    assert [v.name for v in summary.done] == ["phim2.mp4"]
    done = [e for e in events if e.kind == "file_done"]
    assert sorted(e.level for e in done) == ["error", "success"]
    assert all(e.stage == "speakers" for e in done)


def test_empty_subtitle_fails_clearly(diar, folder):
    (folder / "phim.srt").write_text("không có mốc giờ nào", encoding="utf-8")
    summary = run(folder)
    assert "không có câu nào" in summary.failed[0][1]
    assert not (folder / "phim.speakers.json").exists()


def test_not_installed(diar, folder, monkeypatch):
    monkeypatch.setattr(pipeline.speakers_mod, "available", lambda: False)
    (folder / "phim.srt").write_text(SRT, encoding="utf-8")
    events = []
    run(folder, events)
    assert events[-1].kind == "finished" and events[-1].level == "error"


def test_cancel_between_videos(diar, folder):
    (folder / "phim2.mp4").write_bytes(b"x")
    for name in ("phim", "phim2"):
        (folder / f"{name}.srt").write_text(SRT, encoding="utf-8")
    cancel, events = threading.Event(), []

    def emit(event):
        events.append(event)
        if event.kind == "file_done":
            cancel.set()

    summary = pipeline.label_speakers(Settings(input_dir=str(folder)), emit, cancel)
    assert summary.cancelled and len(summary.done) == 1
    assert len(list(folder.glob("*.speakers.json"))) == 1


def test_only_chosen_videos(diar, folder):
    (folder / "phim2.mp4").write_bytes(b"x")
    for name in ("phim", "phim2"):
        (folder / f"{name}.srt").write_text(SRT, encoding="utf-8")
    run(folder, videos=[folder / "phim2.mp4"])
    assert not (folder / "phim.speakers.json").exists()
    assert (folder / "phim2.speakers.json").exists()


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="cần ffmpeg")
def test_real_ffmpeg_reads_embedded_tracks(tmp_path):
    (tmp_path / "en.srt").write_text(ONE, encoding="utf-8")
    (tmp_path / "vi.srt").write_text(SRT, encoding="utf-8")
    video = tmp_path / "phim [1080p].mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
         "-i", str(tmp_path / "en.srt"), "-i", str(tmp_path / "vi.srt"), "-t", "10",
         "-map", "0:a", "-map", "1", "-map", "2", "-c:s:0", "ass", "-c:s:1", "srt",
         "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=vie",
         "-disposition:s:0", "forced", str(video)], check=True, stdin=subprocess.DEVNULL)
    tracks = audio.subtitle_tracks(video)
    assert tracks == [track(1, "eng", "ass", True), track(2, "vie", "subrip")]
    out = audio.extract_subtitle(video, tracks[1], tmp_path / "ra.srt")
    from videoocr.subtitle import parse_srt
    times = [t for c in parse_srt(out.read_text(encoding="utf-8")) for t in (c.start, c.end)]
    # track âm thanh giả bắt đầu ở -16 ms, ffmpeg dời mọi track theo
    assert times == pytest.approx([1.0, 2.0, 3.0, 4.5], abs=0.05)
