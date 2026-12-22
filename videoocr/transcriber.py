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


# ----- chia âm thanh thành từng đoạn cho Whisper ----------------------------
# Bộ lọc khoảng lặng (VAD) hay bỏ sót lời thoại chìm trong nhạc nền to (phim
# hoạt hình, cinematic). Nếu chỉ cho Whisper nghe phần VAD giữ lại, chế độ chạy
# theo lô còn nối các khúc lời cách nhau cả phút vào chung một cửa sổ 30 giây,
# Whisper nghe tiếng chắp vá nên rơi chữ ở chỗ nối và ra những khối một chữ.
# Nên Whisper nghe trọn âm thanh, chia thành từng đoạn ngắn. VAD chỉ dùng để
# chọn chỗ cắt (giữa quãng lặng, không cắt ngang câu) và để biết câu nào chắc
# chắn là lời nói; câu ở chỗ VAD không nghe thấy gì thì lọc câu bịa.
# Một đoạn Whisper thỉnh thoảng bỏ qua cả nửa đầu (gặp ở phim ngắn Trung có câu
# mồi), nên chỗ nào VAD nghe thấy lời mà không ra chữ thì nghe lại riêng chỗ đó.
# Các con số đo trên 7 video thử (cinematic, phim ngắn, phim lồng tiếng): đoạn
# 20 giây hụt ít câu hơn 30, 15 hay 10 giây; đoạn chỉ có nhạc cắt 10 giây thì
# bắt được lời bài hát thay vì bịa "Thank you.".

SAMPLE_RATE = 16000
CLIP_LONGEST = 20.0        # đoạn có lời; cửa sổ của Whisper là 30
CLIP_SHORTEST = 5.0        # đoạn ngắn hơn thì Whisper dễ bịa, cũng không cần cắt vụn thế
QUIET_CLIP = 10.0          # đoạn VAD không nghe thấy lời: chỉ số tin cậy sát chỗ hơn
RETRY_MIN = 1.5            # lời VAD nghe thấy mà hụt chữ từ chừng này giây thì nghe lại
RETRY_PAD = 0.3            # nới hai mép chỗ nghe lại cho khỏi cụt chữ
# Câu có ít nhất chừng này phần thời gian trùng lời VAD nghe thấy thì giữ luôn.
SPEECH_SHARE = 0.3
# Lọc câu bịa bằng chính độ tự tin của Whisper. Đo trên video hoạt hình và
# cinematic có nhạc nền: câu thật có avg_logprob -0,05 đến -0,9, câu bịa dưới
# -1,0. Chạy theo lô thì cả đoạn dùng chung một no_speech_prob, nên câu thật
# chìm trong nhạc cũng có thể bị chấm 0,6-0,76; khi đó chỉ tin câu Whisper rất
# chắc chữ (avg_logprob từ -0,3 trở lên). "Thank you." bịa ở đoạn nhạc: 0,82 và -0,93.
NO_SPEECH_MAX = 0.6
LOGPROB_MIN = -1.0
CONFIDENT_LOGPROB = -0.3
COMPRESSION_MAX = 2.4      # cao hơn là Whisper đang lặp một cụm chữ


def _silences(spans: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    quiet: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(spans):
        if start > cursor:
            quiet.append((cursor, start))
        cursor = max(cursor, end)
    if duration > cursor:
        quiet.append((cursor, duration))
    return quiet


def plan_clips(spans: list[tuple[float, float]], duration: float,
               longest: float = CLIP_LONGEST, shortest: float = CLIP_SHORTEST
               ) -> list[tuple[float, float]]:
    """Phủ kín [0, duration] bằng các đoạn không quá ``longest`` giây.

    Mỗi chỗ cắt nằm giữa quãng lặng rộng nhất trong tầm với. Không biết chỗ nào
    có lời (``spans`` rỗng) thì cắt đều.
    """
    if duration <= 0:
        return []
    quiet = _silences(spans, duration) if spans else []
    cuts = [0.0]
    while duration - cuts[-1] > longest:
        low = cuts[-1] + shortest
        high = min(cuts[-1] + longest, duration - shortest)
        best: tuple[float, float] | None = None
        for start, end in quiet:
            a, b = max(start, low), min(end, high)
            if b > a and (best is None or b - a >= best[0]):
                best = (b - a, (a + b) / 2)
        cuts.append(round(best[1], 3) if best else high)
    cuts.append(duration)
    return list(zip(cuts, cuts[1:]))


def _overlap(start: float, end: float, spans: list[tuple[float, float]]) -> float:
    return sum(max(0.0, min(end, b) - max(start, a)) for a, b in spans)


def _even(start: float, end: float, longest: float) -> list[tuple[float, float]]:
    pieces = max(1, int(-(-(end - start) // longest)))          # làm tròn lên
    step = (end - start) / pieces
    return [(start + i * step, start + (i + 1) * step) for i in range(pieces)]


def split_quiet(clips: list[tuple[float, float]], spans: list[tuple[float, float]],
                longest: float = QUIET_CLIP) -> list[tuple[float, float]]:
    """Cắt nhỏ những đoạn VAD không nghe thấy lời nào."""
    out: list[tuple[float, float]] = []
    for start, end in clips:
        out += _even(start, end, longest) if _overlap(start, end, spans) == 0 else [(start, end)]
    return out


def missed_speech(spans: list[tuple[float, float]], words: list[Word],
                  minimum: float = RETRY_MIN) -> list[tuple[float, float]]:
    """Những quãng VAD nghe thấy lời mà không có chữ nào, dài từ ``minimum`` giây."""
    words = sorted(words, key=lambda w: w.start)
    holes: list[tuple[float, float]] = []
    for start, end in spans:
        cursor = start
        for word in words:
            if word.end <= cursor or word.start >= end:
                continue
            if word.start - cursor >= minimum:
                holes.append((cursor, word.start))
            cursor = max(cursor, word.end)
        if end - cursor >= minimum:
            holes.append((cursor, end))
    return holes


def looks_made_up(segment) -> bool:
    """Câu Whisper nghe ra ở chỗ VAD không thấy lời: có phải câu bịa không."""
    text = (segment.text or "").strip()
    logprob = getattr(segment, "avg_logprob", 0.0)
    return (not text
            or cleaner.is_junk(text) or cleaner.is_repetitive(text)
            or getattr(segment, "compression_ratio", 1.0) > COMPRESSION_MAX
            or logprob < LOGPROB_MIN
            or (getattr(segment, "no_speech_prob", 0.0) > NO_SPEECH_MAX
                and logprob < CONFIDENT_LOGPROB))


def load_audio(wav: Path):
    from faster_whisper.audio import decode_audio
    return decode_audio(str(wav), sampling_rate=SAMPLE_RATE)


def speech_spans(audio) -> list[tuple[float, float]]:
    """Những quãng VAD nghe thấy tiếng nói, tính bằng giây."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    return [(s["start"] / SAMPLE_RATE, s["end"] / SAMPLE_RATE)
            for s in get_speech_timestamps(audio, VadOptions())]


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

    def _run(self, audio, clips: list[tuple[float, float]], language: str | None,
             initial_prompt: str | None):
        """Cho faster-whisper nghe từng đoạn riêng, ưu tiên chạy theo lô cho nhanh."""
        common = dict(
            language=language,
            task="transcribe",
            beam_size=self.beam_size,
            word_timestamps=True,
            initial_prompt=initial_prompt or None,
            vad_filter=False,
            # Tắt để model không lấy câu trước làm ngữ cảnh cho câu sau - đây
            # chính là nguồn gốc kiểu lặp vô tận ở những đoạn im lặng.
            condition_on_previous_text=False,
        )

        if self._batched is not None:
            try:
                return self._batched.transcribe(
                    audio, batch_size=self.batch_size,
                    clip_timestamps=[{"start": a, "end": b} for a, b in clips], **common)
            except TypeError:
                # Tham số không khớp phiên bản - quay về đường tuần tự.
                pass

        return self._model.transcribe(
            audio, clip_timestamps=[t for clip in clips for t in clip], **common)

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
            audio = load_audio(wav)
            spans = speech_spans(audio) if self.vad_filter else []
            clips = plan_clips(spans, len(audio) / SAMPLE_RATE)
            if self.vad_filter:
                if self.gap_fill:
                    clips = split_quiet(clips, spans)
                else:
                    clips = [(a, b) for a, b in clips if _overlap(a, b, spans) > 0]
            if not clips:
                return [], language
            if language is None:
                # Tự đoán trên cả đoạn đầu thì dễ trúng nhạc mở đầu; hàm này bỏ nhạc trước.
                language = (self.detect_language(wav) or (None,))[0]

            segments, info = self._run(audio, clips, language, initial_prompt)
            words: list[Word] = []
            for segment in segments:
                if on_progress is not None:
                    on_progress(float(segment.end))
                length = max(float(segment.end) - float(segment.start), 0.01)
                heard = bool(spans) and _overlap(segment.start, segment.end, spans) >= SPEECH_SHARE * length
                if not heard and looks_made_up(segment):
                    continue
                words += self._words(segment)
            used = getattr(info, "language", None) or language
            if self.vad_filter:
                words += self._hear_again(audio, missed_speech(spans, words), used)
        except (OutOfMemoryError, TranscriptionError):
            raise
        except Exception as exc:
            if _is_oom(exc):
                raise OutOfMemoryError(
                    f"Hết VRAM khi đang xử lý {wav.name}. Thử giảm batch size "
                    f"hoặc đổi compute type sang 'int8_float16'."
                ) from exc
            raise TranscriptionError(f"Lỗi khi nhận dạng {wav.name}: {exc}") from exc

        return sorted(words, key=lambda w: w.start), used

    def _hear_again(self, audio, holes: list[tuple[float, float]],
                    language: str | None) -> list[Word]:
        """Nghe lại riêng những chỗ có lời mà lượt chính không ra chữ.

        Không dùng câu mồi: chính câu mồi có lúc làm Whisper bỏ qua nửa đoạn.
        """
        if not holes:
            return []
        duration = len(audio) / SAMPLE_RATE
        clips: list[tuple[float, float]] = []
        for start, end in holes:
            clips += _even(max(0.0, start - RETRY_PAD), min(duration, end + RETRY_PAD),
                           CLIP_LONGEST)
        segments, _ = self._run(audio, clips, language, None)
        return [word for segment in segments if not looks_made_up(segment)
                for word in self._words(segment)
                if any(a <= (word.start + word.end) / 2 <= b for a, b in holes)]

    @staticmethod
    def _words(segment) -> list[Word]:
        text = (segment.text or "").strip()
        words = getattr(segment, "words", None)
        if words:
            return [Word(start=w.start, end=w.end, text=w.word) for w in words]
        # Không có mốc thời gian từng từ thì lấy cả segment làm một đơn vị.
        return [Word(start=segment.start, end=segment.end, text=text)] if text else []
