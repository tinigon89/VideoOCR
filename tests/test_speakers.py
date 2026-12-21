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
