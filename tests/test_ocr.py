"""Đọc phụ đề in trên hình: lọc dòng, ghép dòng, gộp khung thành khối phụ đề."""

from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from videoocr import ocr
from videoocr.region_picker import fit, to_region


class TestKeepLine:
    def test_chinese_keeps_subtitle_drops_translations_and_noise(self):
        assert ocr.keep_line("吉米，大家都去赶集了", 1.0, "zh")
        assert not ocr.keep_line("Jimmy, todo mundo foi pra feira", 0.99, "zh")
        assert not ocr.keep_line("えっ？本当にいないの？", 0.98, "zh")      # dòng tiếng Nhật kèm theo
        assert not ocr.keep_line("0:0", 0.9, "zh")
        assert not ocr.keep_line("好像到了", 0.5, "zh")                      # đọc không chắc

    def test_single_character_needs_high_confidence(self):
        assert ocr.keep_line("啊", 1.0, "zh")
        assert not ocr.keep_line("鑫", 0.81, "zh")

    def test_other_languages(self):
        assert ocr.keep_line("またすれ違いだよ", 1.0, "ja")
        assert ocr.keep_line("Cuida bem da casa!", 0.99, "en")
        assert not ocr.keep_line("看好家！", 0.99, "en")
        assert ocr.keep_line("안녕하세요", 0.95, "ko")
        assert ocr.keep_line("Jimmy!", 0.95, None)


class TestCompose:
    def test_same_row_joined_left_to_right_without_space(self):
        lines = [("大家都去赶集了", (300, 100, 600, 160)), ("吉米，", (200, 102, 290, 158))]
        assert ocr.compose(lines) == "吉米，大家都去赶集了"

    def test_rows_top_to_bottom(self):
        lines = [("这一定是个误会", (100, 160, 500, 220)), ("拜托了，", (100, 90, 300, 150))]
        assert ocr.compose(lines) == "拜托了，这一定是个误会"

    def test_latin_rows_get_a_space(self):
        lines = [("Por favor,", (0, 0, 100, 30)), ("deve ser", (0, 40, 100, 70))]
        assert ocr.compose(lines) == "Por favor, deve ser"

    def test_leading_punctuation_and_dash(self):
        assert ocr.compose([("？怎么一个人也没有？", (0, 0, 9, 9))]) == "怎么一个人也没有？"
        assert ocr.compose([("隆前辈一一！", (0, 0, 9, 9))]) == "隆前辈——！"
        assert ocr.compose([("一一检查", (0, 0, 9, 9))]) == "一一检查"


class TestBuildCues:
    def test_merges_jittery_reads_and_picks_most_common(self):
        samples = [(0.0, ""), (0.5, "吉米，大家都去赶集了"), (1.0, "大家都去赶集了吉米"),
                   (1.5, "吉米，大家都去赶集了"), (2.0, "桌上有水果，可以吃"),
                   (2.5, "桌上有水果，可以吃"), (3.0, "")]
        cues = ocr.build_cues(samples, 0.5)
        assert [(c.start, c.end, c.text) for c in cues] == [
            (0.5, 2.0, "吉米，大家都去赶集了"), (2.0, 3.0, "桌上有水果，可以吃")]

    def test_partial_read_joins_full_line(self):
        cues = ocr.build_cues([(0.0, "姐，好像到"), (0.5, "姐，好像到了"), (1.0, "姐，好像到了")], 0.5)
        assert len(cues) == 1 and cues[0].text == "姐，好像到了"

    def test_one_frame_flash_is_dropped(self):
        assert ocr.build_cues([(0.0, "三"), (0.5, ""), (1.0, "心"), (1.5, "")], 0.5) == []

    def test_bridges_a_single_missed_frame(self):
        samples = [(0.0, "你在吗"), (0.5, ""), (1.0, "你在吗"), (1.5, ""), (2.0, "")]
        cues = ocr.build_cues(samples, 0.5)
        assert [(c.start, c.end) for c in cues] == [(0.0, 1.5)]


def test_drop_odd_heights_removes_background_signs():
    sub = ("真的不在吗？", (0, 96, 400, 168))
    frames = [[sub], [sub, ("威林", (900, 0, 1100, 235))], [("又错过了啦", (0, 98, 300, 166))]]
    kept = ocr.drop_odd_heights(frames)
    assert [[text for text, _ in lines] for lines in kept] == [
        ["真的不在吗？"], ["真的不在吗？"], ["又错过了啦"]]


class TestRegion:
    def test_crop_is_even_and_inside_the_frame(self):
        x, y, w, h = ocr.Region(0.05, 0.75, 0.9, 0.22).crop(3840, 2160)
        assert all(v % 2 == 0 for v in (x, y, w, h))
        assert x + w <= 3840 and y + h <= 2160

    def test_from_list_repairs_bad_values(self):
        assert ocr.Region.from_list("rác") == ocr.Region()
        region = ocr.Region.from_list([0.9, 0.9, 0.5, 0.5])
        assert region.x + region.w <= 1.0 and region.y + region.h <= 1.0

    def test_picker_maps_drag_to_fractions(self):
        assert fit(3840, 2160) == (880, 494)
        assert fit(1080, 1920)[1] == 500                 # video dọc vừa theo chiều cao
        region = to_region(800, 450, 80, 370, 880, 494)  # kéo ngược tay vẫn đúng
        assert region.x == pytest.approx(80 / 880, abs=1e-3)
        assert region.h == pytest.approx(80 / 494, abs=1e-3)


class FakePopen:
    def __init__(self, data):
        self.stdout = __import__("io").BytesIO(data)
        self.stderr = __import__("io").BytesIO(b"")
        self.returncode = 0

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self):
        return 0


def test_frames_crops_with_ffmpeg_and_counts_time(monkeypatch):
    captured = {}
    monkeypatch.setattr(ocr, "probe_size", lambda video: (3840, 2160, 2.0))
    monkeypatch.setattr(ocr.audio, "find_ffmpeg", lambda: "ffmpeg")

    def popen(command, **kwargs):
        captured["vf"] = command[command.index("-vf") + 1]
        width, height = (int(v) for v in captured["vf"].rsplit("scale=", 1)[1].split(":"))
        return FakePopen(bytes(width * height * 3 * 3))

    monkeypatch.setattr(ocr.subprocess, "Popen", popen)
    got = list(ocr.frames(Path("a.mp4"), ocr.Region(), fps=2.0))
    assert [t for t, _ in got] == [0.0, 0.5, 1.0]
    assert captured["vf"].startswith("fps=2.0,crop=")
    # 4K được thu về cỡ 1080p trước khi đọc chữ.
    assert got[0][1].shape == (236, 1728, 3)


def test_reader_filters_lines_from_engine(monkeypatch):
    reader = ocr.SubtitleReader("zh")
    result = NS(txts=("吉米，", "大家都去赶集了", "Jimmy, todo mundo"),
                scores=(0.99, 1.0, 0.99),
                boxes=[[(200, 100), (290, 100), (290, 160), (200, 160)],
                       [(300, 100), (600, 100), (600, 160), (300, 160)],
                       [(150, 170), (650, 170), (650, 230), (150, 230)]])
    reader._engine = lambda image: result
    assert reader.read_image(np.zeros((10, 10, 3), np.uint8)) == "吉米，大家都去赶集了"


def test_missing_rapidocr_says_how_to_install(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: False)
    with pytest.raises(ocr.OCRError, match="setup.bat"):
        ocr.SubtitleReader("zh").load()
