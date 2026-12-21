# Nhận người nói và giọng nam/nữ: kế hoạch làm

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Mục tiêu:** Gắn nhãn người nói (N1, N2…) và giới tính cho từng câu phụ đề bằng pyannote + cao độ. Nhãn được gửi cho AI dịch, và được ghi ra `<video>.speakers.json` cho MC3D Player.

**Kiến trúc:**
- Module mới `videoocr/speakers.py` lo phần tính toán (cao độ, giới tính, gán người cho câu), file JSON và lớp `Diarizer` bọc pyannote.
- `pipeline.py` chạy nhận người nói ngay sau khi nhận dạng, ghi file JSON cạnh `.stt`, rồi đọc lại khi dịch.
- `translator.py` thêm nhãn vào prompt.
- GUI và CLI có thêm hai tuỳ chọn. Khung Xem trước hiện nhãn.

**Công nghệ:** Python 3.11, tkinter, numpy, pyannote.audio 4.2 (torch 2.11 cu128 có sẵn), huggingface_hub, pytest.

**Thiết kế:** [docs/superpowers/specs/2026-12-21-giong-nguoi-noi-design.md](../specs/2026-12-21-giong-nguoi-noi-design.md). Người làm đọc cả hai file.

## Ràng buộc chung

- Lệnh test: `.venv/Scripts/python.exe -m pytest -q -p no:randomly`. Test GUI bằng Tcl đôi khi tự bỏ qua ngẫu nhiên, đó là chuyện bình thường.
- **Kiểu xuống dòng giữ theo từng file:**
  - CRLF: `gui.py`, `pipeline.py`, `config.py`, `cli.py`, `README.md`, `setup_gpu.bat`, `requirements-gpu.txt`, `tests/test_pipeline.py`. Sửa bằng Edit thì giữ nguyên CRLF. Nếu dùng script thì phải đọc và ghi theo byte.
  - LF: file mới (`speakers.py`, `tests/test_speakers.py`), `preview.py`, `tests/test_preview.py`, `tests/conftest.py`.
  - Kiểm `translator.py`, `tests/test_translator.py` và `tests/test_cli.py` trước khi sửa và giữ đúng kiểu của chúng.
- Chữ trên giao diện và nhật ký bằng tiếng Việt có dấu. Riêng file `.bat` không dấu, như các dòng `echo` hiện có.
- Model: `Tinigon/pyannote-diarization-community-1`, tải bằng `token=False` về `<model_dir>\nguoi-noi\`.
- Âm thanh đưa vào pyannote luôn ở dạng `{"waveform": tensor (1, n), "sample_rate": 16000}`, không đưa đường dẫn file.
- JSON phiên bản 1: `gender` chỉ là `male` / `female` / `unknown`; thời gian làm tròn 2 chữ số; UTF-8 không BOM.
- Giới tính: dưới 160 Hz là `male`, trên 170 Hz là `female`, còn lại hoặc ít hơn 50 khung có giọng là `unknown`.
- Nhận người nói lỗi thì **không bao giờ** làm hỏng một video: chỉ ghi một dòng `warn` rồi đi tiếp không có nhãn.
- **Không đụng settings thật:** chạy app hay chụp màn hình thì đặt `APPDATA` sang thư mục tạm. Không bao giờ in API key.
- **Video của người dùng ở ổ J chỉ đọc.** Mọi file sinh ra đặt trong thư mục tạm.
- Commit thẳng vào `main`. Cuối lời commit có `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Những chỗ dễ hỏng cần soát kỹ

1. **`.srt` sửa tay khiến số câu khác JSON.** Phải gán lại theo mốc thời gian, không được lệch nhãn sang câu khác (task 2: `test_load_realigns_edited_file`).
2. **Chạy lại với tuỳ chọn tắt, hoặc nhận người nói hỏng, trong khi còn `.speakers.json` cũ.** File cũ phải bị xoá khi có `.stt` mới (task 5: `test_stale_file_removed_when_detection_off`).
3. **Hết VRAM khi pyannote chạy cạnh Whisper.** Video vẫn xong, cả loạt không dừng. Không được rơi vào nhánh `OutOfMemoryError` của Whisper (task 3 đổi lỗi thành `SpeakerError`; task 5: `test_detection_error_does_not_fail_video`).
4. **Video không có câu nào gán được người, hoặc chỉ có một người với giới tính `unknown`.** Prompt vẫn hợp lệ, không có dòng `"nguoi_noi"` rỗng (task 4: `test_unlabelled_lines_have_no_speaker_field`).
5. **"Dịch bản .stt có sẵn" với video không còn file âm thanh đọc được.** Tách audio lỗi thì vẫn dịch, không nhãn (task 6: `test_translate_existing_survives_extract_failure`).

---

### Task 1: Phần tính toán người nói (`speakers.py`, không cần pyannote)

**Files:**
- Create: `videoocr/speakers.py`
- Test: `tests/test_speakers.py`

**Interfaces:**
- Produces:
  - Hằng số: `MALE = "male"`, `FEMALE = "female"`, `UNKNOWN = "unknown"`, `GENDER_VI = {MALE: "nam", FEMALE: "nữ", UNKNOWN: "chưa rõ"}`, `Turn = tuple[float, float, str]`.
  - `pitch_values(samples: np.ndarray, rate: int) -> list[float]`
  - `gender_of(values: Sequence[float]) -> str`
  - `assign(cues: Sequence[Cue], turns: Sequence[Turn]) -> list[str | None]` (trả nhãn thô của pyannote)
  - `@dataclass Speaker(gender: str, hz: int | None, seconds: float)`
  - `@dataclass SpeakerMap(speakers: dict[str, Speaker], cues: list[str | None])`, với các phương thức:
    - `label_for(i) -> str | None`: trả `"N1 (nữ)"`.
    - `short_for(i) -> str | None`: trả `"N1 nữ"`.
    - `roster() -> list[str]`: trả `["N1: nữ, 73 giây lời thoại", …]`, xếp theo N1, N2….
    - `describe() -> str`: trả `"4 người (N1 nữ, N2 nữ, N3 nữ, N4 nữ)"`.
  - `build_map(cues: Sequence[Cue], turns: Sequence[Turn], samples: np.ndarray, rate: int) -> SpeakerMap`

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
def sine(hz, seconds=1.0, rate=16000, amp=0.3):
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * hz * t)).astype(np.float32)

def test_pitch_of_sine_waves():
    assert abs(np.median(speakers.pitch_values(sine(120), 16000)) - 120) < 5
    assert abs(np.median(speakers.pitch_values(sine(220), 16000)) - 220) < 8

def test_pitch_ignores_quiet_frames_relative_to_loudness():
    quiet = sine(220, amp=0.01)          # nhỏ hơn ngưỡng cũ 0,02 nhưng vẫn là tiếng nói duy nhất
    assert len(speakers.pitch_values(quiet, 16000)) > 50

def test_gender_thresholds():
    assert speakers.gender_of([120] * 60) == "male"
    assert speakers.gender_of([200] * 60) == "female"
    assert speakers.gender_of([165] * 60) == "unknown"
    assert speakers.gender_of([200] * 49) == "unknown"

def test_assign_by_overlap_then_nearest_then_none():
    cues = [Cue(0, 2, "a"), Cue(2.5, 3, "b"), Cue(10, 11, "c")]
    turns = [(0, 1.5, "SPEAKER_03"), (1.5, 2.2, "SPEAKER_01"), (3.6, 4, "SPEAKER_01")]
    assert speakers.assign(cues, turns) == ["SPEAKER_03", "SPEAKER_01", None]

def test_build_map_names_by_first_appearance_and_votes_on_all_turns():
    rate = 16000
    samples = np.concatenate([sine(210, 2), sine(110, 2), sine(210, 2)])
    cues = [Cue(0.1, 1.9, "x"), Cue(2.1, 3.9, "y"), Cue(4.1, 5.9, "z")]
    turns = [(0, 2, "SPEAKER_07"), (2, 4, "SPEAKER_00"), (4, 6, "SPEAKER_07")]
    smap = speakers.build_map(cues, turns, samples, rate)
    assert smap.cues == ["N1", "N2", "N1"]
    assert smap.speakers["N1"].gender == "female" and smap.speakers["N2"].gender == "male"
    assert smap.speakers["N1"].seconds == 4.0
    assert smap.label_for(1) == "N2 (nam)" and smap.short_for(0) == "N1 nữ"
    assert smap.roster()[0].startswith("N1: nữ, 4 giây")
    assert smap.describe() == "2 người (N1 nữ, N2 nam)"
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_speakers.py -q -p no:randomly`. Kết quả mong đợi: hỏng vì `ModuleNotFoundError: videoocr.speakers`.

- [ ] **Step 3: Viết code trong `videoocr/speakers.py`**

- **`pitch_values`** dùng tự tương quan: khung 40 ms, bước 10 ms, dải 70–400 Hz, chỉ nhận khung có tỉ lệ `ac[lag] / ac[0] > 0.45`. Bỏ khung có RMS nhỏ hơn `max(0.003, 0.3 * percentile(rms, 90))`. Tham khảo bản chạy thử:

```python
frame, hop = int(0.04 * rate), int(0.01 * rate)
starts = range(0, len(seg) - frame, hop)
rms = np.array([np.sqrt((seg[i:i + frame] ** 2).mean()) for i in starts])
floor = max(0.003, 0.3 * np.percentile(rms, 90))
for i, r in zip(starts, rms):
    if r < floor: continue
    x = seg[i:i + frame]; x = x - x.mean()
    ac = np.correlate(x, x, "full")[frame - 1:]
    lo, hi = rate // 400, rate // 70
    lag = lo + int(np.argmax(ac[lo:hi]))
    if ac[lag] / (ac[0] + 1e-9) > 0.45: vals.append(rate / lag)
```

- **`assign`:** với mỗi câu, chọn người có tổng thời gian chồng lấn lớn nhất. Không chồng lấn ai thì lấy lượt nói có mép gần nhất, nếu cách không quá 1,0 giây. Không có thì trả `None`.
- **`build_map`:**
  - Đổi nhãn thô sang `N1`, `N2`… theo thứ tự lượt nói đầu tiên của mỗi người (xếp lượt theo `start`).
  - `hz` = trung vị cao độ trên mọi lượt nói của người đó, làm tròn thành số nguyên (`None` khi không có khung nào).
  - `seconds` = tổng thời lượng các lượt nói của người đó, làm tròn 1 chữ số.
  - Người chỉ có lượt nói mà không có câu nào vẫn nằm trong `speakers`.
- **`roster`** làm tròn số giây thành số nguyên.
- Đầu file có docstring tiếng Việt nêu module làm gì.

- [ ] **Step 4: Chạy test, phải qua**

Chạy lệnh ở step 2. Kết quả mong đợi: qua hết.

- [ ] **Step 5: Commit**

`git add videoocr/speakers.py tests/test_speakers.py`, lời commit: "Tính cao độ, giới tính và gán người nói cho từng câu".

---

### Task 2: File `.speakers.json` (ghi, đọc, gán lại)

**Files:**
- Modify: `videoocr/speakers.py`
- Test: `tests/test_speakers.py`

**Interfaces:**
- Consumes: `SpeakerMap`, `Speaker` (task 1).
- Produces:
  - `SUFFIX = ".speakers.json"`, `MODEL_REPO = "Tinigon/pyannote-diarization-community-1"`.
  - `path_for(video: Path) -> Path`: `phim.mp4` thành `phim.speakers.json`.
  - `save_file(path: Path, smap: SpeakerMap, cues: Sequence[Cue], model: str = MODEL_REPO) -> None`
  - `load_file(path: Path, cues: Sequence[Cue]) -> SpeakerMap | None`: trả `None` khi thiếu file, file hỏng hoặc `version` không phải số.
  - `preview_labels(video: Path, cues: Sequence[Cue]) -> list[str | None] | None`: các nhãn kiểu `short_for`, hoặc `None` khi không có file.

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
def test_path_for():
    assert speakers.path_for(Path("a/phim.mp4")) == Path("a/phim.speakers.json")

def test_save_matches_contract(tmp_path):
    cues = [Cue(1.701, 6.9, "a"), Cue(7.3, 8.6, "b")]
    smap = SpeakerMap({"N1": Speaker("female", 235, 73.2)}, ["N1", None])
    path = tmp_path / "phim.speakers.json"
    speakers.save_file(path, smap, cues)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    data = json.loads(raw.decode("utf-8"))
    assert data["version"] == 1 and data["generator"] == "VideoOCR"
    assert data["model"] == "Tinigon/pyannote-diarization-community-1"
    assert data["speakers"] == {"N1": {"gender": "female", "hz": 235, "seconds": 73.2}}
    assert data["cues"] == [{"start": 1.7, "end": 6.9, "speaker": "N1"},
                            {"start": 7.3, "end": 8.6, "speaker": None}]

def test_load_roundtrip(tmp_path): ...   # save rồi load với đúng các câu đó: cùng speakers và cues

def test_load_realigns_edited_file(tmp_path):
    # JSON có 3 câu; .srt bị sửa tay, bỏ câu giữa và lệch mốc 0,1 giây
    ...
    smap = speakers.load_file(path, [Cue(0.1, 2, "x"), Cue(5.1, 6, "z")])
    assert smap.cues == ["N1", "N2"]

def test_load_unknown_time_gets_none(tmp_path): ...  # câu .srt không chồng lên câu JSON nào thì nhận None

def test_load_missing_or_broken_returns_none(tmp_path): ...  # thiếu file, JSON hỏng, "version": "x"

def test_load_newer_version_keeps_known_fields(tmp_path): ...  # "version": 2 kèm trường lạ vẫn đọc được

def test_preview_labels(tmp_path): ...  # có file thì ra ["N1 nữ", None]; không có file thì ra None
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_speakers.py -q -p no:randomly`. Kết quả mong đợi: hỏng vì chưa có `path_for` và `save_file`.

- [ ] **Step 3: Viết code**

- `save_file` ghi tạm sang file `.tmp` rồi `os.replace`, với `ensure_ascii=False` và `indent=1`.
- `load_file` dùng lại nhãn theo số thứ tự khi số câu bằng nhau và mọi `start` lệch không quá 0,5 giây. Ngược lại, mỗi câu lấy nhãn của câu JSON có khoảng thời gian chồng lấn lớn nhất, không chồng lấn thì `None`.

- [ ] **Step 4: Chạy test, phải qua**

Chạy lệnh ở step 2. Kết quả mong đợi: qua hết.

- [ ] **Step 5: Commit**

Lời commit: "Ghi và đọc file .speakers.json (phiên bản 1)".

---

### Task 3: `Diarizer` bọc pyannote, cài thư viện, test thật

**Files:**
- Modify: `videoocr/speakers.py`, `requirements-gpu.txt`, `setup_gpu.bat`
- Modify: `tests/conftest.py` (thêm marker `real_speakers`)
- Test: `tests/test_speakers.py`

**Interfaces:**
- Consumes: `build_map`, `MODEL_REPO` (task 1–2).
- Produces:
  - `MODEL_FOLDER = "nguoi-noi"`, `INSTALL_HINT = "Chạy setup_gpu.bat để cài thư viện nhận người nói."`
  - `class SpeakerError(RuntimeError)`
  - `available() -> bool`: `find_spec` cho cả `torch` và `pyannote.audio`, không import.
  - `read_wav(path: Path) -> tuple[np.ndarray, int]`: WAV PCM16 thành float32 trong khoảng -1..1.
  - `class Diarizer`:
    - `__init__(self, model_dir: Path, log: Callable[[str], None] | None = None)`
    - thuộc tính `device: str` (`"cuda"` hoặc `"cpu"`) và `loaded: bool`
    - `load() -> None`: tải model nếu thiếu, rồi nạp lên `cuda` nếu có, không thì `cpu`.
    - `detect(wav: Path, cues: Sequence[Cue]) -> SpeakerMap`
    - `unload() -> None`
    - Mọi lỗi (chưa cài, tải hỏng, `torch.cuda.OutOfMemoryError`, lỗi pyannote) đều đổi thành `SpeakerError` kèm câu tiếng Việt. Riêng OOM có chữ "Hết VRAM".

- [ ] **Step 1: Cài thư viện vào `.venv`**

Thêm dòng sau vào `requirements-gpu.txt` (giữ CRLF), có chú thích một dòng: tách người nói để AI dịch xưng hô đúng, model 32 MB tải lần đầu.

```
pyannote.audio>=4.2
```

Rồi chạy: `.venv/Scripts/python.exe -m pip install -r requirements-gpu.txt`.

Kết quả mong đợi:
- `python -c "import pyannote.audio, torch; print(pyannote.audio.__version__, torch.__version__)"` in ra `4.2.x 2.11.0+cu128`.
- Torch không bị đổi bản.
- Nếu torchaudio được cài thành bản `+cpu`, thử `pip install torchaudio --index-url https://download.pytorch.org/whl/cu128`. Chỉ thêm `torchaudio` vào bước 1 của `setup_gpu.bat` khi bản cu128 cài được và chạy được.

- [ ] **Step 2: Viết test (chạy phải hỏng)**

```python
def test_available_false_without_pyannote(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda n, *a: None if n == "pyannote.audio" else real(n, *a))
    assert speakers.available() is False

def test_detect_without_library_raises_speaker_error(monkeypatch, tmp_path):
    monkeypatch.setattr(speakers, "available", lambda: False)
    with pytest.raises(speakers.SpeakerError, match="setup_gpu.bat"):
        speakers.Diarizer(tmp_path).load()

def test_oom_becomes_speaker_error(monkeypatch, tmp_path): ...
    # thay pipeline pyannote bằng hàm ném torch.cuda.OutOfMemoryError; detect ném SpeakerError khớp "Hết VRAM"

@pytest.mark.real_speakers
def test_real_male_female_dialogue(tmp_path):
    # Bỏ qua nếu: chưa available(), chưa có <models>/nguoi-noi/config.yaml, hoặc thiếu
    # giọng SAPI "Microsoft David Desktop"/"Microsoft Zira Desktop".
    # Dựng WAV 16 kHz mono bằng PowerShell System.Speech: David, Zira, David, Zira,
    # mỗi người 2 câu tiếng Anh khoảng 3 giây, nghỉ 0,5 giây giữa các câu.
    # Ghép các mốc câu thành Cue rồi gọi Diarizer(models).detect(wav, cues).
    smap = ...
    genders = [smap.speakers[s].gender for s in smap.cues]
    assert genders == ["male", "female", "male", "female"]
    assert smap.cues[0] == smap.cues[2] and smap.cues[1] == smap.cues[3] != smap.cues[0]
```

Thêm vào `tests/conftest.py` dòng:

```python
config.addinivalue_line("markers", "real_speakers: dùng pyannote thật nếu máy có")
```

- [ ] **Step 3: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_speakers.py -q -p no:randomly`. Kết quả mong đợi: hỏng vì chưa có `Diarizer` và `available`.

- [ ] **Step 4: Viết code**

- **Import:** chỉ import `pyannote.audio`, `torch` và `huggingface_hub` bên trong `load()`.
- **Tải model:** khi thiếu `<model_dir>/config.yaml`, gọi `snapshot_download(MODEL_REPO, local_dir=model_dir, token=False)` và báo qua `log`: `"Đang tải model nhận người nói (khoảng 32 MB) về {model_dir}"`.
- **Tắt thu thập số liệu:** đặt `os.environ.setdefault(...)` cho biến mà pyannote 4.2 thật sự đọc. Phải grep mã nguồn `pyannote/audio` đã cài để tìm đúng tên biến và giá trị tắt; README nhắc tới `PYANNOTE_METRICS_ENABLED`.
- **Nạp:** `Pipeline.from_pretrained(str(model_dir))`, rồi `.to(torch.device("cuda"))` khi `torch.cuda.is_available()`.
- **`detect`:**
  - Gọi `read_wav`, đưa vào pipeline dạng `{"waveform": torch.from_numpy(samples)[None], "sample_rate": rate}`.
  - Lấy kết quả bằng `ann = getattr(out, "speaker_diarization", out)`, các lượt nói `turns = [(t.start, t.end, label) for t, _, label in ann.itertracks(yield_label=True)]`.
  - Trả về `build_map(cues, turns, samples, rate)`.
- **`unload`:** bỏ pipeline, gọi `gc.collect()` và `torch.cuda.empty_cache()` như `separator.py`.

- [ ] **Step 5: Cập nhật `setup_gpu.bat`**

Thêm một dòng `echo` không dấu vào phần mô tả, ví dụ: `echo   - Nhan nguoi noi (giong nam/nu) de AI dich xung ho dung`. Ở dòng `[OK] Xong`, nhắc rằng lần đầu app tải model nhận người nói khoảng 32 MB.

- [ ] **Step 6: Chạy test, phải qua (gồm cả test thật)**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_speakers.py -q -p no:randomly`.

Kết quả mong đợi: qua hết. Test thật lần đầu tải model vào `models/nguoi-noi`, vì vậy chạy thêm một lần với `-k real` để chắc nó không bị bỏ qua.

- [ ] **Step 7: Commit**

Lời commit: "Tách người nói bằng pyannote, model tải từ bản sao không cần token".

---

### Task 4: Đưa nhãn vào prompt dịch

**Files:**
- Modify: `videoocr/translator.py`
- Test: `tests/test_translator.py`

**Interfaces:**
- Consumes: `SpeakerMap.label_for`, `SpeakerMap.roster` (task 1). Chỉ import kiểu dưới `TYPE_CHECKING` để translator không phải nạp numpy.
- Produces: `SubtitleTranslation.translate(texts, log=None, on_progress=None, should_cancel=None, speakers: SpeakerMap | None = None) -> list[str]`. `LocalTranslator` có ngay, vì dùng chung lớp này.

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
def smap(labels, genders):          # tiện ích dựng SpeakerMap giả
    ...

class TestSpeakers:
    def test_no_speakers_prompt_unchanged(self, fake_api):
        GeminiTranslator(keys=["k1"]).translate(["a", "b"])
        prompt = sent_prompt(fake_api.bodies[0])
        assert "nguoi_noi" not in prompt and "Người nói trong phim" not in prompt

    def test_lines_carry_speaker(self, fake_api):
        GeminiTranslator(keys=["k1"]).translate(
            ["Thank you.", "Little Sprout?"], speakers=smap(["N1", "N2"], {"N1": "female", "N2": "male"}))
        lines = sent_lines(fake_api.bodies[0])
        assert lines[0]["nguoi_noi"] == "N1 (nữ)" and lines[1]["nguoi_noi"] == "N2 (nam)"

    def test_unlabelled_lines_have_no_speaker_field(self, fake_api):
        GeminiTranslator(keys=["k1"]).translate(
            ["a", "b"], speakers=smap([None, "N1"], {"N1": "unknown"}))
        lines = sent_lines(fake_api.bodies[0])
        assert "nguoi_noi" not in lines[0] and lines[1]["nguoi_noi"] == "N1 (chưa rõ)"

    def test_rules_block_before_user_instructions(self, fake_api):
        GeminiTranslator(keys=["k1"], instructions="Dùng ta - ngươi.").translate(
            ["a"], speakers=smap(["N1"], {"N1": "female"}))
        prompt = sent_prompt(fake_api.bodies[0])
        assert prompt.index("Người nói trong phim") < prompt.index("Yêu cầu riêng")
        assert "N1: nữ" in prompt
        assert 'không tự xưng "anh"' in prompt

    def test_context_carries_speaker(self, fake_api):
        GeminiTranslator(keys=["k1"], batch_size=3).translate(
            ["a", "b", "c", "d"], speakers=smap(["N1", "N2", "N1", "N2"], {"N1": "female", "N2": "male"}))
        pairs = json.loads(sent_prompt(fake_api.bodies[1]).split("kết quả:\n")[1].split("\n")[0])
        assert pairs[-1]["nguoi_noi"] == "N1 (nữ)"
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_translator.py -q -p no:randomly -k Speakers`. Kết quả mong đợi: hỏng vì `translate()` chưa nhận đối số `speakers`.

- [ ] **Step 3: Viết code**

- Trong `PROMPT`, đổi `{extra}{context}` thành `{speakers}{extra}{context}`.
- Thêm hằng `SPEAKER_TEMPLATE`, nội dung đúng như sau (trong đó `{roster}` là các dòng `- ` + `roster()`):

```
Người nói trong phim (app tự nhận theo giọng, có thể sai ở đoạn có nhạc hoặc câu rất ngắn):
{roster}
Mỗi dòng có trường "nguoi_noi" cho biết ai nói câu đó. Khi dịch:
- Đại từ tự xưng phải hợp giới tính người nói: người nói nữ không tự xưng "anh".
- Người nghe thường là người nói câu ngay trước hoặc ngay sau (khác người nói
  hiện tại). Gọi người nghe theo giới tính của người đó, đừng mặc định "anh".
- Dòng không có "nguoi_noi" hoặc ghi "chưa rõ": đoán theo ngữ cảnh.
- Nếu lời thoại cho thấy rõ nhãn sai thì tin lời thoại.
```

- Không truyền `speakers`, hoặc truyền một `SpeakerMap` mà không câu nào có nhãn: khối này rỗng và payload giữ nguyên như cũ.
- Phần ngữ cảnh (`_carry`) mang theo nhãn. Đổi kiểu phần tử thành `(gốc, đã_dịch, nhãn | None)`. Trong JSON ngữ cảnh chỉ thêm `"nguoi_noi"` khi có nhãn.

- [ ] **Step 4: Chạy toàn bộ test dịch, phải qua**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_translator.py tests/test_localllm.py -q -p no:randomly`. Kết quả mong đợi: qua hết, kể cả các test cũ.

- [ ] **Step 5: Commit**

Lời commit: "Gửi nhãn người nói và quy tắc xưng hô cho AI dịch".

---

### Task 5: Cài đặt và quy trình `run()`

**Files:**
- Modify: `videoocr/config.py` (sau `vocal_separation`), `videoocr/pipeline.py`
- Test: `tests/test_pipeline.py`, `tests/test_config.py`

**Interfaces:**
- Consumes:
  - `speakers.Diarizer`, `available`, `SpeakerError`, `path_for`, `save_file`, `load_file`, `MODEL_FOLDER`, `INSTALL_HINT` (task 1–3).
  - `translate(..., speakers=)` (task 4).
- Produces:
  - `Settings.speaker_detection: bool = True`
  - `Settings.speaker_export: bool = True`
  - Trong `pipeline.py`:
    - `import speakers as speakers_mod`
    - `_wants_speakers(settings, translating: bool) -> bool`
    - `_load_diarizer(settings, emit, translating: bool) -> speakers_mod.Diarizer | None`
    - `_detect_speakers(diarizer, video: Path, cues: list[Cue], emit, wav: Path | None = None) -> SpeakerMap | None`
    - `_settle_speakers(video: Path, settings) -> None`: xoá JSON khi `speaker_export` tắt. Chỉ gọi lúc `.stt` vừa bị xoá hoặc vừa được đổi thành `.srt`.
    - `_translate_srt(..., speakers: SpeakerMap | None = None)`

- [ ] **Step 1: Viết test (chạy phải hỏng)**

Dùng `FakeDiarizer` theo khuôn của `FakeSeparator`:
- Có các thuộc tính `instances`, `detected` (danh sách tên video), cờ `fail`, cùng `loaded`, `load()` và `unload()`.
- `detect(wav, cues)` trả `SpeakerMap({"N1": Speaker("female", 220, 1.8)}, ["N1"] * len(cues))`.
- Khi `fail` bật thì ném `speakers_mod.SpeakerError("Hết VRAM")`.

Fixture vá `pipeline.speakers_mod.available` thành `lambda: True`, và `pipeline.speakers_mod.Diarizer` thành `FakeDiarizer`. Kèm `stub_environment` và `stub_translator`.

Sửa `FakeTranslator.translate` để nhận thêm `speakers=None` và ghi lại vào `self.speakers_seen`.

```python
class TestSpeakers:
    def test_defaults_on(self):
        assert Settings().speaker_detection is True and Settings().speaker_export is True

    def test_file_kept_next_to_srt_after_translation(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        assert (folder / "phim1.speakers.json").exists() and not (folder / "phim1.stt").exists()
        data = json.loads((folder / "phim1.speakers.json").read_text(encoding="utf-8"))
        assert len(data["cues"]) == len(parse_srt((folder / "phim1.srt").read_text(encoding="utf-8-sig")))

    def test_translator_gets_speakers(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        assert stub_translator["instance"].speakers_seen[0].cues[0] == "N1"

    def test_export_off_removes_file_with_stt(self, diar, stub_translator, folder): ...
        # speaker_export=False: dịch xong không còn phim1.speakers.json
    def test_export_off_keep_stt_keeps_file(self, diar, stub_translator, folder): ...
        # speaker_export=False, keep_stt=True: file còn, đi cùng .stt
    def test_no_translation_with_export_still_detects(self, diar, folder): ...
        # không dịch, export bật: detect đã chạy, .srt có file JSON đi kèm
    def test_no_translation_no_export_skips(self, diar, folder): ...
        # không dịch, speaker_export=False: FakeDiarizer.instances == []
    def test_stale_file_removed_when_detection_off(self, diar, stub_translator, folder): ...
        # đặt sẵn phim1.speakers.json cũ, chạy với speaker_detection=False, overwrite=True: file biến mất
    def test_detection_error_does_not_fail_video(self, diar, stub_translator, folder, monkeypatch): ...
        # Diarizer(fail=True): summary.done đủ 2, có event warn chứa "Hết VRAM", không có file JSON
    def test_missing_library_logs_once(self, diar, stub_translator, folder, monkeypatch): ...
        # available False: đúng 1 event chứa "setup_gpu.bat", cả 2 video xong
    def test_ocr_mode_extracts_audio_for_speakers(self, diar, stub_translator, folder, monkeypatch): ...
        # dùng FakeReader như TestOcr: detect được gọi cho cả hai video
    def test_resume_from_stt_detects_when_file_missing(self, diar, stub_translator, folder): ...
        # đặt sẵn phim1.stt hợp lệ, không có .srt: detect chạy cho phim1, video vẫn dịch
    def test_diarizer_unloaded_with_whisper(self, diar, stub_translator, folder): ...
        # ai_after_all=True: diarizer.loaded là False trước khi bắt đầu dịch (ghi lại trong FakeTranslator.translate)
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_pipeline.py -q -p no:randomly -k Speakers`. Kết quả mong đợi: hỏng vì `Settings` chưa có `speaker_detection`.

- [ ] **Step 3: Viết code**

- **`config.py`:** thêm hai trường, mỗi trường kèm chú thích một dòng (giữ CRLF).
- **`run()`:**
  - Sau khi dựng translator, gọi `diarizer = _load_diarizer(settings, emit, translating=translator is not None)`.
  - Unload diarizer ở `finally`, và ngay sau `_release` trong chế độ hai vòng.
- **`_load_diarizer`:**
  - Trả `None` khi `_wants_speakers` sai.
  - Chưa cài thì ghi đúng một event `warn`: `"Chưa cài thư viện nhận người nói, lần này dịch không có nhãn. " + INSTALL_HINT`, rồi trả `None`.
  - `SpeakerError` khi nạp thì ghi `warn` rồi trả `None`.
  - Nạp xong ghi log: `"Nhận người nói bằng pyannote ({device})."`. Khi `device == "cpu"` thì thêm: `" Không thấy GPU nên chạy bằng CPU, chậm hơn."`
- **Truyền `diarizer` xuống:** đi qua `_recognize`, tới `_transcribe_one` và nhánh OCR.
  - **Whisper:** chạy `_detect_speakers` trên WAV gốc, sau khi dựng `cues` và **trước** khi xoá WAV. Phải dời `_build_subtitle` vào trong `try`.
  - **OCR:** `_detect_speakers(..., wav=None)` tự tách audio ra `tempfile.mkdtemp` rồi xoá.
  - **Có `.stt` mới mà kết quả là `None`** (diarizer `None` hoặc lỗi): xoá `path_for(video)` cũ.
  - **Nhánh dùng lại `.stt`:** chỉ chạy khi diarizer có và file JSON chưa có. Lấy WAV từ `pending.pop(index)` nếu có, không thì tách audio.
- **`_detect_speakers`:**
  - Bắt mọi `Exception`, gồm cả lỗi tách audio, rồi ghi `warn`: `"Không nhận được người nói ({video.name}): {exc}"`.
  - Thành công thì `save_file`, rồi ghi log `"Người nói: {smap.describe()} · {_elapsed(t)}"`.
- **`_finish_one`:**
  - Khi dịch: đọc `load_file(path_for(job.video), cues)` và truyền vào `_translate_srt`.
  - Sau khi `job.stt` bị xoá, hoặc sau `_promote`, gọi `_settle_speakers`.
- **`_translate_srt`:** chỉ thêm đối số `speakers=` khi khác `None`, để các translator giả cũ vẫn chạy được.

- [ ] **Step 4: Chạy test, phải qua**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_pipeline.py tests/test_config.py -q -p no:randomly`. Kết quả mong đợi: qua hết, kể cả test cũ.

- [ ] **Step 5: Commit**

Lời commit: "Nhận người nói sau khi nhận dạng, ghi .speakers.json và gửi nhãn khi dịch".

---

### Task 6: "Dịch bản .stt có sẵn" dùng nhãn

**Files:**
- Modify: `videoocr/pipeline.py` (`translate_existing`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `_wants_speakers`, `_load_diarizer`, `_detect_speakers`, `_settle_speakers` (task 5).

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
def test_translate_existing_uses_saved_file(...): ...
    # có sẵn phim1.stt và phim1.speakers.json: không nạp diarizer, translator nhận đúng nhãn trong file
def test_translate_existing_detects_when_missing(...): ...
    # chỉ có phim1.stt: Diarizer nạp một lần cho cả loạt, detect chạy, có file JSON, translator nhận nhãn
def test_translate_existing_survives_extract_failure(...): ...
    # extract_audio ném lỗi: video vẫn dịch, có event warn, không có file JSON
def test_translate_existing_settles_file(...): ...
    # keep_stt=False, speaker_export=False: dịch xong cả .stt lẫn JSON đều bị xoá
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_pipeline.py -q -p no:randomly -k translate_existing`. Kết quả mong đợi: các test mới hỏng.

- [ ] **Step 3: Viết code**

- Mỗi video: parse `.stt`, rồi gọi `load_file`.
- Chưa có file mà `_wants_speakers(settings, True)` đúng: nạp diarizer **một lần** cho cả loạt (lazy), rồi gọi `_detect_speakers(..., wav=None)`.
- Truyền nhãn vào `_translate_srt`. Sau khi xoá `.stt`, gọi `_settle_speakers`.
- Unload diarizer ở cuối hàm, trong `finally`.

- [ ] **Step 4: Chạy test, phải qua**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_pipeline.py -q -p no:randomly`. Kết quả mong đợi: qua hết.

- [ ] **Step 5: Commit**

Lời commit: "Dịch lại bản .stt có sẵn cũng dùng nhãn người nói".

---

### Task 7: Giao diện và CLI

**Files:**
- Modify: `videoocr/gui.py` (khu `tools` khoảng dòng 686–713, `_load_settings` khoảng dòng 1575, `_collect_settings` khoảng dòng 1630), `videoocr/cli.py`
- Test: `tests/test_cli.py`, và test GUI theo khuôn `tests/test_gui_pick.py`

**Interfaces:**
- Consumes: `Settings.speaker_detection`, `Settings.speaker_export`, `speakers.available()`.
- Produces:
  - `App.var_speakers`, `App.var_speaker_file` (`tk.BooleanVar`).
  - Hai cờ CLI `--no-speakers` và `--no-speaker-file`.

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
# test_cli.py
def test_no_speakers_flag(): ...         # args --no-speakers cho settings.speaker_detection False
def test_no_speaker_file_flag(): ...     # --no-speaker-file cho speaker_export False, speaker_detection vẫn True

# test GUI (cùng khuôn dựng App như test_gui_pick, với APPDATA tạm)
def test_speaker_checkboxes_roundtrip(app): ...
    # đặt var_speakers=False, var_speaker_file=True; _collect_settings() trả đúng hai giá trị đó
def test_speaker_file_disabled_when_detection_off(app): ...
    # var_speakers.set(False): checkbox "Lưu cho trình phát" ở trạng thái disabled; bật lại thì normal
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_cli.py -q -p no:randomly`, cùng file test GUI. Kết quả mong đợi: hỏng.

- [ ] **Step 3: Viết code**

- **Hàng ô tích mới** (hàng 2 của `tools`):
  - "Nhận người nói (giọng nam/nữ)" ở cột 0–1.
  - "Lưu cho trình phát (.speakers.json)" ở cột 2–3, có `pady=(8, 0)` như hàng 1.
  - Chưa cài thì hiện nhãn mờ `"chưa cài, chạy setup_gpu.bat"` ở cột 4, kiểu `CardMuted.TLabel`.
- **Ô thứ hai** chuyển `state` sang `disabled` khi ô thứ nhất tắt hoặc chưa cài. Dùng `trace_add` trên `var_speakers`.
- **Đoạn gợi ý** nối thêm câu: "Nhận người nói nghe xem ai đang nói và giọng nam hay nữ, để AI dịch xưng hô đúng; thêm chừng 1–2 phút cho mỗi giờ video. Lưu cho trình phát ghi file .speakers.json cạnh phụ đề để trình phát như MC3D Player đọc bằng giọng nam/nữ."
- **CLI:** hai cờ đặt cạnh `--separate-vocals`. Help:
  - `--no-speakers`: "Không nhận người nói (giọng nam/nữ)".
  - `--no-speaker-file`: "Không giữ file .speakers.json cạnh phụ đề".

- [ ] **Step 4: Chạy test, phải qua**

Chạy lệnh ở step 2. Kết quả mong đợi: qua.

- [ ] **Step 5: Chụp màn hình kiểm tra**

Chụp trang nhận dạng theo cách chụp đã dùng: PrintWindow, `Popen` không chặn, `APPDATA` tạm. Kết quả mong đợi: hai ô nằm thẳng hàng với hàng trên, chữ không bị cắt.

- [ ] **Step 6: Commit**

Lời commit: "Ô tích và cờ CLI cho nhận người nói".

---

### Task 8: Nhãn ở khung Xem trước

**Files:**
- Modify: `videoocr/preview.py` (`cue_rows`, `Viewer._render`)
- Test: `tests/test_preview.py`

**Interfaces:**
- Consumes: `speakers.preview_labels(video, cues)` (task 2).
- Produces: `cue_rows(original, translated, view, labels: list[str | None] | None = None)`. Khi có nhãn, cột giờ thành `f"{clock} · {label}"`.

- [ ] **Step 1: Viết test (chạy phải hỏng)**

```python
def test_cue_rows_with_labels():
    rows = preview.cue_rows([Cue(1, 2, "a"), Cue(3, 4, "b")], None, "original", ["N1 nữ", None])
    assert rows[0][0].endswith("· N1 nữ") and "·" not in rows[1][0]

def test_render_shows_labels_from_file(tmp_path, ...): ...
    # dựng Viewer theo khuôn trong test_preview, ghi phim.speakers.json cạnh phim.srt; dòng giờ đầu có "N1 nữ"
```

- [ ] **Step 2: Chạy test, phải hỏng**

Chạy: `.venv/Scripts/python.exe -m pytest tests/test_preview.py -q -p no:randomly`. Kết quả mong đợi: hỏng.

- [ ] **Step 3: Viết code**

Trong `_render`, sau khi có `timeline`, gọi `labels = preview_labels(entry.video, timeline)` và truyền vào `cue_rows`. Nhánh txt/docx giữ nguyên.

- [ ] **Step 4: Chạy test, phải qua**

Chạy lệnh ở step 2. Kết quả mong đợi: qua.

- [ ] **Step 5: Commit**

Lời commit: "Khung Xem trước hiện nhãn người nói".

---

### Task 9: README, kiểm tra trên video thật, chạy toàn bộ test

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Viết README**

Thêm mục "Nhận người nói":
- làm gì và chạy khi nào;
- hai ô tích;
- cài bằng `setup_gpu.bat`, lần đầu tải 32 MB;
- tốc độ khoảng 1–2 phút mỗi giờ video, VRAM khoảng 1,6 GB;
- nguồn model: bản sao của `pyannote/speaker-diarization-community-1`, giấy phép CC-BY-4.0, ghi công pyannote.

Thêm mục con "Định dạng .speakers.json (cho trình phát)", chép đúng phần định dạng và "Cách trình phát nên dùng" trong thiết kế. Thêm `speakers.py` vào danh sách module.

- [ ] **Step 2: Chạy toàn bộ test**

Chạy: `.venv/Scripts/python.exe -m pytest -q -p no:randomly`. Kết quả mong đợi: không có lỗi. Số test qua lớn hơn 500; có thể có vài test Tcl bị bỏ qua.

- [ ] **Step 3: Kiểm tra trên Hsin (chỉ đọc ổ J)**

- Chép video và `.srt` cũ sang thư mục tạm.
- Chạy nhận dạng tiếng Anh và dịch với LM Studio (gemma, `http://localhost:1234/v1`), đặt `APPDATA` tạm.
- Kết quả mong đợi:
  - log có `Người nói: … nữ …`;
  - `.srt` mới không còn câu tự xưng "anh" ở câu 1 và câu 4;
  - "Thank you." không còn thành "Cảm ơn anh";
  - `.speakers.json` có số câu bằng số khối của `.srt`.

- [ ] **Step 4: Kiểm tra trên Gemini Man**

Dựng đoạn thử theo phần "Hai đoạn thử và đáp án" trong thiết kế. Gọi `Diarizer.detect` trên WAV và các câu đã cắt.

Kết quả mong đợi:
- 13 câu chấm tay đúng giới tính;
- 6 câu của Henry chung một nhãn, trừ câu 94 và 155;
- các câu của Danny chung một nhãn, trừ câu 194.

- [ ] **Step 5: Commit**

Lời commit: "README: nhận người nói và định dạng .speakers.json".
