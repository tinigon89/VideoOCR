"""Nhận người nói và giọng nam/nữ cho từng câu phụ đề.

pyannote tách âm thanh thành các lượt nói (ai nói từ giây nào tới giây nào).
Module này đo cao độ giọng của mỗi người trên mọi lượt nói của họ để đoán nam
hay nữ, rồi gán mỗi câu phụ đề cho người nói chồng lên câu đó nhiều nhất.
Kết quả được gửi cho AI dịch để chọn xưng hô, và được ghi ra file
<video>.speakers.json để trình phát (MC3D Player) chọn giọng đọc.
"""

from __future__ import annotations

import bisect
import gc
import importlib.util
import json
import os
import re
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from .subtitle import Cue

MALE = "male"
FEMALE = "female"
UNKNOWN = "unknown"
GENDER_VI = {MALE: "nam", FEMALE: "nữ", UNKNOWN: "chưa rõ"}

MODEL_FOLDER = "nguoi-noi"
INSTALL_HINT = "Chạy setup_gpu.bat để cài thư viện nhận người nói."

SUFFIX = ".speakers.json"
MODEL_REPO = "Tinigon/pyannote-diarization-community-1"
FILE_VERSION = 1
# Thẻ ngôn ngữ trong tên file: vi, vie, pt-BR.
LANGUAGE_TAG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z]{2,4})?")
# Trình phát và app ghép theo số thứ tự câu khi mọi mốc lệch không quá chừng này.
ALIGN_SECONDS = 0.5

# (giây bắt đầu, giây kết thúc, nhãn thô của pyannote)
Turn = tuple[float, float, str]

# Dưới ngưỡng nam là nam, trên ngưỡng nữ là nữ, ở giữa thì chưa rõ.
MALE_BELOW_HZ = 160
FEMALE_ABOVE_HZ = 170
MIN_VOICED_FRAMES = 50

# Câu không chồng lên lượt nói nào thì lấy lượt gần nhất trong khoảng này.
NEAREST_SECONDS = 1.0

# Im lặng lâu hơn chừng này giữa hai câu thì coi như hết cuộc trò chuyện: câu sau
# không còn là lời đáp câu trước, nên không dùng để đoán người nghe.
LISTENER_GAP = 5.0


def pitch_values(samples: np.ndarray, rate: int) -> list[float]:
    """Cao độ (Hz) của các khung có giọng, đo bằng tự tương quan.

    Khung 40 ms, bước 10 ms, dải 70–400 Hz. Ngưỡng độ to tính theo chính đoạn
    đang đo, vì lời thoại trong phim thường nhỏ hơn nhiều so với nhạc nền.
    """
    seg = np.asarray(samples, dtype=np.float32)
    frame, hop = int(0.04 * rate), int(0.01 * rate)
    starts = range(0, len(seg) - frame, hop)
    if len(starts) == 0:
        return []
    rms = np.array([np.sqrt((seg[i:i + frame] ** 2).mean()) for i in starts])
    floor = max(0.003, 0.3 * float(np.percentile(rms, 90)))
    lo, hi = rate // 400, rate // 70
    vals: list[float] = []
    for i, r in zip(starts, rms):
        if r < floor:
            continue
        x = seg[i:i + frame]
        x = x - x.mean()
        ac = np.correlate(x, x, "full")[frame - 1:]
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[lag] / (ac[0] + 1e-9) > 0.45:
            vals.append(rate / lag)
    return vals


def gender_of(values: Sequence[float]) -> str:
    if len(values) < MIN_VOICED_FRAMES:
        return UNKNOWN
    hz = float(np.median(values))
    if hz < MALE_BELOW_HZ:
        return MALE
    if hz > FEMALE_ABOVE_HZ:
        return FEMALE
    return UNKNOWN


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def assign(cues: Sequence[Cue], turns: Sequence[Turn]) -> list[str | None]:
    """Nhãn thô của người nói cho từng câu, None khi không gán được."""
    result: list[str | None] = []
    for cue in cues:
        totals: dict[str, float] = {}
        for start, end, label in turns:
            shared = _overlap(cue.start, cue.end, start, end)
            if shared > 0:
                totals[label] = totals.get(label, 0.0) + shared
        if totals:
            result.append(max(totals, key=totals.get))
            continue
        best, best_gap = None, NEAREST_SECONDS
        for start, end, label in turns:
            gap = max(start - cue.end, cue.start - end, 0.0)
            if gap <= best_gap:
                best, best_gap = label, gap
        result.append(best)
    return result


@dataclass
class Speaker:
    gender: str
    hz: int | None
    seconds: float


@dataclass
class SpeakerMap:
    """Người nói trong một video và nhãn của từng câu (song song với các câu)."""

    speakers: dict[str, Speaker]
    cues: list[str | None]
    # Người app đoán đang được nói tới ở từng câu (xem addressees). Không ghi ra file:
    # đọc lại thì tính lại từ nhãn và mốc giờ.
    listeners: list[str | None] = field(default_factory=list, compare=False)

    def listener_label(self, i: int) -> str | None:
        name = self.listeners[i] if 0 <= i < len(self.listeners) else None
        return f"{name} ({self._gender_vi(name)})" if name in self.speakers else None

    def _gender_vi(self, name: str) -> str:
        return GENDER_VI.get(self.speakers[name].gender, GENDER_VI[UNKNOWN])

    def _name(self, i: int) -> str | None:
        if not 0 <= i < len(self.cues):
            return None
        name = self.cues[i]
        return name if name in self.speakers else None

    def label_for(self, i: int) -> str | None:
        name = self._name(i)
        return f"{name} ({self._gender_vi(name)})" if name else None

    def short_for(self, i: int) -> str | None:
        name = self._name(i)
        return f"{name} {self._gender_vi(name)}" if name else None

    def _ordered(self) -> list[str]:
        def key(name: str):
            digits = name[1:]
            return (0, int(digits)) if digits.isdigit() else (1, name)
        return sorted(self.speakers, key=key)

    def roster(self) -> list[str]:
        return [f"{name}: {self._gender_vi(name)}, {round(self.speakers[name].seconds)} giây lời thoại"
                for name in self._ordered()]

    def describe(self) -> str:
        names = self._ordered()
        if not names:
            return "0 người"
        inner = ", ".join(f"{name} {self._gender_vi(name)}" for name in names)
        return f"{len(names)} người ({inner})"


def addressees(cues: Sequence[Cue], labels: Sequence[str | None],
                speakers: dict[str, Speaker]) -> list[str | None]:
    """Đoán người nghe của từng câu: người khác nói ngay trước hoặc ngay sau.

    Bỏ qua các câu cùng người nói và câu không nhãn khi dò; dừng ở quãng im lặng dài
    hơn LISTENER_GAP. Trước và sau là hai người khác giới thì không đoán (cảnh
    nhiều người); cùng giới thì lấy người nói trước, vì câu thường đáp lời câu trước.
    """
    def other(i: int, step: int) -> str | None:
        me = labels[i]
        edge = cues[i].start if step < 0 else cues[i].end
        j = i + step
        while 0 <= j < len(cues):
            gap = edge - cues[j].end if step < 0 else cues[j].start - edge
            if gap > LISTENER_GAP:
                return None
            name = labels[j]
            if name and name != me and name in speakers:
                return name
            edge = cues[j].start if step < 0 else cues[j].end
            j += step
        return None

    result: list[str | None] = []
    for i in range(min(len(cues), len(labels))):
        if labels[i] not in speakers:
            result.append(None)
            continue
        before, after = other(i, -1), other(i, 1)
        if before and after and before != after:
            same = speakers[before].gender == speakers[after].gender
            result.append(before if same else None)
        else:
            result.append(before or after)
    return result


def build_map(cues: Sequence[Cue], turns: Sequence[Turn],
              samples: np.ndarray, rate: int) -> SpeakerMap:
    """Đổi lượt nói của pyannote thành N1, N2… kèm giới tính, và gán cho từng câu."""
    ordered = sorted(turns, key=lambda t: (t[0], t[1]))
    names: dict[str, str] = {}
    for _, _, label in ordered:
        if label not in names:
            names[label] = f"N{len(names) + 1}"

    found: dict[str, Speaker] = {}
    for label, name in names.items():
        mine = [(s, e) for s, e, lab in ordered if lab == label]
        values: list[float] = []
        for start, end in mine:
            a, b = max(0, int(start * rate)), min(len(samples), int(end * rate))
            if b > a:
                values.extend(pitch_values(samples[a:b], rate))
        hz = int(round(float(np.median(values)))) if values else None
        seconds = round(sum(e - s for s, e in mine), 1)
        found[name] = Speaker(gender_of(values), hz, seconds)

    raw = assign(cues, ordered)
    labels = [names[label] if label is not None else None for label in raw]
    return SpeakerMap(found, labels, addressees(cues, labels, found))


# --- File <video>.speakers.json (hợp đồng với trình phát, phiên bản 1) ---

def path_for(video: Path) -> Path:
    return video.with_name(video.stem + SUFFIX)


def path_for_track(video: Path, place: int, language: str | None) -> Path:
    """phim.mkv, track 2 tiếng Việt -> phim.track2.vie.speakers.json (cách MC3D đặt tên)."""
    tag = f".{language}" if language and LANGUAGE_TAG.fullmatch(language) else ""
    return video.with_name(f"{video.stem}.track{place}{tag}{SUFFIX}")


def save_file(path: Path, smap: SpeakerMap, cues: Sequence[Cue], model: str = MODEL_REPO,
              track: dict | None = None) -> None:
    """``track``: track phụ đề nhúng mà các câu lấy từ đó (index, language, codec)."""
    data = {
        "version": FILE_VERSION,
        "generator": "VideoOCR",
        "model": model,
        "speakers": {name: {"gender": sp.gender, "hz": sp.hz, "seconds": sp.seconds}
                     for name, sp in smap.speakers.items()},
        "cues": [{"start": round(cue.start, 2), "end": round(cue.end, 2),
                  "speaker": smap.cues[i] if i < len(smap.cues) else None}
                 for i, cue in enumerate(cues)],
    }
    if track is not None:
        data["track"] = track
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        # Không để file .tmp lạ nằm lại cạnh video.
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _realign(saved: list[tuple[float, float, str | None]], cues: Sequence[Cue]) -> list[str | None]:
    if len(saved) == len(cues) and all(abs(s[0] - c.start) <= ALIGN_SECONDS
                                        for s, c in zip(saved, cues)):
        return [s[2] for s in saved]
    # Xếp theo mốc bắt đầu, kèm mốc kết thúc lớn nhất tính tới mỗi vị trí: mỗi câu
    # chỉ phải xét khúc có thể chồng lên nó, nên phim dài cũng không làm đứng GUI.
    order = sorted(range(len(saved)), key=lambda k: saved[k][0])
    starts = [saved[k][0] for k in order]
    reach: list[float] = []
    for k in order:
        reach.append(max(reach[-1], saved[k][1]) if reach else saved[k][1])
    result: list[str | None] = []
    for cue in cues:
        lo = bisect.bisect_right(reach, cue.start)
        hi = bisect.bisect_left(starts, cue.end)
        best, best_shared, best_k = None, 0.0, len(saved)
        for j in range(lo, hi):
            k = order[j]
            start, end, name = saved[k]
            shared = _overlap(cue.start, cue.end, start, end)
            if shared > best_shared or (shared == best_shared and shared > 0 and k < best_k):
                best, best_shared, best_k = name, shared, k
        result.append(best)
    return result


def load_file(path: Path, cues: Sequence[Cue]) -> SpeakerMap | None:
    """Đọc lại file đã ghi; .srt bị sửa tay thì gán lại theo mốc thời gian."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        version = data["version"]
        if isinstance(version, bool) or not isinstance(version, (int, float)):
            return None
        found: dict[str, Speaker] = {}
        for name, raw in data["speakers"].items():
            gender = raw.get("gender")
            hz = raw.get("hz")
            found[str(name)] = Speaker(
                gender if gender in GENDER_VI else UNKNOWN,
                int(hz) if isinstance(hz, (int, float)) and not isinstance(hz, bool) else None,
                float(raw.get("seconds") or 0.0))
        saved = []
        for raw in data["cues"]:
            name = raw.get("speaker")
            saved.append((float(raw["start"]), float(raw["end"]),
                          name if name in found else None))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    labels = _realign(saved, cues)
    return SpeakerMap(found, labels, addressees(cues, labels, found))


def preview_labels(video: Path, cues: Sequence[Cue]) -> list[str | None] | None:
    smap = load_file(path_for(video), cues)
    if smap is None:
        return None
    return [smap.short_for(i) for i in range(len(cues))]


# --- Tách người nói bằng pyannote ---

class SpeakerError(RuntimeError):
    pass


def available() -> bool:
    """Đã cài đủ thư viện nhận người nói chưa (không import, cho nhanh)."""
    return all(importlib.util.find_spec(name) is not None
               for name in ("torch", "pyannote.audio"))


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """WAV PCM 16 bit thành mảng float32 trong khoảng -1..1 (gộp về mono)."""
    with wave.open(str(path), "rb") as f:
        if f.getsampwidth() != 2:
            raise SpeakerError(f"WAV phải là PCM 16 bit: {path.name}")
        channels, rate = f.getnchannels(), f.getframerate()
        raw = f.readframes(f.getnframes())
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


class Diarizer:
    """Giữ pipeline pyannote trên card suốt một loạt video."""

    def __init__(self, model_dir: Path, log: Callable[[str], None] | None = None):
        self.model_dir = Path(model_dir)
        self.log = log or (lambda _msg: None)
        self.device = "cpu"
        self._pipeline = None

    @property
    def loaded(self) -> bool:
        return self._pipeline is not None

    def load(self) -> None:
        if self._pipeline is not None:
            return
        if not available():
            raise SpeakerError("Chưa cài thư viện nhận người nói. " + INSTALL_HINT)
        # pyannote mặc định gửi số liệu sử dụng về máy chủ của họ: tắt đi.
        os.environ.setdefault("PYANNOTE_METRICS_ENABLED", "false")
        try:
            downloaded = False
            if not (self.model_dir / "config.yaml").exists():
                self._download()
                downloaded = True
            import torch
            from pyannote.audio import Pipeline
            try:
                pipeline = Pipeline.from_pretrained(str(self.model_dir))
                if pipeline is None:
                    raise SpeakerError(f"Không đọc được model trong {self.model_dir}")
            except Exception:
                if downloaded:
                    raise
                # Lần tải trước có thể bị ngắt giữa chừng: tải bù phần còn thiếu, thử lại một lần.
                self._download()
                pipeline = Pipeline.from_pretrained(str(self.model_dir))
                if pipeline is None:
                    raise SpeakerError(f"Không đọc được model trong {self.model_dir}")
            if torch.cuda.is_available():
                pipeline.to(torch.device("cuda"))
                self.device = "cuda"
            else:
                self.device = "cpu"
        except SpeakerError:
            raise
        except Exception as exc:
            raise SpeakerError(_explain(exc, "Không nạp được model nhận người nói")) from exc
        self._pipeline = pipeline

    def _download(self) -> None:
        self.log(f"Đang tải model nhận người nói (khoảng 32 MB) về {self.model_dir}")
        from huggingface_hub import snapshot_download
        self.model_dir.mkdir(parents=True, exist_ok=True)
        snapshot_download(MODEL_REPO, local_dir=str(self.model_dir), token=False)

    def detect(self, wav: Path, cues: Sequence[Cue]) -> SpeakerMap:
        self.load()
        try:
            import torch
            samples, rate = read_wav(wav)
            out = self._pipeline({"waveform": torch.from_numpy(samples)[None], "sample_rate": rate})
            ann = getattr(out, "speaker_diarization", out)
            turns = [(float(seg.start), float(seg.end), str(label))
                     for seg, _, label in ann.itertracks(yield_label=True)]
        except SpeakerError:
            raise
        except Exception as exc:
            raise SpeakerError(_explain(exc, "Lỗi khi tách người nói")) from exc
        finally:
            # Trả phần VRAM torch giữ lại (nhất là sau khi hết VRAM) cho Whisper dùng.
            _empty_cuda_cache()
        return build_map(cues, turns, samples, rate)

    def unload(self) -> None:
        self._pipeline = None
        gc.collect()
        _empty_cuda_cache()


def _empty_cuda_cache() -> None:
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _explain(exc: Exception, what: str) -> str:
    if type(exc).__name__ == "OutOfMemoryError" or "out of memory" in str(exc).lower():
        return "Hết VRAM khi tách người nói, video này dịch không có nhãn."
    return f"{what}: {exc}"
