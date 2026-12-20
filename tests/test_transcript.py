"""Nối khối phụ đề thành từng câu cho file .txt."""

from videoocr.subtitle import Cue
from videoocr.transcript import cues_to_lines, read_txt, render_txt


def cue(start, end, text):
    return Cue(start, end, text)


class TestCuesToLines:
    def test_joins_cues_until_sentence_end(self):
        cues = [cue(0, 1, "Tiền của đàn ông"), cue(1, 2, "đều dùng để nuôi phụ nữ."),
                cue(2, 3, "Tiền của phụ nữ"), cue(3, 4, "chảy vào túi ông chủ.")]
        assert cues_to_lines(cues) == [
            "Tiền của đàn ông đều dùng để nuôi phụ nữ.",
            "Tiền của phụ nữ chảy vào túi ông chủ.",
        ]

    def test_long_pause_starts_a_new_line(self):
        cues = [cue(0, 1, "không có dấu chấm"), cue(5, 6, "câu mới sau khoảng lặng")]
        assert cues_to_lines(cues) == ["không có dấu chấm", "câu mới sau khoảng lặng"]

    def test_two_line_cue_is_flattened(self):
        assert cues_to_lines([cue(0, 1, "dòng một\ndòng hai.")]) == ["dòng một dòng hai."]

    def test_chinese_joins_without_spaces(self):
        assert cues_to_lines([cue(0, 1, "今天"), cue(1, 2, "天气很好。")]) == ["今天天气很好。"]

    def test_runaway_line_is_cut(self):
        cues = [cue(i, i + 1, "chữ " * 30) for i in range(10)]
        assert all(len(line) <= 400 + 150 for line in cues_to_lines(cues))

    def test_subscribe_junk_is_dropped(self):
        cues = [cue(0, 1, "Câu thật."),
                cue(1, 2, "Hãy subscribe cho kênh Ghiền Mì Gõ"),
                cue(2, 3, "Để không bỏ lỡ những video hấp dẫn."),
                cue(3, 4, "Câu thật nữa.")]
        assert cues_to_lines(cues) == ["Câu thật.", "Câu thật nữa."]

    def test_repeated_sentence_is_dropped(self):
        cues = [cue(0, 1, "Lặp lại."), cue(1, 2, "Lặp lại."), cue(2, 3, "Khác.")]
        assert cues_to_lines(cues) == ["Lặp lại.", "Khác."]


def test_txt_round_trip(tmp_path):
    target = tmp_path / "phim.txt"
    target.write_text(render_txt(["Một.", "Hai."]), encoding="utf-8-sig")
    assert read_txt(target) == ["Một.", "Hai."]
