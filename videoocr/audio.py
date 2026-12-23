"""Tách audio khỏi video bằng ffmpeg."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Whisper làm việc ở 16kHz mono, tách sẵn đúng định dạng đó cho nhẹ.
SAMPLE_RATE = 16000

_APP_ROOT = Path(__file__).resolve().parent.parent
_BUNDLED_BIN = _APP_ROOT / "bin"

# Trên Windows, đừng để cửa sổ console đen nháy lên mỗi lần gọi ffmpeg.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class FFmpegNotFound(RuntimeError):
    pass


class AudioExtractionError(RuntimeError):
    pass


def _find_tool(name: str) -> str:
    """Ưu tiên bản ffmpeg setup.bat tải về cạnh app, sau đó mới tới PATH."""
    exe = f"{name}.exe" if sys.platform == "win32" else name
    bundled = _BUNDLED_BIN / exe
    if bundled.is_file():
        return str(bundled)
    found = shutil.which(name)
    if found:
        return found
    raise FFmpegNotFound(
        f"Không tìm thấy {name}. Chạy setup.bat để tải về, "
        f"hoặc cài ffmpeg và thêm vào PATH."
    )


def find_ffmpeg() -> str:
    return _find_tool("ffmpeg")


def find_ffprobe() -> str:
    return _find_tool("ffprobe")


def probe_duration(video: Path) -> float:
    """Thời lượng video tính bằng giây; 0.0 nếu không đọc được."""
    try:
        result = subprocess.run(
            [
                find_ffprobe(), "-v", "error",
                "-show_entries", "format=duration",
                "-of", "json", str(video),
            ],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            return 0.0
        return float(json.loads(result.stdout)["format"]["duration"])
    except (FFmpegNotFound, ValueError, KeyError, TypeError):
        return 0.0


def has_audio_stream(video: Path) -> bool:
    try:
        result = subprocess.run(
            [
                find_ffprobe(), "-v", "error",
                "-select_streams", "a",
                "-show_entries", "stream=index",
                "-of", "json", str(video),
            ],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            return True  # Không chắc thì cứ thử tách, để ffmpeg nói tiếng nói cuối.
        return bool(json.loads(result.stdout).get("streams"))
    except (FFmpegNotFound, ValueError):
        return True


# Các kiểu phụ đề nhúng dạng chữ mà trình phát (MC3D Player) cũng đọc được.
# Phụ đề dạng hình (PGS, VobSub) không có chữ để lấy.
TEXT_SUBTITLES = {"subrip", "ass", "ssa", "webvtt", "mov_text"}


@dataclass(frozen=True)
class SubtitleTrack:
    """Một track phụ đề nhúng. ``place`` đếm từ 1, tính cả track dạng hình."""

    place: int
    language: str | None = None
    codec: str = ""
    forced: bool = False

    @property
    def is_text(self) -> bool:
        return self.codec in TEXT_SUBTITLES


def subtitle_tracks(video: Path) -> list[SubtitleTrack]:
    """Các track phụ đề nhúng theo thứ tự trong file."""
    result = subprocess.run(
        [
            find_ffprobe(), "-v", "error",
            "-select_streams", "s",
            "-show_entries", "stream=codec_name:stream_tags=language:stream_disposition=forced",
            "-of", "json", str(video),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW,
    )
    try:
        streams = json.loads(result.stdout).get("streams", [])
    except ValueError:
        return []
    tracks = []
    for place, stream in enumerate(streams, start=1):
        language = (stream.get("tags") or {}).get("language")
        tracks.append(SubtitleTrack(
            place=place,
            language=None if language in (None, "", "und") else language,
            codec=stream.get("codec_name", ""),
            forced=bool((stream.get("disposition") or {}).get("forced")),
        ))
    return tracks


def extract_subtitle(video: Path, track: SubtitleTrack, out_srt: Path) -> Path:
    """Trích một track phụ đề nhúng dạng chữ ra file .srt (UTF-8)."""
    result = subprocess.run(
        [
            find_ffmpeg(), "-nostdin", "-y",
            "-i", str(video),
            "-map", f"0:s:{track.place - 1}",
            "-c:s", "srt",
            "-loglevel", "error",
            str(out_srt),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW,
    )
    if result.returncode != 0 or not out_srt.exists():
        detail = (result.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else "ffmpeg không cho biết lý do"
        raise AudioExtractionError(
            f"Không trích được phụ đề nhúng số {track.place} của {video.name}: {tail}")
    return out_srt


def extract_audio(video: Path, out_wav: Path) -> Path:
    """Tách track audio đầu tiên thành WAV 16kHz mono."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        find_ffmpeg(), "-nostdin", "-y",
        "-i", str(video),
        "-vn",                      # bỏ hình
        "-map", "0:a:0",            # chỉ lấy track audio đầu tiên
        "-ac", "1",                 # mono
        "-ar", str(SAMPLE_RATE),
        "-c:a", "pcm_s16le",
        "-loglevel", "error",
        str(out_wav),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)

    if result.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size == 0:
        detail = (result.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else "ffmpeg không cho biết lý do"
        raise AudioExtractionError(f"Không tách được audio từ {video.name}: {tail}")

    return out_wav
