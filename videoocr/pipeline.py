"""Điều phối toàn bộ quy trình: quét -> tách audio -> nhận dạng -> ghi SRT."""

from __future__ import annotations

import gc
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import audio as audio_mod
from . import chinese, cleaner, gpu, transcript
from . import ocr as ocr_mod
from . import separator as separator_mod
from . import speakers as speakers_mod
from .config import DEFAULT_ZH_PROMPT, LANGUAGES, Settings, resolve_model_dir
from .document import DocInfo, read_docx, render_docx, title_from_filename
from .editor import DocumentEditor
from .scanner import (
    DocJob,
    Job,
    doc_job_for,
    find_videos,
    has_subtitle,
    kind_of,
    plan_documents,
    plan_jobs,
    stt_path_for,
    txt_path_for,
)
from .subtitle import Cue, build_cues, finalize_cues, parse_srt, render_srt, wrap_text
from .transcriber import OutOfMemoryError, Transcriber, TranscriptionError
from .localllm import EDIT_CHUNK_CHARS, LocalClient, LocalTranslator
from .translator import GeminiClient, GeminiTranslator, TranslationError

# SRT ghi kèm BOM để PotPlayer/MPC-HC trên Windows không đoán nhầm bảng mã
# và làm vỡ font chữ Trung.
SRT_ENCODING = "utf-8-sig"

# Số lần thử đổi tên file và nhịp nghỉ giữa các lần, để vượt qua khoảng thời
# gian phần mềm diệt virus đang giữ khoá file vừa ghi. Tổng cộng chờ tối đa
# khoảng 6 giây trước khi chuyển sang đường lùi.
REPLACE_ATTEMPTS = 6
REPLACE_DELAY = 0.3
# Thư mục con trong thư mục model, chứa model tách nền.
SEPARATION_FOLDER = "tach-nen"


class Cancelled(Exception):
    """Người dùng bấm Dừng."""


@dataclass
class Event:
    kind: str                       # log | scan | stage | file_start | file_progress | file_done | finished
    message: str = ""
    level: str = "info"             # info | warn | error | success
    index: int = 0
    total: int = 0
    progress: float = 0.0           # 0..1 cho file đang chạy
    path: Path | None = None
    cues: int = 0                   # số khối phụ đề, chỉ có ở file_done thành công
    # Kết quả phần dịch: "" chưa/không dịch, "done", "skipped", "failed".
    translated: str = ""
    # Bước đang chạy. Chế độ phụ đề: "transcribe" (nhận dạng, có thể kèm dịch)
    # "translate" (chỉ dịch lại các .stt sẵn có) hoặc "speakers" (chỉ nhận
    # người nói cho phụ đề có sẵn). Chế độ văn bản thêm
    # "txt", "edit", "summary", "docx" - giao diện dùng để sáng đúng bước.
    stage: str = "transcribe"
    # Chế độ của lượt chạy: "srt" hoặc "docx".
    mode: str = "srt"


@dataclass
class Summary:
    done: list[Path] = field(default_factory=list)
    skipped: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    cancelled: bool = False

    @property
    def total(self) -> int:
        return len(self.done) + len(self.skipped) + len(self.failed)


Emit = Callable[[Event], None]


def _noop(event: Event) -> None:
    pass


def format_duration(seconds: float) -> str:
    """12.3 -> '12 giây'; 754 -> '12 phút 34 giây'; 7384 -> '2 giờ 3 phút'."""
    seconds = max(0, int(round(seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)

    if hours:
        return f"{hours} giờ {minutes} phút"
    if minutes:
        return f"{minutes} phút {secs} giây"
    return f"{secs} giây"


def _elapsed(started: float) -> str:
    return format_duration(time.monotonic() - started)


def _outcome_level(summary: "Summary") -> str:
    """Chỉ báo màu xanh khi thật sự không có gì hỏng."""
    if summary.cancelled or summary.failed:
        return "warn"
    return "success"


def _prompt_for(settings: Settings) -> str | None:
    """Câu mồi chỉ dùng cho tiếng Trung, trừ khi người dùng tự đặt câu khác."""
    prompt = (settings.initial_prompt or "").strip()
    if not prompt:
        return None
    if settings.language == "zh":
        return prompt
    return prompt if prompt != DEFAULT_ZH_PROMPT else None


def _replace_with_retry(source: Path, target: Path) -> None:
    """Đổi tên file, thử lại khi bị khoá tạm.

    Trên Windows, phần mềm diệt virus quét file ngay khi nó vừa được ghi xong và
    giữ khoá trong tích tắc. Nếu ``os.replace`` rơi đúng khoảnh khắc đó thì văng
    WinError 32, trong khi chỉ cần chờ một nhịp là qua.
    """
    last: OSError | None = None
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError as exc:
            last = exc
            time.sleep(REPLACE_DELAY * (attempt + 1))
    assert last is not None
    raise last


def _write_srt(cues: list[Cue], target: Path) -> None:
    """Ghi vào file tạm rồi mới đổi tên.

    Nếu bị tắt giữa chừng, lần chạy sau sẽ không thấy một file SRT cụt và
    tưởng nhầm là đã xong.
    """
    _write_text(render_srt(cues), target, SRT_ENCODING)


def _write_text(text: str, target: Path, encoding: str) -> None:
    """Ghi file chữ qua file tạm, chịu được khoá tạm của phần mềm diệt virus."""
    partial = target.with_suffix(target.suffix + ".part")
    partial.write_text(text, encoding=encoding)

    try:
        _replace_with_retry(partial, target)
        return
    except PermissionError as exc:
        locked = exc

    # Chờ mãi vẫn bị khoá thì ghi thẳng vào đích. Mất tính nguyên tử của bước
    # đổi tên, nhưng đổi lại không phí cả tiếng đồng hồ nhận dạng chỉ vì một
    # file bị giữ trong vài giây.
    try:
        target.write_text(text, encoding=encoding)
    except OSError:
        raise RuntimeError(
            f"Không ghi được {target.name}: file đang bị khoá, thường là do phần "
            f"mềm diệt virus hoặc ứng dụng đồng bộ. Kết quả vẫn nằm nguyên ở "
            f"{partial.name}, đổi tên thành {target.name} là dùng được."
        ) from locked

    partial.unlink(missing_ok=True)


def _write_binary(data: bytes, target: Path) -> None:
    """Như ``_write_text`` nhưng cho file nhị phân (.docx).

    File .docx đang mở trong Word thì Windows khoá hẳn, chờ bao lâu cũng không
    ghi được - báo rõ để người dùng đóng Word rồi chạy lại.
    """
    partial = target.with_suffix(target.suffix + ".part")
    partial.write_bytes(data)
    try:
        _replace_with_retry(partial, target)
    except PermissionError as exc:
        partial.unlink(missing_ok=True)
        raise RuntimeError(
            f"Không ghi được {target.name}: file đang mở trong Word hoặc bị khoá. "
            f"Đóng file rồi chạy lại."
        ) from exc


def recover_partials(root: Path, recursive: bool = True) -> list[Path]:
    """Cứu các file .part còn sót lại từ lần chạy trước bị khoá.

    Trả về danh sách file đã cứu được.
    """
    rescued: list[Path] = []
    pattern = "**/*.part" if recursive else "*.part"

    for partial in sorted(root.glob(pattern)):
        target = partial.with_suffix("")
        if not partial.is_file() or partial.stat().st_size == 0:
            continue
        if target.exists():
            continue  # đích đã có rồi, .part chỉ là rác
        try:
            _replace_with_retry(partial, target)
        except OSError:
            continue
        rescued.append(target)

    return rescued


_KANA = re.compile(r"[\u3040-\u30ff]")


def _build_subtitle(words, language: str | None, settings: Settings) -> list[Cue]:
    """Từ danh sách từ có mốc thời gian ra danh sách khối phụ đề hoàn chỉnh."""
    cues = build_cues(
        words,
        max_chars_latin=settings.max_chars_latin,
        max_chars_cjk=settings.max_chars_cjk,
        max_duration=settings.max_cue_duration,
    )
    cues = cleaner.clean_cues(cues, enabled=settings.filter_hallucinations)
    return _finish_cues(cues, language, settings)


def _finish_cues(cues: list[Cue], language: str | None, settings: Settings) -> list[Cue]:
    """Đổi giản/phồn thể, bẻ dòng, chỉnh thời lượng. Dùng chung cho Whisper và OCR."""
    if language == "zh" and settings.chinese_variant in {"s", "t"}:
        for cue in cues:
            # Câu tiếng Nhật lẫn trong phim Trung (có kana) thì để nguyên chữ Hán
            # kiểu Nhật, đổi sang giản thể là sai chữ.
            if not _KANA.search(cue.text):
                cue.text = chinese.convert(cue.text, settings.chinese_variant)

    return finalize_cues(
        cues,
        max_chars_latin=settings.max_chars_latin,
        max_chars_cjk=settings.max_chars_cjk,
    )


def _uses_local_ai(settings: Settings) -> bool:
    return settings.ai_provider == "local"


def _make_translator(settings: Settings, emit: Emit) -> GeminiTranslator | None:
    """Dựng bộ dịch nếu người dùng bật. Thiếu key thì báo và bỏ qua phần dịch."""
    if not settings.translate_enabled:
        return None
    try:
        if _uses_local_ai(settings):
            translator = LocalTranslator(
                base_url=settings.local_url,
                model=settings.local_model,
                batch_size=settings.translate_batch_size,
                instructions=settings.translate_prompt,
            )
            emit(Event(kind="log", message=f"Dịch tiếng Việt bằng {translator.describe()}."))
            return translator
        translator = GeminiTranslator(
            keys=settings.gemini_keys,
            model=settings.gemini_model,
            batch_size=settings.translate_batch_size,
            instructions=settings.translate_prompt,
        )
    except TranslationError as exc:
        emit(Event(kind="log", level="warn",
                   message=f"Bỏ qua phần dịch: {exc}"))
        return None

    emit(Event(kind="log", message=(
        f"Dịch tiếng Việt bằng {translator.model}, "
        f"{len(translator.pool)} API key."
    )))
    return translator


def _translate_srt(
    source: Path,
    target: Path,
    translator: GeminiTranslator,
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
    speakers: "speakers_mod.SpeakerMap | None" = None,
) -> int:
    """Dịch một file SRT sang tiếng Việt. Trả về số khối đã dịch."""
    cues = parse_srt(source.read_text(encoding="utf-8-sig"))
    if not cues:
        raise TranslationError(f"{source.name} không có khối phụ đề nào.")

    def log(message: str, level: str) -> None:
        emit(Event(kind="log", message=message, level=level))

    # Chỉ truyền nhãn khi có, để AI nào chưa biết tham số này vẫn chạy được.
    extra = {"speakers": speakers} if speakers is not None else {}
    translated = translator.translate(
        [cue.text for cue in cues],
        log=log,
        should_cancel=cancel.is_set,
        **extra,
    )
    if cancel.is_set():
        raise Cancelled()

    # Tiếng Việt là chữ Latin nên bẻ dòng theo bề rộng của chữ Latin.
    for cue, text in zip(cues, translated):
        cue.text = wrap_text(" ".join(text.split()), settings.max_chars_latin)

    _write_srt(cues, target)
    return len(cues)


def _videos(root: Path, settings: Settings, chosen: list[Path] | None,
            documents: bool = False) -> list[Path]:
    """Video cần xét, theo đúng thứ tự sẽ làm.

    ``chosen``: danh sách người dùng tích trên bảng, theo thứ tự đang hiện ở đó.
    Không truyền thì quét cả thư mục, xếp theo tên - chỉ lấy video, vì file văn
    bản lẻ trong thư mục chưa chắc là thứ người dùng muốn gửi cho AI.
    ``documents``: nhận cả file .txt/.docx lẻ trong ``chosen`` (chế độ văn bản).
    """
    if chosen is None:
        return find_videos(root, recursive=settings.recursive)
    paths = [Path(v) for v in chosen if Path(v).is_file()]
    return [p for p in paths if documents or kind_of(p) == "video"]


def run(
    settings: Settings,
    emit: Emit = _noop,
    cancel: threading.Event | None = None,
    videos: list[Path] | None = None,
) -> Summary:
    """Chạy cả loạt. Hàm này chặn luồng gọi nó, nên GUI phải gọi trong thread riêng."""
    cancel = cancel or threading.Event()
    summary = Summary()
    started = time.monotonic()

    root = Path(settings.input_dir).expanduser()
    if not root.is_dir():
        raise NotADirectoryError(f"Không tìm thấy thư mục: {root}")

    rescued = recover_partials(root, recursive=settings.recursive)
    if rescued:
        emit(Event(kind="log", level="success", message=(
            f"Cứu được {len(rescued)} file dở từ lần chạy trước: "
            + ", ".join(p.name for p in rescued[:5])
            + (" ..." if len(rescued) > 5 else "")
        )))

    videos = _videos(root, settings, videos)
    todo, skipped = plan_jobs(videos, overwrite=settings.overwrite)
    summary.skipped.extend(skipped)

    emit(Event(
        kind="scan",
        total=len(todo),
        message=(
            f"Tìm thấy {len(videos)} video: {len(todo)} cần xử lý, "
            f"{len(skipped)} bỏ qua vì đã có phụ đề."
        ),
    ))

    if not todo:
        emit(Event(kind="finished", message="Không có video nào cần xử lý.", level="info"))
        return summary

    use_ocr = settings.subtitle_source == "ocr"
    if not use_ocr:
        warning = gpu.check_driver()
        if warning:
            emit(Event(kind="log", message=warning, level="warn"))

    temp_dir = Path(tempfile.mkdtemp(prefix="videoocr_"))
    try:
        # Đọc chữ trên hình thì không cần Whisper; reader đứng vào chỗ transcriber.
        transcriber = _load_reader(settings, emit) if use_ocr else _load_transcriber(settings, emit)
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    prompt = _prompt_for(settings)
    translator = _make_translator(settings, emit)
    diarizer: speakers_mod.Diarizer | None = None
    # Tách audio của video kế tiếp ngay trong lúc GPU còn đang bận với video
    # hiện tại, để CPU và GPU không phải chờ nhau.
    extractor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="extract")
    pending: dict[int, Future] = {}

    def schedule(index: int) -> None:
        if not use_ocr and 0 <= index < len(todo) and index not in pending:
            job = todo[index]
            wav = temp_dir / f"{index:05d}.wav"
            pending[index] = extractor.submit(audio_mod.extract_audio, job.video, wav)

    # Bật "Nhận dạng hết rồi mới dịch": vòng 1 chỉ nhận dạng ra .stt, trả model
    # nhận dạng khỏi card, vòng 2 mới dịch. LLM trên máy có thêm VRAM để chạy.
    two_phase = settings.ai_after_all and translator is not None
    recognized: list[tuple[Job, list[Cue], str | None, float]] = []

    try:
        # Nạp trong try để model nhận dạng vẫn được trả khỏi card nếu có gì hỏng.
        diarizer = _load_diarizer(settings, emit, translating=translator is not None)
        schedule(0)
        for index, job in enumerate(todo):
            if cancel.is_set():
                summary.cancelled = True
                break

            schedule(index + 1)
            emit(Event(
                kind="file_start", index=index + 1, total=len(todo),
                path=job.video, message=job.video.name,
            ))
            started = time.monotonic()

            try:
                cues, detected = _recognize(
                    job, index, pending, transcriber, settings, prompt, emit, cancel, diarizer)
                if two_phase:
                    recognized.append((job, cues, detected, time.monotonic() - started))
                    emit(Event(kind="recognized", index=index + 1, total=len(todo),
                               path=job.video, cues=len(cues), message=(
                                   f"{job.stt.name} - {len(cues)} khối, chờ dịch "
                                   f"· {_elapsed(started)}")))
                    continue
                line, cue_count, translated = _finish_one(
                    job, index, cues, detected, translator, settings, emit, cancel, started)
            except Cancelled:
                summary.cancelled = True
                break
            except OutOfMemoryError:
                raise
            except Exception as exc:
                summary.failed.append((job.video, str(exc)))
                emit(Event(
                    kind="file_done", index=index + 1, total=len(todo), path=job.video,
                    level="error", message=f"Lỗi: {exc}",
                ))
                continue

            summary.done.append(job.video)
            emit(Event(
                kind="file_done", index=index + 1, total=len(todo), path=job.video,
                level="success", message=line, cues=cue_count, translated=translated,
            ))

        if recognized and not summary.cancelled:
            _release(transcriber, len(recognized), use_ocr, emit)
            if diarizer is not None:
                diarizer.unload()
            _translate_recognized(recognized, translator, settings, emit, cancel, summary)
    finally:
        for future in pending.values():
            future.cancel()
        extractor.shutdown(wait=False, cancel_futures=True)
        transcriber.unload()
        if diarizer is not None:
            diarizer.unload()
        shutil.rmtree(temp_dir, ignore_errors=True)

    emit(Event(kind="finished", level=_outcome_level(summary), message=(
        f"{'Đã dừng' if summary.cancelled else 'Hoàn tất'}. "
        f"Xong {len(summary.done)}, bỏ qua {len(summary.skipped)}, "
        f"lỗi {len(summary.failed)}. Tổng thời gian {_elapsed(started)}."
    )))
    return summary


def _load_transcriber(settings: Settings, emit: Emit) -> Transcriber:
    """Dựng và nạp model Whisper, báo lên nhật ký đang chạy trên thiết bị nào."""
    model_dir = resolve_model_dir(settings.model_dir)
    transcriber = Transcriber(
        model_name=settings.model,
        device=settings.device,
        compute_type=settings.compute_type,
        batch_size=settings.batch_size,
        beam_size=settings.beam_size,
        vad_filter=settings.vad_filter,
        model_dir=model_dir,
        gap_fill=settings.vad_gap_fill,
    )

    if not transcriber.supports_language(settings.language):
        raise TranscriptionError(
            f"Model '{settings.model}' chỉ hiểu tiếng Anh. "
            f"Hãy chọn 'large-v3' cho ngôn ngữ này."
        )

    device_label = f"{transcriber.device} / {transcriber.compute_type}"
    # Chỉ nhắc tên card khi thật sự chạy trên nó.
    card = gpu.gpu_name() if transcriber.device == "cuda" else None
    emit(Event(
        kind="log",
        message=(
            f"Đang nạp model {settings.model} ({device_label})"
            + (f" trên {card}" if card else "")
            + ". Lần đầu sẽ mất vài phút để tải model về."
        ),
    ))
    emit(Event(kind="log", message=f"Model lưu tại: {model_dir}"))
    transcriber.load()
    emit(Event(kind="log", message="Đã nạp xong model.", level="success"))
    if settings.vocal_separation:
        transcriber.separator = _load_separator(model_dir, emit)
    return transcriber


def _load_separator(model_dir: str | Path, emit: Emit) -> "separator_mod.VocalSeparator | None":
    """Nạp model tách nền. Không nạp được thì báo rồi nhận dạng bản gốc như thường."""
    if not separator_mod.available():
        emit(Event(kind="log", level="warn", message=(
            "Đã bật Tách nền nhưng chưa cài thư viện. " + separator_mod.INSTALL_HINT
            + " Lần này nhận dạng bản gốc.")))
        return None
    folder = Path(model_dir) / SEPARATION_FOLDER
    emit(Event(kind="log", message=(
        f"Đang nạp model tách nền BS-RoFormer tại {folder}. "
        "Lần đầu sẽ tải về khoảng 640 MB.")))
    separator = separator_mod.VocalSeparator(folder)
    try:
        separator.load()
    except Exception as exc:
        emit(Event(kind="log", level="warn",
                   message=f"Không nạp được model tách nền: {exc} Lần này nhận dạng bản gốc."))
        return None
    return separator


def _wants_speakers(settings: Settings, translating: bool) -> bool:
    """Nhãn người nói có dùng vào đâu không: cho AI dịch, hoặc cho trình phát."""
    return settings.speaker_detection and (translating or settings.speaker_export)


def _load_diarizer(settings: Settings, emit: Emit,
                   translating: bool) -> "speakers_mod.Diarizer | None":
    """Nạp pyannote. Không nạp được thì chỉ cảnh báo: video vẫn làm như thường."""
    if not _wants_speakers(settings, translating):
        return None
    if not speakers_mod.available():
        emit(Event(kind="log", level="warn", message=(
            "Chưa cài thư viện nhận người nói, lần này không có nhãn người nói. "
            + speakers_mod.INSTALL_HINT)))
        return None
    folder = Path(resolve_model_dir(settings.model_dir)) / speakers_mod.MODEL_FOLDER
    diarizer = speakers_mod.Diarizer(
        folder, log=lambda message: emit(Event(kind="log", message=message)))
    try:
        diarizer.load()
    except Exception as exc:
        emit(Event(kind="log", level="warn", message=(
            f"Không nạp được model nhận người nói: {exc} Lần này không có nhãn.")))
        return None
    message = f"Nhận người nói bằng pyannote ({diarizer.device})."
    if diarizer.device == "cpu":
        message += " Không thấy GPU nên chạy bằng CPU, chậm hơn."
    emit(Event(kind="log", message=message))
    return diarizer


def _detect_speakers(
    diarizer: "speakers_mod.Diarizer",
    video: Path,
    cues: list[Cue],
    emit: Emit,
    wav: Path | None = None,
) -> "speakers_mod.SpeakerMap | None":
    """Nhận người nói cho một video rồi ghi <video>.speakers.json.

    Không có ``wav`` thì tự tách audio ra thư mục tạm. Lỗi gì cũng chỉ cảnh báo
    và trả None: nhãn người nói không bao giờ được làm hỏng một video.
    """
    started = time.monotonic()
    work: Path | None = None
    try:
        if wav is None:
            work = Path(tempfile.mkdtemp(prefix="videoocr_nguoinoi_"))
            wav = audio_mod.extract_audio(video, work / "audio.wav")
        smap = diarizer.detect(Path(wav), cues)
        speakers_mod.save_file(speakers_mod.path_for(video), smap, cues)
    except Exception as exc:
        emit(Event(kind="log", level="warn",
                   message=f"Không nhận được người nói ({video.name}): {exc}"))
        return None
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    emit(Event(kind="log", message=f"Người nói: {smap.describe()} · {_elapsed(started)}"))
    return smap


@dataclass(frozen=True)
class _SubtitleSource:
    """Phụ đề có sẵn của một video: file cạnh video, hoặc một track nhúng trong video."""

    target: Path                                      # file .speakers.json sẽ ghi
    file: Path | None = None
    track: "audio_mod.SubtitleTrack | None" = None

    @property
    def name(self) -> str:
        if self.file is not None:
            return self.file.name
        language = f", {self.track.language}" if self.track.language else ""
        return f"phụ đề nhúng số {self.track.place}{language}"


def _is_vietnamese(language: str | None) -> bool:
    return (language or "").lower().split("-")[0] in ("vi", "vie")


def _side_subtitle(video: Path) -> Path | None:
    """phim.srt, không có thì phim.<ngôn ngữ>.srt (ưu tiên tiếng Việt), rồi phim.stt."""
    exact = video.with_suffix(".srt")
    if has_subtitle(exact):
        return exact
    prefix = video.stem.lower() + "."
    tagged = []
    for path in video.parent.iterdir():
        name = path.name.lower()
        if name.startswith(prefix) and name.endswith(".srt"):
            tag = name[len(prefix):-len(".srt")]
            if speakers_mod.LANGUAGE_TAG.fullmatch(tag) and has_subtitle(path):
                tagged.append((not _is_vietnamese(tag), name, path))
    if tagged:
        return min(tagged)[2]
    source = stt_path_for(video)
    return source if has_subtitle(source) else None


def _subtitle_source(video: Path) -> _SubtitleSource | None:
    """Phụ đề có sẵn để lấy mốc câu, None khi không có phụ đề dạng chữ nào.

    Track nhúng: ưu tiên tiếng Việt, rồi track đầy đủ (không phải track "forced"
    chỉ dịch vài câu tiếng nước ngoài), rồi theo thứ tự trong file.
    """
    side = _side_subtitle(video)
    if side is not None:
        return _SubtitleSource(speakers_mod.path_for(video), file=side)
    tracks = [t for t in audio_mod.subtitle_tracks(video) if t.is_text]
    if not tracks:
        return None
    track = min(tracks, key=lambda t: (not _is_vietnamese(t.language), t.forced, t.place))
    return _SubtitleSource(
        speakers_mod.path_for_track(video, track.place, track.language), track=track)


def label_speakers(
    settings: Settings,
    emit: Emit = _noop,
    cancel: threading.Event | None = None,
    videos: list[Path] | None = None,
) -> Summary:
    """Chỉ nhận người nói cho phụ đề có sẵn rồi ghi .speakers.json cho trình phát.

    Không nhận dạng lời nói, không dịch, không đụng vào file phụ đề. Hai ô nhận
    người nói trong cài đặt không ảnh hưởng: gọi hàm này là đã muốn có file.
    """
    cancel = cancel or threading.Event()
    summary = Summary()
    started = time.monotonic()

    root = Path(settings.input_dir).expanduser()
    if not root.is_dir():
        raise NotADirectoryError(f"Không tìm thấy thư mục: {root}")

    todo: list[tuple[Path, _SubtitleSource]] = []
    without: list[Path] = []
    for video in _videos(root, settings, videos):
        if cancel.is_set():
            break
        source = _subtitle_source(video)
        if source is None:
            without.append(video)
        elif has_subtitle(source.target) and not settings.overwrite:
            summary.skipped.append(video)
        else:
            todo.append((video, source))

    emit(Event(kind="scan", total=len(todo), message=(
        f"{len(todo)} video cần nhận người nói, {len(summary.skipped)} đã có file người nói, "
        f"{len(without)} không có phụ đề dạng chữ.")))
    for video in without:
        emit(Event(kind="log", level="warn", message=(
            f"Bỏ qua {video.name}: không có .srt, .stt hay phụ đề chữ nhúng trong phim.")))
    summary.skipped.extend(without)

    diarizer: speakers_mod.Diarizer | None = None
    if todo and not cancel.is_set():
        diarizer = _load_diarizer(replace(settings, speaker_detection=True), emit,
                                  translating=True)
        if diarizer is None:
            emit(Event(kind="finished", level="error",
                       message="Không nhận được người nói vì chưa nạp được pyannote."))
            return summary

    try:
        for index, (video, source) in enumerate(todo, start=1):
            if cancel.is_set():
                break
            emit(Event(kind="file_start", index=index, total=len(todo), path=video,
                       message=video.name, stage="speakers"))
            file_started = time.monotonic()
            try:
                smap, count = _label_one(diarizer, video, source)
            except Exception as exc:
                summary.failed.append((video, str(exc)))
                emit(Event(kind="file_done", index=index, total=len(todo), path=video,
                           level="error", stage="speakers", message=f"{video.name}: {exc}"))
                continue
            summary.done.append(video)
            emit(Event(kind="file_done", index=index, total=len(todo), path=video,
                       level="success", cues=count, stage="speakers", message=(
                           f"{source.target.name} - {count} khối từ {source.name}, "
                           f"{smap.describe()} · {_elapsed(file_started)}")))
    finally:
        if diarizer is not None:
            diarizer.unload()

    summary.cancelled = cancel.is_set()
    emit(Event(kind="finished", level=_outcome_level(summary), message=(
        f"{'Đã dừng' if summary.cancelled else 'Nhận người nói xong'}. "
        f"Xong {len(summary.done)}, bỏ qua {len(summary.skipped)}, "
        f"lỗi {len(summary.failed)}. Tổng thời gian {_elapsed(started)}.")))
    return summary


def _label_one(diarizer: "speakers_mod.Diarizer", video: Path,
               source: _SubtitleSource) -> "tuple[speakers_mod.SpeakerMap, int]":
    """Nhận người nói cho một video có sẵn phụ đề. Trả nhãn và số câu; lỗi thì ném ra."""
    work = Path(tempfile.mkdtemp(prefix="videoocr_nguoinoi_"))
    try:
        file, track = source.file, None
        if source.track is not None:
            file = audio_mod.extract_subtitle(video, source.track, work / "phude.srt")
            track = {"index": source.track.place, "language": source.track.language,
                     "codec": source.track.codec}
        # Chỉ cần mốc giờ, nên file bảng mã nào cũng dùng được.
        cues = parse_srt(transcript.decode_text(file.read_bytes()))
        if not cues:
            raise ValueError(f"{source.name} không có câu nào")
        smap = diarizer.detect(audio_mod.extract_audio(video, work / "audio.wav"), cues)
        speakers_mod.save_file(source.target, smap, cues, track=track)
        return smap, len(cues)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _drop_speaker_file(video: Path, emit: Emit) -> None:
    """Xoá file nhãn của video. File bị khoá thì chỉ cảnh báo, không làm hỏng video."""
    path = speakers_mod.path_for(video)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        emit(Event(kind="log", level="warn", message=f"Không xoá được {path.name}: {exc}"))


def _settle_speakers(video: Path, settings: Settings, emit: Emit) -> None:
    """.stt vừa bị xoá hoặc vừa thành .srt: không giữ cho trình phát thì xoá file nhãn."""
    if not settings.speaker_export:
        _drop_speaker_file(video, emit)


def _saved_speakers(video: Path, cues: list[Cue],
                    settings: Settings) -> "speakers_mod.SpeakerMap | None":
    """Nhãn đã lưu, chỉ khi đang bật nhận người nói (tắt ô là không gửi nhãn cho AI)."""
    if not settings.speaker_detection:
        return None
    return speakers_mod.load_file(speakers_mod.path_for(video), cues)


def translate_existing(
    settings: Settings,
    emit: Emit = _noop,
    cancel: threading.Event | None = None,
    videos: list[Path] | None = None,
) -> Summary:
    """Dịch các bản nguyên ngữ .stt đã có mà không nhận dạng lại.

    Dùng cho những video mà lần chạy trước đã nhận dạng xong nhưng phần dịch
    còn dở, hoặc khi bạn muốn dịch lại với hướng dẫn xưng hô khác.
    """
    cancel = cancel or threading.Event()
    summary = Summary()
    started = time.monotonic()

    root = Path(settings.input_dir).expanduser()
    if not root.is_dir():
        raise NotADirectoryError(f"Không tìm thấy thư mục: {root}")

    videos = _videos(root, settings, videos)
    todo: list[tuple[Path, Path, Path]] = []
    for video in videos:
        source = stt_path_for(video)
        target = video.with_suffix(".srt")
        if not has_subtitle(source):
            continue
        if has_subtitle(target) and not settings.overwrite:
            summary.skipped.append(video)
        else:
            todo.append((video, source, target))

    emit(Event(kind="scan", total=len(todo), message=(
        f"{len(todo)} bản nguyên ngữ cần dịch, "
        f"{len(summary.skipped)} đã có phụ đề tiếng Việt."
    )))
    if not todo:
        emit(Event(kind="finished", level="info", message=(
            "Không có bản nguyên ngữ nào cần dịch. "
            "Nhận dạng trước để có file .stt, rồi mới dịch được."
        )))
        return summary

    forced = replace(settings, translate_enabled=True)
    translator = _make_translator(forced, emit)
    if translator is None:
        emit(Event(kind="finished", level="error",
                   message="Không dịch được vì thiếu API key hợp lệ."))
        return summary

    if _wants_speakers(settings, True):
        _label_missing(todo, settings, emit, cancel)
        if cancel.is_set():
            summary.cancelled = True

    for index, (video, source, target) in enumerate(todo):
        if cancel.is_set():
            summary.cancelled = True
            break

        emit(Event(kind="file_start", index=index + 1, total=len(todo),
                   path=video, message=source.name, stage="translate"))
        file_started = time.monotonic()
        try:
            found = None
            cues = parse_srt(source.read_text(encoding=SRT_ENCODING))
            if cues:
                found = _saved_speakers(video, cues, settings)
            count = _translate_srt(source, target, translator, settings, emit, cancel,
                                   speakers=found)
            if not settings.keep_stt:
                source.unlink(missing_ok=True)
                _settle_speakers(video, settings, emit)
        except Cancelled:
            summary.cancelled = True
            break
        except Exception as exc:
            summary.failed.append((video, str(exc)))
            emit(Event(kind="file_done", index=index + 1, total=len(todo), path=video,
                       level="error", message=f"Lỗi: {exc}",
                       stage="translate", translated="failed"))
            continue

        summary.done.append(video)
        emit(Event(kind="file_done", index=index + 1, total=len(todo), path=video,
                   level="success", cues=count, translated="done", stage="translate",
                   message=f"{target.name} - {count} khối đã dịch · {_elapsed(file_started)}"))

    emit(Event(kind="log", message=f"Tình trạng AI: {translator.key_report()}"))
    level = _outcome_level(summary)
    emit(Event(kind="finished", level=level, message=(
        f"{'Đã dừng' if summary.cancelled else 'Dịch xong'}. "
        f"Xong {len(summary.done)}, bỏ qua {len(summary.skipped)}, "
        f"lỗi {len(summary.failed)}. Tổng thời gian {_elapsed(started)}."
    )))
    return summary


def _label_missing(
    todo: list[tuple[Path, Path, Path]],
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
) -> None:
    """Nhận người nói cho các .stt chưa có file nhãn, trước khi dịch.

    Làm hết một lượt rồi trả pyannote khỏi card, để AI dịch (nhất là LLM trên
    máy) có đủ VRAM. Model chỉ được nạp khi thật sự có video cần.
    """
    diarizer: speakers_mod.Diarizer | None = None
    try:
        for video, source, _ in todo:
            if cancel.is_set():
                return
            try:
                cues = parse_srt(source.read_text(encoding=SRT_ENCODING))
            except OSError:
                continue
            if not cues or speakers_mod.load_file(speakers_mod.path_for(video), cues):
                continue
            if diarizer is None:
                diarizer = _load_diarizer(settings, emit, translating=True)
                if diarizer is None:
                    return
            _detect_speakers(diarizer, video, cues, emit)
    finally:
        if diarizer is not None:
            diarizer.unload()


def _release(model, count: int, use_ocr: bool, emit: Emit) -> None:
    """Trả model nhận dạng khỏi card trước khi AI dịch hay biên tập."""
    model.unload()
    gc.collect()
    name = "model OCR" if use_ocr else "Whisper"
    emit(Event(kind="log", level="success", message=(
        f"Đã nhận dạng xong {count} video. Trả {name} khỏi card để AI chạy.")))


def _translate_recognized(
    recognized: list[tuple[Job, list[Cue], str | None, float]],
    translator: GeminiTranslator | None,
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
    summary: "Summary",
) -> None:
    """Vòng 2 của "Nhận dạng hết rồi mới dịch": dịch các .stt vừa làm."""
    total = len(recognized)
    emit(Event(kind="scan", total=total, message=f"Bắt đầu dịch {total} file."))
    for number, (job, cues, detected, spent) in enumerate(recognized, start=1):
        if cancel.is_set():
            summary.cancelled = True
            return
        emit(Event(kind="file_start", index=number, total=total, path=job.video,
                   message=job.stt.name, stage="translate"))
        # Tính cả thời gian nhận dạng ở vòng 1 vào dòng tổng kết.
        started = time.monotonic() - spent
        try:
            line, count, translated = _finish_one(
                job, number - 1, cues, detected, translator, settings, emit, cancel, started)
        except Cancelled:
            summary.cancelled = True
            return
        except Exception as exc:
            summary.failed.append((job.video, str(exc)))
            emit(Event(kind="file_done", index=number, total=total, path=job.video,
                       level="error", stage="translate", message=f"Lỗi: {exc}"))
            continue
        summary.done.append(job.video)
        emit(Event(kind="file_done", index=number, total=total, path=job.video,
                   level="success", stage="translate", message=line, cues=count,
                   translated=translated))


def _recognize(
    job: Job,
    index: int,
    pending: dict[int, Future],
    transcriber: Transcriber,
    settings: Settings,
    prompt: str | None,
    emit: Emit,
    cancel: threading.Event,
    diarizer: "speakers_mod.Diarizer | None" = None,
) -> tuple[list[Cue], str | None]:
    """Nửa đầu của một video: nhận dạng (hoặc đọc chữ trên hình) ra .stt."""
    if job.needs_transcribe:
        if settings.subtitle_source == "ocr":
            cues = _ocr_one(job, index, transcriber, settings, emit, cancel)
            detected = settings.language
            found = (_detect_speakers(diarizer, job.video, cues, emit)
                     if diarizer is not None and not cancel.is_set() else None)
        else:
            cues, detected, found = _transcribe_one(
                job, index, pending, transcriber, settings, prompt, emit, cancel, diarizer)
        if found is None:
            # .stt mới mà lần này không có nhãn: file nhãn cũ (nếu có) đã lệch.
            _drop_speaker_file(job.video, emit)
        _write_srt(cues, job.stt)
    else:
        # Lần chạy trước đã nhận dạng xong, chỉ dở ở bước sau. Đừng bắt GPU
        # làm lại phần nặng nhất.
        cues = parse_srt(job.stt.read_text(encoding=SRT_ENCODING))
        detected = settings.language
        emit(Event(kind="log", message=(
            f"Dùng lại {job.stt.name} từ lần chạy trước, không nhận dạng lại."
        )))
        if (diarizer is not None and not cancel.is_set()
                and not speakers_mod.path_for(job.video).exists()):
            wav = None
            future = pending.pop(index, None)
            if future is not None:
                try:
                    wav = Path(future.result())
                except Exception:
                    wav = None
            try:
                _detect_speakers(diarizer, job.video, cues, emit, wav=wav)
            finally:
                if wav is not None:
                    wav.unlink(missing_ok=True)

    emit(Event(kind="file_progress", index=index + 1, path=job.video, progress=1.0))
    return cues, detected


def _finish_one(
    job: Job,
    index: int,
    cues: list[Cue],
    detected: str | None,
    translator: GeminiTranslator | None,
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
    started: float,
) -> tuple[str, int, str]:
    """Nửa sau: dịch .stt ra .srt, hoặc đưa .stt lên thành .srt khi không dịch.

    Trả về (dòng tóm tắt để ghi log, số khối phụ đề, kết quả phần dịch).
    """
    count = len(cues)
    translated = ""

    if translator is None:
        # Không dịch thì bản nguyên ngữ chính là bản cuối cùng.
        _promote(job.stt, job.srt, cues)
        _settle_speakers(job.video, settings, emit)
        line = f"{job.srt.name} - {count} khối ({detected or 'không rõ'})"
    else:
        emit(Event(kind="translating", index=index + 1, path=job.video,
                   message=f"Đang dịch {job.stt.name} sang tiếng Việt..."))
        try:
            found = _saved_speakers(job.video, cues, settings)
            _translate_srt(job.stt, job.srt, translator, settings, emit, cancel, speakers=found)
            translated = "done"
            line = f"{job.srt.name} - {count} khối, đã dịch từ {detected or 'không rõ'}"
            if not settings.keep_stt:
                job.stt.unlink(missing_ok=True)
                _settle_speakers(job.video, settings, emit)
        except Cancelled:
            raise
        except Exception as exc:
            # Dịch hỏng thì bản nguyên ngữ vẫn còn nguyên trong .stt, chạy lại
            # là dịch tiếp được mà không phải nhận dạng lại từ đầu.
            translated = "failed"
            emit(Event(kind="log", level="warn",
                       message=f"Dịch {job.stt.name} không xong: {exc}"))
            line = f"{job.stt.name} - {count} khối, CHƯA dịch được"

    return f"{line} · {_elapsed(started)}", count, translated


def _transcribe_one(
    job: Job,
    index: int,
    pending: dict[int, Future],
    transcriber: Transcriber,
    settings: Settings,
    prompt: str | None,
    emit: Emit,
    cancel: threading.Event,
    diarizer: "speakers_mod.Diarizer | None" = None,
) -> tuple[list[Cue], str | None, "speakers_mod.SpeakerMap | None"]:
    """Tách audio, nhận dạng, dựng các khối phụ đề nguyên ngữ.

    Có ``diarizer`` thì nhận người nói trên chính WAV gốc trước khi xoá nó.
    """
    future = pending.pop(index, None)
    if future is None:
        raise RuntimeError("Không tách được audio.")
    wav = Path(future.result())

    duration = audio_mod.probe_duration(job.video)

    def report(position: float) -> None:
        if cancel.is_set():
            raise Cancelled()
        if duration > 0:
            emit(Event(
                kind="file_progress", index=index + 1, path=job.video,
                progress=min(position / duration, 1.0),
            ))

    source = wav
    separator = getattr(transcriber, "separator", None)
    try:
        if separator is not None:
            if cancel.is_set():
                raise Cancelled()
            emit(Event(kind="log", message=f"Đang tách giọng khỏi nhạc nền: {job.video.name}"))
            try:
                source = separator.separate(job.video, wav.with_name(f"{wav.stem}_giong.wav"))
            except separator_mod.SeparationError as exc:
                emit(Event(kind="log", level="warn", message=f"{exc} Nhận dạng bản gốc."))
        if settings.language:
            _check_language(transcriber, source, settings.language, job.video, emit)
        words, detected = transcriber.transcribe(
            source, language=settings.language, initial_prompt=prompt, on_progress=report,
        )
        cues = _build_subtitle(words, detected, settings)
        if not cues:
            raise RuntimeError("Không nhận ra câu thoại nào (video có thể không có tiếng nói).")
        found = None
        # Đã bấm Dừng thì bỏ qua nhận người nói nhưng vẫn trả câu về để ghi .stt:
        # lần sau chạy tiếp không phải nghe lại, và nhận người nói ở nhánh dùng lại .stt.
        if diarizer is not None and not cancel.is_set():
            found = _detect_speakers(diarizer, job.video, cues, emit, wav=wav)
    finally:
        wav.unlink(missing_ok=True)
        if source != wav:
            source.unlink(missing_ok=True)
    return cues, detected, found


# Chắc chắn từ mức này trở lên mới cảnh báo, để nhạc nền hay câu lẫn tiếng khác không báo nhầm.
LANGUAGE_WARN_PROBABILITY = 0.7
# Những mã Whisper có thể trả về cho cùng một lựa chọn trong app.
_SAME_LANGUAGE = {"yue": "zh"}


def _language_name(code: str) -> str:
    for label, value in LANGUAGES:
        if value == code:
            # "English (Tiếng Anh)" thành "Tiếng Anh"; "Tiếng Việt" giữ nguyên.
            return label[label.find("(") + 1:-1] if "(" in label else label
    return code


def _check_language(transcriber, wav: Path, chosen: str, video: Path, emit: Emit) -> None:
    """Cảnh báo khi đầu video nghe như một tiếng khác hẳn tiếng đang chọn.

    Chọn sai ngôn ngữ thì Whisper bị ép nghe thành tiếng đó: bỏ sót câu, nghe sai
    chữ (tên "Hsin" thành 新娘), và bản dịch hỏng theo.
    """
    detect = getattr(transcriber, "detect_language", None)
    if detect is None:
        return
    found = detect(wav)
    if not found:
        return
    heard, probability = found
    heard = _SAME_LANGUAGE.get(heard, heard)
    if heard == chosen or probability < LANGUAGE_WARN_PROBABILITY:
        return
    emit(Event(kind="log", level="warn", message=(
        f"{video.name}: nghe như {_language_name(heard)} ({probability:.0%}) nhưng ô "
        f"Ngôn ngữ nói đang là {_language_name(chosen)}. Chọn sai thì Whisper bỏ sót câu "
        "và nghe sai chữ: nên dừng lại, đổi ngôn ngữ rồi chạy lại.")))


def _load_reader(settings: Settings, emit: Emit) -> "ocr_mod.SubtitleReader":
    """Nạp RapidOCR để đọc phụ đề in trên hình."""
    if not ocr_mod.available():
        raise RuntimeError("Chưa cài RapidOCR. " + ocr_mod.INSTALL_HINT)
    region = ocr_mod.Region.from_list(settings.ocr_region)
    emit(Event(kind="log", message=(
        f"Đọc phụ đề trên hình bằng RapidOCR, vùng {region.describe()}. "
        "Lần đầu sẽ tải model OCR về (vài chục MB).")))
    reader = ocr_mod.SubtitleReader(settings.language)
    reader.load()
    if reader.note:
        emit(Event(kind="log", level="warn", message=reader.note))
    if reader.device == "cuda":
        emit(Event(kind="log", level="success", message="Đọc chữ bằng GPU (CUDA)."))
    else:
        emit(Event(kind="log", message=(
            "Đọc chữ bằng CPU. Có card NVIDIA thì chạy setup_gpu.bat để đọc bằng GPU, "
            "nhanh gấp khoảng 4 lần.")))
    return reader


def _ocr_one(
    job: Job,
    index: int,
    reader: "ocr_mod.SubtitleReader",
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
) -> list[Cue]:
    """Đọc phụ đề in trên hình của một video thành các khối nguyên ngữ."""
    duration = audio_mod.probe_duration(job.video)

    def report(position: float) -> None:
        if cancel.is_set():
            raise Cancelled()
        if duration > 0:
            emit(Event(kind="file_progress", index=index + 1, path=job.video,
                       progress=min(position / duration, 1.0)))

    region = ocr_mod.Region.from_list(settings.ocr_region)
    cues = _finish_cues(reader.read(job.video, region, on_progress=report),
                        settings.language, settings)
    if not cues:
        raise RuntimeError("Không đọc được dòng phụ đề nào. Xem lại vùng phụ đề, "
                           "hoặc ngôn ngữ đang chọn có khớp chữ trên hình không.")
    return cues


def _promote(stt: Path, srt: Path, cues: list[Cue]) -> None:
    """Đưa bản nguyên ngữ lên thành bản cuối cùng khi không dịch."""
    try:
        _replace_with_retry(stt, srt)
    except OSError:
        # Đổi tên hỏng thì ghi lại nội dung, miễn sao có file cuối cùng.
        _write_srt(cues, srt)
        stt.unlink(missing_ok=True)


# ===== Chế độ văn bản: video -> .txt -> AI biên tập -> .docx ================

def _make_editor(settings: Settings, emit: Emit) -> DocumentEditor:
    """Bộ biên tập dùng chung AI với phần dịch phụ đề (Gemini hoặc LLM trên máy)."""
    if _uses_local_ai(settings):
        client = LocalClient(base_url=settings.local_url, model=settings.local_model)
        emit(Event(kind="log", mode="docx", message=f"AI biên tập bằng {client.describe()}."))
        # Model trên máy để ngữ cảnh ngắn, gửi mỗi lần ít chữ hơn.
        return DocumentEditor(client, notes=settings.doc_notes, chunk_chars=EDIT_CHUNK_CHARS)
    client = GeminiClient(keys=settings.gemini_keys, model=settings.gemini_model)
    emit(Event(kind="log", mode="docx", message=(
        f"AI biên tập bằng {client.model}, {len(client.pool)} API key."
    )))
    return DocumentEditor(client, notes=settings.doc_notes)


def _doc_lines(cues: list[Cue]) -> list[str]:
    lines = transcript.cues_to_lines(cues)
    if not lines:
        raise RuntimeError("Không nhận ra câu nói nào (video có thể không có tiếng nói).")
    return lines


def _make_document(
    job: DocJob,
    lines: list[str],
    editor: DocumentEditor,
    settings: Settings,
    emit: Emit,
    cancel: threading.Event,
    index: int,
    start: float,
    paragraphs: list[str] | None = None,
    title_hint: str = "",
) -> int:
    """Biên tập bản chép lời, tóm tắt, dàn trang, rồi ghi .docx. Trả về số đoạn văn.

    ``paragraphs``: bài đã biên tập sẵn (lấy từ file .docx) - bỏ bước biên tập,
    chỉ tóm tắt và dàn trang lại. ``title_hint``: tiêu đề cũ, dùng khi không tóm tắt.

    ``start`` là phần tiến độ của file đã dùng cho bước nhận dạng; phần còn lại
    chia cho biên tập và tóm tắt.
    """
    def log(message: str, level: str) -> None:
        emit(Event(kind="log", message=message, level=level, mode="docx"))

    def progress(fraction: float) -> None:
        emit(Event(kind="file_progress", index=index, path=job.video, mode="docx",
                   progress=start + (1 - start) * min(fraction, 1.0)))

    def stage(name: str, message: str) -> None:
        emit(Event(kind="stage", stage=name, index=index, path=job.video,
                   mode="docx", message=message))

    # Bài ngắn: một lượt AI làm cả biên tập, tóm tắt và dàn trang. Bài dài: biên
    # tập từng phần, rồi một lượt chung cho tóm tắt và dàn trang (bước 5).
    want_summary, want_layout = settings.doc_summary, settings.doc_magazine
    extras_sent = []

    def before_extras() -> None:
        extras_sent.append(True)
        progress(0.8)
        if want_summary:
            stage("summary", "AI đang tóm tắt ý chính và dàn trang…" if want_layout
                  else "AI đang tóm tắt ý chính…")
        else:
            stage("edit", "AI đang dàn trang: chia mục, chọn câu trích…")

    if paragraphs is not None:
        stage("edit", f"Lấy {len(paragraphs)} đoạn từ {job.video.name}, bỏ qua bước biên tập.")
        summary, layout = editor.complete(paragraphs, want_summary, want_layout, log=log,
                                          on_extras=before_extras)
    else:
        stage("edit", f"AI đang biên tập {len(lines)} câu…")
        paragraphs, summary, layout = editor.edit_full(
            lines, summary=want_summary, layout=want_layout, log=log,
            should_cancel=cancel.is_set,
            on_progress=lambda done, total: progress(0.75 * done / total),
            on_extras=before_extras)
    if cancel.is_set():
        raise Cancelled()
    if not paragraphs:
        raise TranslationError("AI không trả về đoạn văn nào.")
    if want_summary and not extras_sent:
        stage("summary", "Đã tóm tắt cùng lượt biên tập.")
    if layout is not None and (layout.headings or layout.quotes):
        log(f"Dàn trang: {len(layout.headings)} mục, {len(layout.quotes)} câu trích.", "info")
    progress(0.95)

    stage("docx", f"Đang ghi {job.docx.name}…")
    title = (summary.title if summary and summary.title
             else title_hint or title_from_filename(job.video))
    duration = audio_mod.probe_duration(job.video) if kind_of(job.video) == "video" else 0
    info = DocInfo(
        title=title,
        source=job.video.name,
        duration=format_duration(duration) if duration > 0 else "",
        model=editor.client.model,
    )
    _write_binary(render_docx(info, paragraphs, summary, layout=layout,
                              magazine=settings.doc_magazine), job.docx)
    progress(1.0)
    return len(paragraphs)


def run_documents(
    settings: Settings,
    emit: Emit = _noop,
    cancel: threading.Event | None = None,
    from_text: bool = False,
    videos: list[Path] | None = None,
) -> Summary:
    """Chép lời cả thư mục ra .txt, nhờ AI biên tập rồi xuất .docx.

    ``from_text=True``: không nhận dạng gì cả, chỉ biên tập lại từ các file
    .txt đã có - kể cả video đã có .docx. Dùng khi bạn sửa tay file .txt, đổi
    ghi chú thuật ngữ, hoặc muốn AI làm lại.
    """
    cancel = cancel or threading.Event()
    summary = Summary()
    started = time.monotonic()
    # Ngôn ngữ của chế độ văn bản tách riêng với phụ đề: mặc định là tiếng Việt.
    settings = replace(settings, language=settings.doc_language)

    root = Path(settings.input_dir).expanduser()
    if not root.is_dir():
        raise NotADirectoryError(f"Không tìm thấy thư mục: {root}")

    videos = _videos(root, settings, videos, documents=True)
    texts = sum(1 for v in videos if kind_of(v) != "video")
    found = f"{len(videos) - texts} video" + (f", {texts} file văn bản" if texts else "")
    if from_text:
        # File văn bản lẻ không cần nhận dạng, nên luôn làm lại được.
        todo = [doc_job_for(v) for v in videos
                if kind_of(v) != "video" or has_subtitle(txt_path_for(v))]
        skipped: list[Path] = []
        scan_message = f"{len(todo)} bản chép lời .txt sẽ được biên tập lại."
    else:
        todo, skipped = plan_documents(videos, overwrite=settings.overwrite)
        scan_message = (f"Tìm thấy {found}: {len(todo)} cần làm, "
                        f"{len(skipped)} bỏ qua vì đã có .docx.")
    summary.skipped.extend(skipped)
    emit(Event(kind="scan", total=len(todo), mode="docx", stage="scan",
               message=scan_message))

    if not todo:
        emit(Event(kind="finished", level="info", mode="docx", message=(
            "Không có file .txt nào để biên tập. Chạy Tạo tài liệu trước."
            if from_text else "Không có video nào cần làm.")))
        return summary

    try:
        editor = _make_editor(settings, emit)
    except TranslationError as exc:
        emit(Event(kind="finished", level="error", mode="docx",
                   message=f"Không biên tập được: {exc} Xem lại trang Mô hình AI."))
        return summary

    need_model = any(job.needs_transcribe for job in todo)
    transcriber: Transcriber | None = None
    temp_dir = Path(tempfile.mkdtemp(prefix="videoocr_"))
    extractor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="extract")
    pending: dict[int, Future] = {}

    def schedule(index: int) -> None:
        # Chỉ tách audio cho video thật sự phải nhận dạng.
        if 0 <= index < len(todo) and index not in pending and todo[index].needs_transcribe:
            wav = temp_dir / f"{index:05d}.wav"
            pending[index] = extractor.submit(audio_mod.extract_audio, todo[index].video, wav)

    try:
        if need_model:
            warning = gpu.check_driver()
            if warning:
                emit(Event(kind="log", message=warning, level="warn"))
            transcriber = _load_transcriber(settings, emit)

        def prepare(index: int, job: DocJob):
            """Lấy bản chép lời: nhận dạng ra .txt, hoặc đọc .txt/.docx có sẵn.

            Trả về (các dòng, mốc tiến độ bắt đầu biên tập, đoạn văn và tiêu đề
            của .docx nguồn); None nếu lỗi (đã ghi vào summary).
            """
            number = index + 1
            emit(Event(kind="file_start", index=number, total=len(todo), path=job.video,
                       message=job.video.name, mode="docx",
                       stage="transcribe" if job.needs_transcribe else "edit"))
            try:
                if job.needs_transcribe:
                    assert transcriber is not None
                    scaled = _scaled_progress(emit, 0.6)
                    cues, _, _ = _transcribe_one(job, index, pending, transcriber,
                                              settings, None, scaled, cancel)
                    lines = _doc_lines(cues)
                    emit(Event(kind="stage", stage="txt", index=number, path=job.video,
                               mode="docx", message=f"Ghi {job.txt.name}"))
                    _write_text(transcript.render_txt(lines), job.txt,
                                transcript.TXT_ENCODING)
                    return lines, 0.6, None, ""
                if job.source_docx is not None:
                    title_hint, paragraphs = read_docx(job.source_docx)
                    if not paragraphs:
                        raise RuntimeError(f"{job.source_docx.name} không có đoạn văn nào.")
                    return paragraphs, 0.0, paragraphs, title_hint
                lines = transcript.read_txt(job.txt)
                if not lines:
                    raise RuntimeError(f"{job.txt.name} trống.")
                return lines, 0.0, None, ""
            except (Cancelled, OutOfMemoryError):
                raise
            except Exception as exc:
                summary.failed.append((job.video, str(exc)))
                emit(Event(kind="file_done", index=number, total=len(todo), path=job.video,
                           level="error", mode="docx", stage="transcribe",
                           message=f"Lỗi: {exc}"))
                return None

        def finish(index: int, job: DocJob, prepared, file_started: float) -> None:
            """AI biên tập bản chép lời thành .docx."""
            number = index + 1
            lines, start, paragraphs, title_hint = prepared
            try:
                if job.source_docx is not None:
                    count = _make_document(job, lines, editor, settings, emit, cancel,
                                           number, start, paragraphs=paragraphs,
                                           title_hint=title_hint)
                else:
                    count = _make_document(job, lines, editor, settings, emit, cancel,
                                           number, start)
            except Cancelled:
                raise
            except Exception as exc:
                # Bản chép lời vẫn còn trong .txt; chạy lại là biên tập tiếp,
                # không phải nhận dạng lại.
                summary.failed.append((job.video, str(exc)))
                emit(Event(kind="file_done", index=number, total=len(todo), path=job.video,
                           level="error", mode="docx", stage="edit", cues=len(lines),
                           translated="failed",
                           message=(f"Chưa tạo được {job.docx.name}: {exc}"
                                    if job.source_docx is not None else
                                    f"{job.txt.name} đã có, nhưng chưa tạo được "
                                    f"{job.docx.name}: {exc}")))
                return
            summary.done.append(job.video)
            emit(Event(kind="file_done", index=number, total=len(todo), path=job.video,
                       level="success", mode="docx", stage="docx", cues=count,
                       translated="done", message=(
                           f"{job.docx.name} - " + (
                               f"{count} đoạn, đã tóm tắt và dàn trang lại"
                               if job.source_docx is not None
                               else f"{len(lines)} câu thành {count} đoạn")
                           + f" · {_elapsed(file_started)}")))

        # Bật "Nhận dạng hết rồi mới dịch": nhận dạng hết cả loạt, trả Whisper khỏi
        # card, rồi AI mới biên tập. Tắt thì làm xong từng video một như cũ.
        two_phase = settings.ai_after_all and transcriber is not None
        waiting: list[tuple[int, DocJob, tuple, float]] = []
        try:
            schedule(0)
            for index, job in enumerate(todo):
                if cancel.is_set():
                    summary.cancelled = True
                    break
                schedule(index + 1)
                file_started = time.monotonic()
                prepared = prepare(index, job)
                if prepared is None:
                    continue
                if two_phase:
                    waiting.append((index, job, prepared, file_started))
                else:
                    finish(index, job, prepared, file_started)

            if waiting and not summary.cancelled:
                transcribed = sum(1 for _, job, _, _ in waiting if job.needs_transcribe)
                _release(transcriber, transcribed, False, emit)
                for index, job, prepared, file_started in waiting:
                    if cancel.is_set():
                        summary.cancelled = True
                        break
                    emit(Event(kind="file_start", index=index + 1, total=len(todo),
                               path=job.video, message=job.video.name, mode="docx",
                               stage="edit"))
                    finish(index, job, prepared, file_started)
        except Cancelled:
            summary.cancelled = True
    finally:
        for future in pending.values():
            future.cancel()
        extractor.shutdown(wait=False, cancel_futures=True)
        if transcriber is not None:
            transcriber.unload()
        shutil.rmtree(temp_dir, ignore_errors=True)

    report = editor.report
    if report.retried or report.kept_raw:
        emit(Event(kind="log", level="warn", mode="docx", message=(
            f"AI phải làm lại {report.retried} phần; {report.kept_raw} phần giữ nguyên "
            f"bản chép lời vì AI sửa quá tay.")))
    emit(Event(kind="log", mode="docx", message=f"Tình trạng AI: {editor.client.key_report()}"))
    emit(Event(kind="finished", level=_outcome_level(summary), mode="docx", message=(
        f"{'Đã dừng' if summary.cancelled else 'Hoàn tất'}. "
        f"Xong {len(summary.done)}, bỏ qua {len(summary.skipped)}, "
        f"lỗi {len(summary.failed)}. Tổng thời gian {_elapsed(started)}."
    )))
    return summary


def _scaled_progress(emit: Emit, share: float) -> Emit:
    """Thu tiến độ nhận dạng (0..1) về phần ``share`` đầu của cả file."""
    def scaled(event: Event) -> None:
        if event.kind == "file_progress":
            event = replace(event, progress=event.progress * share, mode="docx")
        emit(event)
    return scaled
