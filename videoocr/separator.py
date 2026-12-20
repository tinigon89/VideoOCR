"""Tách giọng nói khỏi nhạc nền trước khi nhận dạng (tuỳ chọn, mặc định tắt).

Dùng audio-separator với model BS-RoFormer, chạy bằng PyTorch trên GPU. Các
thư viện này nặng (khoảng 3 GB) nên không nằm trong requirements.txt: cài riêng
bằng setup_tach_nen.bat. Chưa cài thì app báo một dòng rồi nhận dạng bản gốc.
"""

from __future__ import annotations

import gc
import importlib.util
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from . import audio

MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
# Model tách nhạc làm việc ở 44.1kHz stereo; tách xong mới hạ về 16kHz mono cho Whisper.
MODEL_RATE = 44100

INSTALL_HINT = "Chạy setup_tach_nen.bat để cài thư viện tách nền (khoảng 3 GB)."


class SeparationError(RuntimeError):
    pass


def available() -> bool:
    """Đã cài đủ thư viện tách nền chưa (không import, cho nhanh)."""
    return all(importlib.util.find_spec(name) is not None
               for name in ("torch", "audio_separator"))


def _ffmpeg(args: list[str], what: str) -> None:
    result = subprocess.run([audio.find_ffmpeg(), "-nostdin", "-y", "-loglevel", "error", *args],
                            capture_output=True, text=True, creationflags=audio.NO_WINDOW)
    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        raise SeparationError(f"{what}: {detail[-1] if detail else 'ffmpeg lỗi'}")


class VocalSeparator:
    """Giữ model trong bộ nhớ suốt một loạt video, tách xong thì unload()."""

    def __init__(self, model_dir: Path, model: str = MODEL,
                 log: Callable[[str], None] | None = None) -> None:
        self.model_dir = Path(model_dir)
        self.model = model
        self.log = log or (lambda message: None)
        self._separator = None
        self._work: Path | None = None

    @property
    def loaded(self) -> bool:
        return self._separator is not None

    def load(self) -> None:
        if self._separator is not None:
            return
        if not available():
            raise SeparationError("Chưa cài thư viện tách nền. " + INSTALL_HINT)
        from audio_separator.separator import Separator   # import chậm, chỉ nạp khi cần

        self.model_dir.mkdir(parents=True, exist_ok=True)
        self._work = Path(tempfile.mkdtemp(prefix="videoocr_sep_"))
        separator = Separator(model_file_dir=str(self.model_dir), output_dir=str(self._work),
                              output_format="WAV", output_single_stem="Vocals",
                              log_level=logging.WARNING)
        separator.load_model(model_filename=self.model)
        self._separator = separator

    def separate(self, video: Path, out_wav: Path) -> Path:
        """Tách giọng của video thành WAV 16kHz mono tại out_wav."""
        self.load()
        assert self._work is not None
        source = self._work / "input.wav"
        _ffmpeg(["-i", str(video), "-vn", "-map", "0:a:0", "-ac", "2", "-ar", str(MODEL_RATE),
                 "-c:a", "pcm_s16le", str(source)], f"Không tách được audio từ {video.name}")
        try:
            files = self._separator.separate(str(source), custom_output_names={"Vocals": "vocals"})
        except Exception as exc:
            raise SeparationError(f"Tách giọng {video.name} không xong: {exc}") from exc
        finally:
            source.unlink(missing_ok=True)
        if not files:
            raise SeparationError(f"Tách giọng {video.name} không ra file nào.")
        vocals = Path(files[0])
        vocals = vocals if vocals.is_absolute() else self._work / vocals.name
        try:
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            _ffmpeg(["-i", str(vocals), "-ac", "1", "-ar", str(audio.SAMPLE_RATE),
                     "-c:a", "pcm_s16le", str(out_wav)], "Không đổi được bản tách giọng")
        finally:
            vocals.unlink(missing_ok=True)
        return out_wav

    def unload(self) -> None:
        self._separator = None
        if self._work is not None:
            shutil.rmtree(self._work, ignore_errors=True)
            self._work = None
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
