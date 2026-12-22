"""Nhận người nói: cao độ, giới tính, gán người cho câu, file .speakers.json."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from videoocr import speakers
from videoocr.speakers import Speaker, SpeakerMap
from videoocr.subtitle import Cue


def sine(hz, seconds=1.0, rate=16000, amp=0.3):
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def test_pitch_of_sine_waves():
    assert abs(np.median(speakers.pitch_values(sine(120), 16000)) - 120) < 5
    assert abs(np.median(speakers.pitch_values(sine(220), 16000)) - 220) < 8


def test_pitch_ignores_quiet_frames_relative_to_loudness():
    quiet = sine(220, amp=0.01)  # nhỏ hơn ngưỡng cũ 0,02 nhưng vẫn là tiếng nói duy nhất
    assert len(speakers.pitch_values(quiet, 16000)) > 50


def test_pitch_of_silence_is_empty():
    assert speakers.pitch_values(np.zeros(16000, dtype=np.float32), 16000) == []
    assert speakers.pitch_values(np.zeros(10, dtype=np.float32), 16000) == []


def test_gender_thresholds():
    assert speakers.gender_of([120] * 60) == "male"
    assert speakers.gender_of([200] * 60) == "female"
    assert speakers.gender_of([165] * 60) == "unknown"
    assert speakers.gender_of([200] * 49) == "unknown"


def test_assign_by_overlap_then_nearest_then_none():
    cues = [Cue(0, 2, "a"), Cue(2.5, 3, "b"), Cue(10, 11, "c")]
    turns = [(0, 1.5, "SPEAKER_03"), (1.5, 2.2, "SPEAKER_01"), (3.6, 4, "SPEAKER_01")]
    assert speakers.assign(cues, turns) == ["SPEAKER_03", "SPEAKER_01", None]


def test_build_map_names_by_first_appearance_and_votes_on_all_turns():
    rate = 16000
    samples = np.concatenate([sine(210, 2), sine(110, 2), sine(210, 2)])
    cues = [Cue(0.1, 1.9, "x"), Cue(2.1, 3.9, "y"), Cue(4.1, 5.9, "z")]
    turns = [(0, 2, "SPEAKER_07"), (2, 4, "SPEAKER_00"), (4, 6, "SPEAKER_07")]
    smap = speakers.build_map(cues, turns, samples, rate)
    assert smap.cues == ["N1", "N2", "N1"]
    assert smap.speakers["N1"].gender == "female" and smap.speakers["N2"].gender == "male"
    assert smap.speakers["N1"].seconds == 4.0
    assert smap.label_for(1) == "N2 (nam)" and smap.short_for(0) == "N1 nữ"
    assert smap.roster()[0].startswith("N1: nữ, 4 giây")
    assert smap.describe() == "2 người (N1 nữ, N2 nam)"


def test_build_map_keeps_speaker_without_cues_and_handles_no_turns():
    rate = 16000
    samples = np.concatenate([sine(210, 2), sine(110, 2)])
    smap = speakers.build_map([Cue(0.1, 1.9, "x")], [(0, 2, "A"), (2, 4, "B")], samples, rate)
    assert set(smap.speakers) == {"N1", "N2"} and smap.cues == ["N1"]
    empty = speakers.build_map([Cue(0, 1, "x")], [], samples, rate)
    assert empty.speakers == {} and empty.cues == [None]
    assert empty.label_for(0) is None and empty.describe() == "0 người"


# --- File .speakers.json ---

def write_json(path, cues, speaker_list=None, version=1, extra=None):
    data = {"version": version, "generator": "VideoOCR", "model": "x",
            "speakers": speaker_list or {"N1": {"gender": "female", "hz": 230, "seconds": 3.0},
                                         "N2": {"gender": "male", "hz": 110, "seconds": 2.0}},
            "cues": cues}
    data.update(extra or {})
    path.write_text(json.dumps(data), encoding="utf-8")


def test_path_for():
    assert speakers.path_for(Path("a/phim.mp4")) == Path("a/phim.speakers.json")


def test_save_matches_contract(tmp_path):
    cues = [Cue(1.701, 6.9, "a"), Cue(7.3, 8.6, "b")]
    smap = SpeakerMap({"N1": Speaker("female", 235, 73.2)}, ["N1", None])
    path = tmp_path / "phim.speakers.json"
    speakers.save_file(path, smap, cues)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    data = json.loads(raw.decode("utf-8"))
    assert data["version"] == 1 and data["generator"] == "VideoOCR"
    assert data["model"] == "Tinigon/pyannote-diarization-community-1"
    assert data["speakers"] == {"N1": {"gender": "female", "hz": 235, "seconds": 73.2}}
    assert data["cues"] == [{"start": 1.7, "end": 6.9, "speaker": "N1"},
                            {"start": 7.3, "end": 8.6, "speaker": None}]
    assert not list(tmp_path.glob("*.tmp"))


def test_load_roundtrip(tmp_path):
    cues = [Cue(0, 1, "a"), Cue(1.5, 2.5, "b"), Cue(3, 4, "c")]
    smap = SpeakerMap({"N1": Speaker("female", 230, 3.0), "N2": Speaker("unknown", None, 1.0)},
                      ["N1", "N2", None])
    path = tmp_path / "p.speakers.json"
    speakers.save_file(path, smap, cues)
    loaded = speakers.load_file(path, cues)
    assert loaded == smap


def test_load_realigns_edited_file(tmp_path):
    # JSON có 3 câu; .srt bị sửa tay, bỏ câu giữa và lệch mốc 0,1 giây
    path = tmp_path / "p.speakers.json"
    write_json(path, [{"start": 0.0, "end": 2.0, "speaker": "N1"},
                      {"start": 2.5, "end": 4.5, "speaker": "N1"},
                      {"start": 5.0, "end": 6.0, "speaker": "N2"}])
    smap = speakers.load_file(path, [Cue(0.1, 2, "x"), Cue(5.1, 6, "z")])
    assert smap.cues == ["N1", "N2"]


def test_load_same_count_but_shifted_realigns(tmp_path):
    path = tmp_path / "p.speakers.json"
    write_json(path, [{"start": 0.0, "end": 2.0, "speaker": "N1"},
                      {"start": 3.0, "end": 5.0, "speaker": "N2"}])
    # cùng số câu nhưng câu đầu bị dời 3 giây: không được giữ theo số thứ tự
    smap = speakers.load_file(path, [Cue(3.1, 4.9, "x"), Cue(0.1, 1.9, "y")])
    assert smap.cues == ["N2", "N1"]


def test_load_unknown_time_gets_none(tmp_path):
    path = tmp_path / "p.speakers.json"
    write_json(path, [{"start": 0.0, "end": 2.0, "speaker": "N1"}])
    smap = speakers.load_file(path, [Cue(0.5, 1.5, "x"), Cue(10, 11, "y")])
    assert smap.cues == ["N1", None]


def test_load_missing_or_broken_returns_none(tmp_path):
    assert speakers.load_file(tmp_path / "none.speakers.json", [Cue(0, 1, "a")]) is None
    broken = tmp_path / "b.speakers.json"
    broken.write_text("{không phải json", encoding="utf-8")
    assert speakers.load_file(broken, [Cue(0, 1, "a")]) is None
    bad_version = tmp_path / "v.speakers.json"
    write_json(bad_version, [{"start": 0, "end": 1, "speaker": "N1"}], version="x")
    assert speakers.load_file(bad_version, [Cue(0, 1, "a")]) is None


def test_load_newer_version_keeps_known_fields(tmp_path):
    path = tmp_path / "p.speakers.json"
    write_json(path, [{"start": 0, "end": 1, "speaker": "N1", "emotion": "vui"}],
               speaker_list={"N1": {"gender": "female", "hz": 230, "seconds": 1.0, "age": 20}},
               version=2, extra={"new_field": [1, 2]})
    smap = speakers.load_file(path, [Cue(0, 1, "a")])
    assert smap.cues == ["N1"] and smap.speakers["N1"] == Speaker("female", 230, 1.0)


def test_load_odd_gender_becomes_unknown_and_unknown_speaker_dropped(tmp_path):
    path = tmp_path / "p.speakers.json"
    write_json(path, [{"start": 0, "end": 1, "speaker": "N1"}, {"start": 1, "end": 2, "speaker": "N9"}],
               speaker_list={"N1": {"gender": "nữ", "hz": 230, "seconds": 1.0}})
    smap = speakers.load_file(path, [Cue(0, 1, "a"), Cue(1, 2, "b")])
    assert smap.speakers["N1"].gender == "unknown" and smap.cues == ["N1", None]


def test_preview_labels(tmp_path):
    video = tmp_path / "phim.mp4"
    cues = [Cue(0, 1, "a"), Cue(1.5, 2.5, "b")]
    assert speakers.preview_labels(video, cues) is None
    smap = SpeakerMap({"N1": Speaker("female", 230, 1.0)}, ["N1", None])
    speakers.save_file(speakers.path_for(video), smap, cues)
    assert speakers.preview_labels(video, cues) == ["N1 nữ", None]


# --- Diarizer (bọc pyannote) ---

def write_wav(path, samples, rate=16000):
    import wave
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)


def test_available_false_without_pyannote(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda n, *a: None if n == "pyannote.audio" else real(n, *a))
    assert speakers.available() is False


def test_read_wav_roundtrip(tmp_path):
    write_wav(tmp_path / "a.wav", sine(200, 0.5))
    samples, rate = speakers.read_wav(tmp_path / "a.wav")
    assert rate == 16000 and samples.dtype == np.float32
    assert len(samples) == 8000 and 0.28 < np.abs(samples).max() <= 0.31


def test_detect_without_library_raises_speaker_error(monkeypatch, tmp_path):
    monkeypatch.setattr(speakers, "available", lambda: False)
    with pytest.raises(speakers.SpeakerError, match="setup_gpu.bat"):
        speakers.Diarizer(tmp_path).load()


def test_oom_becomes_speaker_error(tmp_path):
    torch = pytest.importorskip("torch")
    write_wav(tmp_path / "a.wav", sine(200, 1.0))
    diarizer = speakers.Diarizer(tmp_path)

    def boom(_):
        raise torch.cuda.OutOfMemoryError("CUDA out of memory")

    diarizer._pipeline = boom
    with pytest.raises(speakers.SpeakerError, match="Hết VRAM"):
        diarizer.detect(tmp_path / "a.wav", [Cue(0, 1, "a")])


def test_pipeline_error_becomes_speaker_error(tmp_path):
    pytest.importorskip("torch")
    write_wav(tmp_path / "a.wav", sine(200, 1.0))
    diarizer = speakers.Diarizer(tmp_path)

    def boom(_):
        raise ValueError("hỏng")

    diarizer._pipeline = boom
    with pytest.raises(speakers.SpeakerError, match="hỏng"):
        diarizer.detect(tmp_path / "a.wav", [Cue(0, 1, "a")])


def test_detect_uses_pipeline_output(tmp_path):
    pytest.importorskip("torch")
    write_wav(tmp_path / "a.wav", np.concatenate([sine(210, 2), sine(110, 2)]))
    seen = {}

    class Segment:
        def __init__(self, start, end):
            self.start, self.end = start, end

    class Annotation:
        def itertracks(self, yield_label=False):
            yield Segment(0, 2), "A", "SPEAKER_05"
            yield Segment(2, 4), "B", "SPEAKER_02"

    class Output:
        speaker_diarization = Annotation()

    def pipe(inp):
        seen["shape"] = tuple(inp["waveform"].shape)
        seen["rate"] = inp["sample_rate"]
        return Output()

    diarizer = speakers.Diarizer(tmp_path)
    diarizer._pipeline = pipe
    smap = diarizer.detect(tmp_path / "a.wav", [Cue(0.2, 1.8, "a"), Cue(2.2, 3.8, "b")])
    assert seen == {"shape": (1, 64000), "rate": 16000}
    assert smap.cues == ["N1", "N2"]
    assert smap.speakers["N1"].gender == "female" and smap.speakers["N2"].gender == "male"


VOICE_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SelectVoice($args[0])
$s.SetOutputToWaveFile($args[1], $fmt)
$s.Speak($args[2])
$s.Dispose()
"""

LINES = [
    ("Microsoft David Desktop", "I have been waiting for you all morning, where were you hiding?"),
    ("Microsoft Zira Desktop", "I was at the market buying bread and fresh fruit for our dinner tonight."),
    ("Microsoft David Desktop", "You should have told me before leaving, I was getting very worried."),
    ("Microsoft Zira Desktop", "I am sorry, next time I will leave a note on the kitchen table for you."),
]


@pytest.mark.real_speakers
def test_real_male_female_dialogue(tmp_path):
    import shutil
    import subprocess
    from videoocr.config import default_model_dir

    if not speakers.available():
        pytest.skip("chưa cài pyannote")
    models = default_model_dir() / speakers.MODEL_FOLDER
    if not (models / "config.yaml").exists():
        pytest.skip("chưa tải model nhận người nói")
    shell = shutil.which("powershell")
    if shell is None:
        pytest.skip("không có PowerShell")
    script = tmp_path / "say.ps1"
    script.write_text(VOICE_SCRIPT, encoding="utf-8")
    parts, cues, t = [], [], 0.0
    gap = np.zeros(8000, dtype=np.float32)
    for i, (voice, text) in enumerate(LINES):
        out = tmp_path / f"{i}.wav"
        done = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(script), voice, str(out), text], capture_output=True)
        if done.returncode != 0 or not out.exists():
            pytest.skip(f"thiếu giọng {voice}")
        samples, rate = speakers.read_wav(out)
        cues.append(Cue(t, t + len(samples) / rate, text))
        parts += [samples, gap]
        t += (len(samples) + len(gap)) / rate
    wav = tmp_path / "dialogue.wav"
    write_wav(wav, np.concatenate(parts))

    diarizer = speakers.Diarizer(models)
    try:
        smap = diarizer.detect(wav, cues)
    finally:
        diarizer.unload()
    genders = [smap.speakers[s].gender for s in smap.cues]
    assert genders == ["male", "female", "male", "female"]
    assert smap.cues[0] == smap.cues[2] and smap.cues[1] == smap.cues[3] != smap.cues[0]


# --- Sửa sau khi soát ---

def test_detect_empties_cuda_cache_even_after_oom(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    write_wav(tmp_path / "a.wav", sine(200, 1.0))
    emptied = []
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: emptied.append(1))
    diarizer = speakers.Diarizer(tmp_path)

    def boom(_):
        raise torch.cuda.OutOfMemoryError("CUDA out of memory")

    diarizer._pipeline = boom
    with pytest.raises(speakers.SpeakerError):
        diarizer.detect(tmp_path / "a.wav", [Cue(0, 1, "a")])
    assert emptied


def test_save_failure_leaves_no_tmp_file(tmp_path, monkeypatch):
    smap = SpeakerMap({"N1": Speaker("female", 230, 1.0)}, ["N1"])

    def broken(src, dst):
        raise PermissionError("đang bị khoá")

    monkeypatch.setattr(speakers.os, "replace", broken)
    with pytest.raises(PermissionError):
        speakers.save_file(tmp_path / "p.speakers.json", smap, [Cue(0, 1, "a")])
    assert list(tmp_path.iterdir()) == []


def test_broken_model_folder_is_downloaded_again(tmp_path, monkeypatch):
    import sys
    import types
    import huggingface_hub
    pytest.importorskip("torch")
    (tmp_path / "config.yaml").write_text("dở dang", encoding="utf-8")
    monkeypatch.setattr(speakers, "available", lambda: True)
    downloads = []
    monkeypatch.setattr(huggingface_hub, "snapshot_download",
                        lambda repo, local_dir, token: downloads.append((repo, token)))
    attempts = []

    class FakePipeline:
        @staticmethod
        def from_pretrained(path):
            attempts.append(path)
            if len(attempts) == 1:
                raise FileNotFoundError("thiếu segmentation/pytorch_model.bin")
            return types.SimpleNamespace(to=lambda device: None)

    monkeypatch.setitem(sys.modules, "pyannote.audio", types.SimpleNamespace(Pipeline=FakePipeline))
    diarizer = speakers.Diarizer(tmp_path)
    diarizer.load()
    assert diarizer.loaded and len(attempts) == 2
    assert downloads == [(speakers.MODEL_REPO, False)]


def _brute_realign(saved, cues):
    result = []
    for cue in cues:
        best, best_shared = None, 0.0
        for start, end, name in saved:
            shared = max(0.0, min(cue.end, end) - max(cue.start, start))
            if shared > best_shared:
                best, best_shared = name, shared
        result.append(best)
    return result


def test_realign_matches_brute_force_on_messy_data():
    import random
    rng = random.Random(7)
    saved, t = [], 0.0
    for i in range(400):
        length = rng.uniform(0.3, 6)
        saved.append((round(t, 2), round(t + length, 2), f"N{rng.randint(1, 5)}"))
        t += rng.uniform(-1.0, 4)          # có cả câu chồng lên nhau
        t = max(t, 0)
    saved.sort(key=lambda s: s[0])
    cues = [Cue(s + rng.uniform(-0.8, 0.8), e + rng.uniform(-0.8, 0.8), "") for s, e, _ in saved]
    rng.shuffle(cues)
    cues = cues[:300] + [Cue(99999, 100000, "")]
    assert speakers._realign(saved, cues) == _brute_realign(saved, cues)


def test_realign_is_fast_for_long_edited_films():
    import time
    saved = [(i * 3.0, i * 3.0 + 2.5, f"N{i % 4 + 1}") for i in range(6000)]
    cues = [Cue(i * 3.0 + 0.1, i * 3.0 + 2.4, "") for i in range(0, 6000, 2)]  # bỏ nửa số câu
    started = time.perf_counter()
    labels = speakers._realign(saved, cues)
    assert time.perf_counter() - started < 0.5
    assert labels[:3] == ["N1", "N3", "N1"]


def test_save_writes_null_hz_when_pitch_unknown(tmp_path):
    # Hợp đồng v1: hz là số nguyên hoặc null; trình phát phải chấp nhận null.
    smap = SpeakerMap({"N1": Speaker("unknown", None, 0.4)}, ["N1"])
    speakers.save_file(tmp_path / "p.speakers.json", smap, [Cue(0, 1, "a")])
    data = json.loads((tmp_path / "p.speakers.json").read_text(encoding="utf-8"))
    assert data["speakers"]["N1"] == {"gender": "unknown", "hz": None, "seconds": 0.4}


# --- Người nghe: người khác nói ngay trước hoặc ngay sau ---

def people(**genders):
    return {name: Speaker(g, None, 10.0) for name, g in genders.items()}


def line(start, end):
    return Cue(start, end, "x")


def test_listener_alternates_in_a_dialogue():
    cues = [line(0, 2), line(2.3, 4), line(4.5, 6), line(6.2, 8)]
    got = speakers.addressees(cues, ["N1", "N2", "N1", "N2"], people(N1="female", N2="male"))
    assert got == ["N2", "N1", "N2", "N1"]


def test_listener_skips_lines_by_the_same_speaker():
    cues = [line(0, 2), line(2.2, 4), line(4.3, 6)]
    got = speakers.addressees(cues, ["N1", "N1", "N2"], people(N1="female", N2="male"))
    assert got == ["N2", "N2", "N1"]


def test_monologue_has_no_listener():
    cues = [line(0, 2), line(2.5, 4)]
    assert speakers.addressees(cues, ["N1", "N1"], people(N1="female")) == [None, None]


def test_reply_too_far_away_is_not_a_listener():
    cues = [line(0, 2), line(30, 32)]
    got = speakers.addressees(cues, ["N1", "N2"], people(N1="female", N2="male"))
    assert got == [None, None]


def test_unlabelled_line_has_no_listener_and_does_not_count():
    cues = [line(0, 2), line(2.2, 3), line(3.2, 5)]
    got = speakers.addressees(cues, ["N1", None, "N2"], people(N1="female", N2="male"))
    assert got == ["N2", None, "N1"]


def test_three_people_with_different_genders_is_unsure():
    cues = [line(0, 2), line(2.2, 4), line(4.2, 6)]
    got = speakers.addressees(cues, ["N2", "N1", "N3"],
                              people(N1="female", N2="male", N3="female"))
    assert got[1] is None


def test_three_people_same_gender_picks_the_previous_speaker():
    cues = [line(0, 2), line(2.2, 4), line(4.2, 6)]
    got = speakers.addressees(cues, ["N2", "N1", "N3"],
                              people(N1="female", N2="male", N3="male"))
    assert got[1] == "N2"


def test_listener_label_and_builders_fill_listeners(tmp_path):
    rate = 16000
    samples = np.concatenate([sine(210, 2), sine(110, 2)])
    cues = [Cue(0.1, 1.9, "x"), Cue(2.1, 3.9, "y")]
    smap = speakers.build_map(cues, [(0, 2, "A"), (2, 4, "B")], samples, rate)
    assert smap.listener_label(0) == "N2 (nam)" and smap.listener_label(1) == "N1 (nữ)"
    speakers.save_file(tmp_path / "p.speakers.json", smap, cues)
    loaded = speakers.load_file(tmp_path / "p.speakers.json", cues)
    assert loaded.listener_label(0) == "N2 (nam)"
    assert SpeakerMap({"N1": Speaker("female", 1, 1.0)}, ["N1"]).listener_label(0) is None
