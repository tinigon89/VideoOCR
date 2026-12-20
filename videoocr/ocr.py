"""Đọc phụ đề in sẵn trên hình (hardsub) bằng RapidOCR.

ffmpeg cắt sẵn vùng phụ đề của mỗi khung (FPS khung mỗi giây) rồi đẩy thẳng ảnh
thô qua pipe, nên không phải giải mã cả khung 4K trong Python. RapidOCR đọc chữ
từng khung; dòng không đúng thứ tiếng đang chọn bị bỏ (dòng dịch Bồ Đào Nha dưới
phụ đề Trung, chữ lẻ trên biển hiệu...). Các khung liền nhau có chữ giống nhau
được gộp thành một khối phụ đề.
"""

from __future__ import annotations

import importlib.util
import json
import queue
import re
import subprocess
import threading
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterator

from . import audio
from .subtitle import Cue, is_cjk_char

FPS = 2.0                 # số khung đọc mỗi giây
SHORT_SIDE = 1080         # thu khung về cỡ 1080p trước khi đọc, chữ vẫn đủ nét
DET_SIDE = 960            # cạnh dài tối đa khi dò chữ (mặc định RapidOCR phóng to, rất chậm)
MIN_SCORE = 0.75          # độ tin cậy tối thiểu của một dòng chữ
SAME_TEXT = 0.7           # độ giống để coi hai khung là cùng một câu
MIN_SAMPLES = 2           # chữ phải hiện ít nhất 2 khung liền (1 giây) mới tính
FLICKER = 1               # số khung mất chữ được bỏ qua giữa một câu
SINGLE_SCORE = 0.9        # dòng chỉ một chữ dễ là chữ nền, đòi tin cậy cao hơn
HEIGHT_RANGE = (0.6, 1.4) # so với cỡ chữ phụ đề phổ biến của cả video
_DASH = re.compile(r"[一—-]{2,}(?=[！？!?。，,…~～]|$)")
_LEADING = "？?！!，,。.、；;：:…·)）」』"

INSTALL_HINT = "Chạy setup.bat (hoặc pip install -r requirements.txt) để cài RapidOCR."

_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


class OCRError(RuntimeError):
    pass


def available() -> bool:
    return importlib.util.find_spec("rapidocr") is not None


def gpu_ready() -> bool:
    """Đã cài đủ để đọc chữ bằng GPU chưa: onnxruntime-gpu và PyTorch bản CUDA.

    onnxruntime-gpu không tự mang cuDNN; PyTorch có sẵn, nạp PyTorch trước là
    onnxruntime dùng được luôn. Không import torch ở đây cho nhanh.
    """
    try:
        import onnxruntime
        if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
            return False
    except Exception:
        return False
    return importlib.util.find_spec("torch") is not None


@dataclass(frozen=True)
class Region:
    """Vùng phụ đề, tính bằng tỉ lệ khung hình nên dùng được cho mọi độ phân giải."""

    x: float = 0.05
    y: float = 0.75
    w: float = 0.90
    h: float = 0.22

    @classmethod
    def from_list(cls, values) -> "Region":
        try:
            x, y, w, h = (float(v) for v in values)
        except (TypeError, ValueError):
            return cls()
        x = min(max(x, 0.0), 0.95)
        y = min(max(y, 0.0), 0.95)
        w = min(max(w, 0.05), 1.0 - x)
        h = min(max(h, 0.03), 1.0 - y)
        return cls(round(x, 4), round(y, 4), round(w, 4), round(h, 4))

    def to_list(self) -> list[float]:
        return [self.x, self.y, self.w, self.h]

    def describe(self) -> str:
        return (f"ngang {self.x:.0%}–{self.x + self.w:.0%}, "
                f"dọc {self.y:.0%}–{self.y + self.h:.0%} khung hình")

    def crop(self, width: int, height: int) -> tuple[int, int, int, int]:
        """(x, y, rộng, cao) tính bằng điểm ảnh, làm tròn số chẵn cho ffmpeg."""
        def even(value: float) -> int:
            return max(2, int(value) // 2 * 2)
        cw, ch = even(width * self.w), even(height * self.h)
        cx = min(even(width * self.x), width - cw)
        cy = min(even(height * self.y), height - ch)
        return max(cx, 0), max(cy, 0), cw, ch


# ---------------------------------------------------------------- lọc và ghép dòng

def _core(text: str) -> str:
    """Chỉ giữ chữ và số, để so sánh không vướng dấu câu hay khoảng trắng."""
    return "".join(ch for ch in text if ch.isalnum()).lower()


def keep_line(text: str, score: float, language: str | None) -> bool:
    """Dòng này có phải phụ đề đúng thứ tiếng đang chọn không."""
    core = _core(text)
    if score < MIN_SCORE or not core:
        return False
    if len(core) == 1 and score < SINGLE_SCORE:
        return False
    han = len(_HAN.findall(core))
    kana = bool(_KANA.search(core))
    hangul = bool(_HANGUL.search(core))
    latin = sum(1 for ch in core if ch.isalpha() and not is_cjk_char(ch))
    if language == "zh":
        # Có kana là dòng tiếng Nhật đi kèm, bỏ để không trùng câu.
        return han >= 1 and not kana and han >= len(core) / 2
    if language == "ja":
        return (kana or han >= 1) and (han + len(_KANA.findall(core))) >= len(core) / 2
    if language == "ko":
        return hangul
    if language:
        # Tiếng Việt, Anh và các thứ tiếng chữ Latin: bỏ dòng CJK và mảnh chữ lẻ.
        return latin >= 2 and latin >= len(core) / 2 and not (han or kana or hangul)
    return len(core) >= 2 or han >= 1


def _cjkish(ch: str) -> bool:
    """Chữ CJK hoặc dấu câu toàn khổ đi kèm (，。？！「」…)."""
    return is_cjk_char(ch) or "\u3000" <= ch <= "\u303f" or "\uff00" <= ch <= "\uffef"


def _joiner(left: str, right: str) -> str:
    return "" if left and right and _cjkish(left[-1]) and _cjkish(right[0]) else " "


def compose(lines: list[tuple[str, tuple[float, float, float, float]]]) -> str:
    """Ghép các dòng (chữ, khung x0, y0, x1, y1) theo thứ tự đọc: trên xuống, trái sang."""
    if not lines:
        return ""
    ordered = sorted(lines, key=lambda item: (item[1][1] + item[1][3]) / 2)
    rows: list[list] = []
    for text, box in ordered:
        middle = (box[1] + box[3]) / 2
        height = box[3] - box[1]
        if rows:
            last = rows[-1]
            last_middle = sum((b[1] + b[3]) / 2 for _, b in last) / len(last)
            if abs(middle - last_middle) <= height / 2:
                last.append((text, box))
                continue
        rows.append([(text, box)])
    out = ""
    for row in rows:
        for text, _box in sorted(row, key=lambda item: item[1][0]):
            text = text.strip()
            out = out + _joiner(out, text) + text if out else text
    # Câu không bao giờ mở đầu bằng dấu hỏi hay dấu phẩy; đó là chữ đọc nhầm thứ tự.
    out = out.lstrip(_LEADING + " ")
    # Dấu gạch dài "——" hay bị đọc thành hai chữ "一" ở cuối câu.
    return _DASH.sub("——", out)


Box = tuple[float, float, float, float]


def drop_odd_heights(frames_lines: list[list[tuple[str, Box]]]) -> list[list[tuple[str, Box]]]:
    """Bỏ dòng cao hoặc thấp bất thường so với cỡ chữ phụ đề của cả video.

    Phụ đề giữ một cỡ chữ suốt video, còn chữ trên biển hiệu hay tiêu đề tập thì
    to nhỏ đủ kiểu. Phụ đề chiếm đa số nên trung vị chiều cao chính là cỡ phụ đề.
    """
    heights = sorted(box[3] - box[1] for lines in frames_lines for _, box in lines)
    if len(heights) < 3:
        return frames_lines
    median = heights[len(heights) // 2]
    low, high = HEIGHT_RANGE[0] * median, HEIGHT_RANGE[1] * median
    return [[(text, box) for text, box in lines if low <= box[3] - box[1] <= high]
            for lines in frames_lines]


def same_text(a: str, b: str) -> bool:
    """Hai khung có đang hiện cùng một câu không, chịu được lỗi đọc lặt vặt."""
    ka, kb = _core(a), _core(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long_ = sorted((ka, kb), key=len)
    if short in long_ and len(short) >= 0.6 * len(long_):
        return True
    return SequenceMatcher(None, ka, kb).ratio() >= SAME_TEXT


def build_cues(samples: list[tuple[float, str]], interval: float,
               min_samples: int = MIN_SAMPLES, flicker: int = FLICKER) -> list[Cue]:
    """Gộp chuỗi (thời điểm, chữ đọc được) thành các khối phụ đề."""
    cues: list[Cue] = []
    start = last = 0.0
    seen: Counter[str] = Counter()
    misses = 0

    def best() -> str:
        return max(seen.items(), key=lambda item: (item[1], len(_core(item[0]))))[0]

    def close() -> None:
        if seen and sum(seen.values()) >= min_samples:
            cues.append(Cue(start, last + interval, best()))
        seen.clear()

    for time, text in samples:
        if text and seen and same_text(text, best()):
            seen[text] += 1
            last = time
            misses = 0
            continue
        if not text and seen and misses < flicker:
            misses += 1
            continue
        close()
        misses = 0
        if text:
            start = last = time
            seen[text] += 1
    close()
    return cues


# ---------------------------------------------------------------- ffmpeg

def probe_size(video: Path) -> tuple[int, int, float]:
    """(rộng, cao, thời lượng) của video, đã tính cả xoay dọc của video điện thoại."""
    try:
        result = subprocess.run(
            [audio.find_ffprobe(), "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:stream_side_data=rotation:format=duration",
             "-of", "json", str(video)],
            capture_output=True, text=True, creationflags=audio.NO_WINDOW)
        data = json.loads(result.stdout or "{}")
        stream = data["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (audio.FFmpegNotFound, ValueError, KeyError, IndexError, TypeError) as exc:
        raise OCRError(f"Không đọc được hình của {video.name}.") from exc
    rotation = 0
    for side in stream.get("side_data_list", []) or []:
        try:
            rotation = int(float(side.get("rotation", 0)))
        except (TypeError, ValueError):
            pass
    if abs(rotation) % 180 == 90:
        width, height = height, width
    try:
        duration = float(data.get("format", {}).get("duration", 0) or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return width, height, duration


def grab_frame(video: Path, at: float, out_png: Path, width: int = 960) -> Path:
    """Một khung hình thu nhỏ để người dùng khoanh vùng phụ đề."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [audio.find_ffmpeg(), "-nostdin", "-y", "-loglevel", "error", "-ss", f"{max(at, 0):.2f}",
         "-i", str(video), "-frames:v", "1", "-vf", f"scale={width}:-2", str(out_png)],
        capture_output=True, text=True, creationflags=audio.NO_WINDOW)
    if result.returncode != 0 or not out_png.exists():
        raise OCRError(f"Không lấy được khung hình của {video.name}.")
    return out_png


def _frame_command(video: Path, region: Region, width: int, height: int,
                   fps: float) -> tuple[list[str], int, int]:
    cx, cy, cw, ch = region.crop(width, height)
    scale = min(1.0, SHORT_SIDE / max(min(width, height), 1))
    ow, oh = max(2, int(cw * scale) // 2 * 2), max(2, int(ch * scale) // 2 * 2)
    command = [audio.find_ffmpeg(), "-nostdin", "-loglevel", "error", "-i", str(video),
               "-an", "-sn", "-vf", f"fps={fps},crop={cw}:{ch}:{cx}:{cy},scale={ow}:{oh}",
               "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    return command, ow, oh


def frames(video: Path, region: Region, fps: float = FPS) -> Iterator[tuple[float, object]]:
    """Từng khung đã cắt vùng phụ đề: (thời điểm, ảnh numpy BGR).

    ffmpeg giải mã ở luồng riêng, trong lúc khung trước còn đang được đọc chữ.
    """
    import numpy as np

    width, height, _ = probe_size(video)
    command, ow, oh = _frame_command(video, region, width, height, fps)
    size = ow * oh * 3
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=audio.NO_WINDOW)
    buffer: queue.Queue = queue.Queue(maxsize=16)

    def pump() -> None:
        assert process.stdout is not None
        try:
            while True:
                chunk = process.stdout.read(size)
                if len(chunk) < size:
                    break
                buffer.put(chunk)
        finally:
            buffer.put(None)

    reader = threading.Thread(target=pump, name="ocr-frames", daemon=True)
    reader.start()
    index = 0
    try:
        while True:
            chunk = buffer.get()
            if chunk is None:
                break
            yield index / fps, np.frombuffer(chunk, np.uint8).reshape(oh, ow, 3)
            index += 1
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
    if index == 0:
        detail = (process.stderr.read().decode("utf-8", "replace") if process.stderr else "")
        lines = detail.strip().splitlines()
        raise OCRError(f"Không đọc được hình của {video.name}: "
                       + (lines[-1] if lines else "ffmpeg không trả khung nào"))


# ---------------------------------------------------------------- RapidOCR

REC_BATCH = 6             # RapidOCR đọc tối đa 6 dòng một lượt
REC_STEP = 320            # độn bề ngang ảnh dòng chữ lên bội số này khi chạy GPU


class FixedShapes:
    """Bọc phiên onnxruntime của bước đọc chữ để GPU chỉ gặp vài cỡ ảnh cố định.

    Trên GPU, cuDNN dò thuật toán nhanh nhất cho cỡ ảnh đầu vào (chế độ
    EXHAUSTIVE), mất hơn 1 giây mỗi lần, và onnxruntime chỉ nhớ kết quả cho cỡ gần
    nhất. Ảnh dòng chữ mỗi lần một bề ngang, số dòng cũng đổi, nên lần nào cũng dò
    lại, chậm hơn cả CPU. Ở đây lô luôn được độn đủ 6 dòng, bề ngang độn lên bội số
    320 điểm ảnh, và mỗi bề ngang có phiên riêng: phiên nào cũng chỉ thấy đúng một
    cỡ, dò một lần là xong. RapidOCR vốn cũng độn số 0 bên phải các dòng trong một
    lô, nên chữ đọc ra không đổi.
    """

    def __init__(self, inner, batch: int = REC_BATCH, step: int = REC_STEP) -> None:
        self.inner = inner
        self.batch = batch
        self.step = step
        self.sessions: dict[int, object] = {}

    def _session(self, width: int):
        session = self.sessions.get(width)
        if session is None:
            import onnxruntime

            inner = self.inner
            source = getattr(inner, "_model_path", None) or getattr(inner, "_model_bytes")
            providers = inner.get_providers()
            options = inner.get_provider_options()
            session = onnxruntime.InferenceSession(
                source, inner.get_session_options(), providers=providers,
                provider_options=[options.get(name, {}) for name in providers])
            self.sessions[width] = session
        return session

    def run(self, names, feed):
        import numpy as np

        (key, batch), = feed.items()
        count, channels, height, width = batch.shape
        target = -(-width // self.step) * self.step
        rows = max(count, self.batch)
        if (rows, target) != (count, width):
            padded = np.zeros((rows, channels, height, target), dtype=batch.dtype)
            padded[:count, :, :, :width] = batch
            batch = padded
        outputs = self._session(target).run(names, {key: batch})
        return [output[:count] for output in outputs]

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _make_engine(gpu: bool):
    from rapidocr import RapidOCR

    params = {
        "Global.use_cls": False,          # phụ đề không bao giờ lộn ngược
        "Global.log_level": "error",
        "Det.limit_type": "max",
        "Det.limit_side_len": DET_SIDE,
    }
    if gpu:
        params["EngineConfig.onnxruntime.use_cuda"] = True
        params["EngineConfig.onnxruntime.cuda_ep_cfg.cudnn_conv_algo_search"] = "EXHAUSTIVE"
    return RapidOCR(params=params)


def _on_gpu(engine) -> None:
    """Nạp sẵn model, bọc bước đọc chữ, chạy thử một lượt để chắc GPU chạy được."""
    import numpy as np

    detector = engine._load_det_model().session
    recognizer = engine._load_rec_model().session
    if "CUDAExecutionProvider" not in recognizer.session.get_providers():
        raise OCRError("onnxruntime không mở được CUDA")
    recognizer.session = FixedShapes(recognizer.session)
    detector(np.zeros((1, 3, 64, 640), np.float32))
    # Dò sẵn các bề ngang phụ đề hay gặp, để lúc đọc video không phải chờ.
    for width in (REC_STEP, 2 * REC_STEP, 3 * REC_STEP):
        recognizer(np.zeros((1, 3, 48, width), np.float32))


class SubtitleReader:
    """Giữ model OCR trong bộ nhớ cho cả loạt video.

    device "auto" dùng GPU khi đã cài onnxruntime-gpu và PyTorch bản CUDA, không
    thì CPU. Sau load(), .device cho biết đang chạy trên gì, .note là lý do nếu
    muốn GPU mà phải quay về CPU.
    """

    def __init__(self, language: str | None, fps: float = FPS, device: str = "auto") -> None:
        self.language = language
        self.fps = fps
        self.want = device
        self.device = "cpu"
        self.note = ""
        self._engine = None

    def load(self) -> None:
        if self._engine is not None:
            return
        if not available():
            raise OCRError("Chưa cài RapidOCR. " + INSTALL_HINT)
        if self.want != "cpu" and gpu_ready():
            try:
                import onnxruntime
                onnxruntime.set_default_logger_severity(3)   # bớt cảnh báo vô hại
                import torch                      # nạp cuDNN cho onnxruntime-gpu
                if not torch.cuda.is_available():
                    raise OCRError("PyTorch không thấy card NVIDIA")
                engine = _make_engine(gpu=True)
                _on_gpu(engine)
                self._engine, self.device = engine, "cuda"
                return
            except Exception as exc:
                self.note = f"Không đọc chữ bằng GPU được ({exc}), dùng CPU."
        self._engine, self.device = _make_engine(gpu=False), "cpu"

    def unload(self) -> None:
        self._engine = None

    def read_lines(self, image) -> list[tuple[str, Box]]:
        """Các dòng đúng thứ tiếng trong một ảnh đã cắt: (chữ, khung)."""
        self.load()
        result = self._engine(image)
        texts = getattr(result, "txts", None)
        if not texts:
            return []
        lines = []
        for text, score, box in zip(texts, result.scores, result.boxes):
            if keep_line(text, float(score), self.language):
                xs = [float(point[0]) for point in box]
                ys = [float(point[1]) for point in box]
                lines.append((text, (min(xs), min(ys), max(xs), max(ys))))
        return lines

    def read_image(self, image) -> str:
        """Chữ phụ đề trong một ảnh đã cắt, "" nếu không có."""
        return compose(self.read_lines(image))

    def read(self, video: Path, region: Region,
             on_progress: Callable[[float], None] | None = None) -> list[Cue]:
        """Đọc cả video thành các khối phụ đề nguyên ngữ."""
        self.load()
        times, found = [], []
        for time, image in frames(video, region, self.fps):
            times.append(time)
            found.append(self.read_lines(image))
            if on_progress is not None:
                on_progress(time)
        texts = [compose(lines) for lines in drop_odd_heights(found)]
        return build_cues(list(zip(times, texts)), 1.0 / self.fps)
