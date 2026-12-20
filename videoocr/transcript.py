"""Bản chép lời thô dạng .txt cho chế độ văn bản.

Phụ đề cắt câu theo bề rộng màn hình (khoảng 42 ký tự một khối), còn văn bản
cần cắt theo câu. Module này nối các khối phụ đề lại rồi ngắt ở dấu kết câu
hoặc ở chỗ người nói ngừng lâu, để mỗi dòng của file .txt là một câu trọn vẹn.

File .txt là bản "đúng như máy nghe được", chưa qua AI. Nó vừa là đầu vào cho
bước biên tập, vừa là bản đối chiếu khi người dùng muốn kiểm tra AI có sửa
quá tay hay không.
"""

from __future__ import annotations

from pathlib import Path

from . import cleaner
from .subtitle import Cue, is_cjk_char, join_display_lines

TXT_ENCODING = "utf-8-sig"   # có BOM để Notepad cũ không đoán nhầm bảng mã

SENTENCE_END = ".!?…。！？"
# Người nói ngừng lâu hơn mức này thì coi như sang câu mới dù chưa có dấu chấm.
PAUSE_BREAK = 1.2
# Dòng dài quá mức này thì ngắt ở chỗ hết khối kế tiếp, kể cả khi chưa hết câu.
# Whisper thỉnh thoảng bỏ dấu câu cả một quãng dài.
MAX_LINE = 400


def _join(left: str, right: str) -> str:
    if not left:
        return right
    if is_cjk_char(left[-1]) and right and is_cjk_char(right[0]):
        return left + right
    return f"{left} {right}"


def cues_to_lines(cues: list[Cue]) -> list[str]:
    """Nối các khối phụ đề thành từng câu, mỗi câu một dòng."""
    lines: list[str] = []
    current = ""
    last_end: float | None = None

    for cue in cues:
        text = " ".join(join_display_lines(cue.text).split())
        if not text:
            continue
        paused = last_end is not None and cue.start - last_end >= PAUSE_BREAK
        if current and paused:
            lines.append(current)
            current = ""
        current = _join(current, text)
        last_end = cue.end
        if current[-1] in SENTENCE_END or len(current) >= MAX_LINE:
            lines.append(current)
            current = ""

    if current:
        lines.append(current)
    return clean_lines(lines)


def clean_lines(lines: list[str]) -> list[str]:
    """Bỏ câu rác và câu lặp ngay sau chính nó, ở cấp độ câu.

    Bộ lọc của phụ đề chạy trên từng khối ngắn, nên câu rác dài như lời kêu gọi
    đăng ký kênh có thể bị cắt ra nhiều khối và lọt qua. Lọc lại ở đây khi nó
    đã nằm trọn trong một dòng.
    """
    kept: list[str] = []
    for line in lines:
        if cleaner.is_junk(line) or cleaner.is_repetitive(line):
            continue
        if kept and cleaner.normalize(kept[-1]) == cleaner.normalize(line):
            continue
        kept.append(line)
    return kept


def render_txt(lines: list[str]) -> str:
    """Nội dung file .txt. Ghi bằng chế độ văn bản nên trên Windows tự thành CRLF."""
    return "\n".join(lines) + "\n"


def read_txt(source: Path) -> list[str]:
    text = source.read_text(encoding=TXT_ENCODING)
    return [line.strip() for line in text.splitlines() if line.strip()]
