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
