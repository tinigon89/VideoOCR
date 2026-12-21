"""Bọc faster-whisper: nạp model một lần rồi dùng lại cho cả loạt video."""

from __future__ import annotations

import wave
from collections.abc import Callable, Iterator
from pathlib import Path

from . import cleaner, gpu
from .config import ENGLISH_ONLY_MODELS
from .subtitle import Word

# Phải khai báo thư mục DLL của CUDA trước khi ctranslate2 được nạp.
gpu.register_cuda_dll_directories()

# Đoạn đầu video dùng để đoán ngôn ngữ (bỏ nhạc mở đầu bằng VAD rồi mới nghe).
LANGUAGE_CHECK_SECONDS = 120

_OOM_MARKERS = ("out of memory", "bad_alloc", "cublas_status_alloc_failed", "cuda failed with error")


class OutOfMemoryError(RuntimeError):
    """VRAM không đủ cho model đang chọn."""


class TranscriptionError(RuntimeError):
    pass


def _is_oom(exc: BaseException) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _OOM_MARKERS)


# ----- nghe lại những quãng bộ lọc khoảng lặng (VAD) bỏ qua -----------------
# VAD đoán đâu là tiếng nói rồi chỉ cho Whisper nghe những đoạn đó. Nhạc nền to
# đè lên lời thoại (phim hoạt hình, clip có nhạc) làm nó bỏ sót cả phút thoại.
# Nên sau lượt chính, quãng nào dài mà không ra chữ nào thì cho Whisper nghe lại
# riêng quãng đó, không qua VAD, rồi lọc câu bịa.

GAP_MIN = 6.0              # giây không ra chữ nào thì coi là khoảng trống, nghe lại
GAP_PAD = 0.3              # nới hai mép cho khỏi cụt chữ
# Lọc câu bịa bằng chính độ tự tin của Whisper. Đo trên video hoạt hình có nhạc
# nền: câu thật có avg_logprob -0,3 đến -0,8, câu bịa dưới -1,2; câu bịa ở đoạn
# chỉ có nhạc có no_speech_prob trên 0,7.
NO_SPEECH_MAX = 0.6
LOGPROB_MIN = -1.0
COMPRESSION_MAX = 2.4      # cao hơn là Whisper đang lặp một cụm chữ
# Whisper bỏ qua quãng im quá chừng này giây trong một đoạn, chỗ hay bịa nhất.
HALLUCINATION_SILENCE = 2.0
# Chạy theo lô thì mỗi đoạn là một câu trả lời với một bộ chỉ số. Đoạn ngắn để
# chỉ số phản ánh đúng chỗ đó - đoạn dài mở đầu bằng nhạc thì no_speech_prob cao
# dù phía sau có lời thoại.
CLIP_MAX = 10.0


def find_gaps(spans: list[tuple[float, float]], duration: float,
              minimum: float = GAP_MIN) -> list[tuple[float, float]]:
    """Những quãng dài ít nhất ``minimum`` giây không nằm trong span nào."""
    gaps: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(spans):
        if start - cursor >= minimum:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if duration - cursor >= minimum:
        gaps.append((cursor, duration))
    return gaps


def split_clips(gaps: list[tuple[float, float]], duration: float,
                pad: float = GAP_PAD, longest: float = CLIP_MAX) -> list[tuple[float, float]]:
    """Nới mép từng khoảng trống rồi cắt thành các đoạn không quá ``longest`` giây."""
    clips: list[tuple[float, float]] = []
    for start, end in gaps:
        start, end = max(0.0, start - pad), min(duration, end + pad)
        pieces = max(1, int(-(-(end - start) // longest)))      # làm tròn lên
        step = (end - start) / pieces
        clips += [(start + i * step, start + (i + 1) * step) for i in range(pieces)]
    return clips


def keep_segment(segment) -> bool:
    """Câu nghe lại ở khoảng trống có đáng tin không."""
    text = (segment.text or "").strip()
    return (bool(text)
            and getattr(segment, "no_speech_prob", 0.0) <= NO_SPEECH_MAX
            and getattr(segment, "avg_logprob", 0.0) >= LOGPROB_MIN
            and getattr(segment, "compression_ratio", 1.0) <= COMPRESSION_MAX
            and not cleaner.is_junk(text) and not cleaner.is_repetitive(text))


class Transcriber:
    def __init__(
        self,
        model_name: str = "large-v3",
        device: str = "auto",
        compute_type: str = "float16",
        batch_size: int = 8,
        beam_size: int = 5,
        vad_filter: bool = True,
        model_dir: str | None = None,
        gap_fill: bool = True,
    ) -> None:
        self.model_name = model_name
        self.device = gpu.resolve_device(device)
        self.compute_type = gpu.resolve_compute_type(self.device, compute_type)
        self.batch_size = batch_size
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.model_dir = model_dir
        self.gap_fill = gap_fill

        self._model = None
        self._batched = None
        # Bộ tách giọng (separator.VocalSeparator) nếu bật Tách nền; pipeline gắn vào.
        self.separator = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """Nạp model. Tốn thời gian lần đầu vì phải tải về, nên gọi một lần duy nhất."""
        if self._model is not None:
            return

        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:  # pragma: no cover - phụ thuộc môi trường
            raise TranscriptionError(
                "Chưa cài faster-whisper. Chạy setup.bat hoặc "
                "pip install -r requirements.txt"
            ) from exc

        try:
            self._model = WhisperModel(
                self.model_name,
                device=self.device,
                compute_type=self.compute_type,
                download_root=self.model_dir,
            )
        except Exception as exc:
            if _is_oom(exc):
                raise OutOfMemoryError(
                    f"Không đủ VRAM để nạp model '{self.model_name}' ở {self.compute_type}. "
                    f"Thử đổi compute type sang 'int8_float16', giảm batch size, "
                    f"hoặc dùng model 'medium'."
                ) from exc
            raise TranscriptionError(f"Không nạp được model: {exc}") from exc

        try:
            from faster_whisper import BatchedInferencePipeline

            self._batched = BatchedInferencePipeline(model=self._model)
        except Exception:
            # Bản faster-whisper cũ không có batched, chạy tuần tự vẫn tốt.
            self._batched = None

    def unload(self) -> None:
        self._batched = None
        self._model = None
        if self.separator is not None:
            self.separator.unload()
            self.separator = None

    def detect_language(self, wav: Path) -> tuple[str, float] | None:
        """Whisper nghe đầu video và đoán tiếng gì: (mã ngôn ngữ, độ chắc chắn).

        Chỉ dùng để cảnh báo, nên lỗi gì cũng trả None thay vì làm hỏng video.
        """
        try:
            import numpy as np
            if self._model is None:
                self.load()
            with wave.open(str(wav), "rb") as f:
                rate, channels, width = f.getframerate(), f.getnchannels(), f.getsampwidth()
                raw = f.readframes(min(f.getnframes(), LANGUAGE_CHECK_SECONDS * rate))
            if rate != 16000 or width != 2:
                return None
            samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            if channels > 1:
                samples = samples.reshape(-1, channels).mean(axis=1)
            language, probability, _ = self._model.detect_language(audio=samples, vad_filter=True)
            return str(language), float(probability)
        except Exception:
            return None

    def supports_language(self, language: str | None) -> bool:
        if self.model_name in ENGLISH_ONLY_MODELS:
            return language == "en"
        return True

    def _run(self, wav: Path, language: str | None, initial_prompt: str | None):
        """Gọi faster-whisper, ưu tiên chế độ batched cho nhanh."""
        common = dict(
            language=language,
            task="transcribe",
            beam_size=self.beam_size,
            word_timestamps=True,
            initial_prompt=initial_prompt or None,
            vad_filter=self.vad_filter,
            # Tắt để model không lấy câu trước làm ngữ cảnh cho câu sau - đây
            # chính là nguồn gốc kiểu lặp vô tận ở những đoạn im lặng.
            condition_on_previous_text=False,
        )

        if self._batched is not None:
            try:
                return self._batched.transcribe(str(wav), batch_size=self.batch_size, **common)
            except TypeError:
                # Tham số không khớp phiên bản - quay về đường tuần tự.
                pass

        return self._model.transcribe(str(wav), **common)

    def transcribe(
        self,
        wav: Path,
        language: str | None = None,
        initial_prompt: str | None = None,
        on_progress: Callable[[float], None] | None = None,
    ) -> tuple[list[Word], str | None]:
        """Nhận dạng một file WAV.

        Trả về (danh sách từ kèm mốc thời gian, mã ngôn ngữ đã dùng).
        """
        if self._model is None:
            self.load()

        try:
            segments, info = self._run(wav, language, initial_prompt)
            words = [w for _, _, _, ws in self._collect(segments, on_progress) for w in ws]
            if self.vad_filter and self.gap_fill:
                duration = float(getattr(info, "duration", 0) or 0)
                used = getattr(info, "language", None) or language
                words = sorted(words + self._fill_gaps(wav, words, duration, used,
                                                       initial_prompt),
                               key=lambda w: w.start)
        except (OutOfMemoryError, TranscriptionError):
            raise
        except Exception as exc:
            if _is_oom(exc):
                raise OutOfMemoryError(
                    f"Hết VRAM khi đang xử lý {wav.name}. Thử giảm batch size "
                    f"hoặc đổi compute type sang 'int8_float16'."
                ) from exc
            raise TranscriptionError(f"Lỗi khi nhận dạng {wav.name}: {exc}") from exc

        detected = getattr(info, "language", None) or language
        return words, detected

    def _fill_gaps(self, wav: Path, words: list[Word], duration: float,
                   language: str | None, initial_prompt: str | None) -> list[Word]:
        """Nghe lại các khoảng trống dài, không qua VAD, chỉ giữ câu đáng tin."""
        gaps = find_gaps([(w.start, w.end) for w in words], duration)
        if not gaps:
            return []
        common = dict(language=language, task="transcribe", beam_size=self.beam_size,
                      word_timestamps=True, initial_prompt=initial_prompt or None,
                      vad_filter=False, condition_on_previous_text=False,
                      hallucination_silence_threshold=HALLUCINATION_SILENCE)
        clips = split_clips(gaps, duration)
        segments = None
        if self._batched is not None:
            try:
                segments, _ = self._batched.transcribe(
                    str(wav), batch_size=self.batch_size,
                    clip_timestamps=[{"start": a, "end": b} for a, b in clips], **common)
            except TypeError:
                segments = None          # bản cũ không nhận clip_timestamps
        if segments is None:
            segments, _ = self._model.transcribe(
                str(wav), clip_timestamps=[t for clip in clips for t in clip], **common)

        found: list[Word] = []
        for segment in segments:
            if not keep_segment(segment):
                continue
            for _start, _end, _text, segment_words in self._pieces(segment):
                for word in segment_words:
                    middle = (word.start + word.end) / 2
                    # Chỉ lấy chữ nằm trong khoảng trống; phần nới mép đã có ở lượt chính.
                    if any(start <= middle <= end for start, end in gaps):
                        found.append(word)
        return found

    @staticmethod
    def _pieces(segment) -> Iterator[tuple[float, float, str, list[Word]]]:
        text = (segment.text or "").strip()
        words = getattr(segment, "words", None)
        if words:
            yield segment.start, segment.end, text, [
                Word(start=w.start, end=w.end, text=w.word) for w in words]
        elif text:
            # Không có mốc thời gian từng từ thì lấy cả segment làm một đơn vị.
            yield segment.start, segment.end, text, [
                Word(start=segment.start, end=segment.end, text=text)]

    @classmethod
    def _collect(cls, segments: Iterator, on_progress: Callable[[float], None] | None
                 ) -> Iterator[tuple[float, float, str, list[Word]]]:
        """Duyệt generator segment: (đầu, cuối, chữ, các từ) của từng segment.

        faster-whisper trả segment theo kiểu lười, nên vòng lặp này cũng chính
        là nơi báo tiến trình ra ngoài.
        """
        for segment in segments:
            yield from cls._pieces(segment)
            if on_progress is not None:
                on_progress(float(segment.end))
