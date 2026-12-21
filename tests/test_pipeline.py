"""Kiểm tra luồng điều phối bằng transcriber giả - không cần GPU, không cần ffmpeg."""

import io
import json
import threading

import pytest
from docx import Document

from videoocr import pipeline
from videoocr.config import DEFAULT_ZH_PROMPT, Settings
from videoocr.subtitle import Word


class FakeTranscriber:
    """Đóng thế Transcriber, trả về sẵn một câu tiếng Trung."""

    words = [
        Word(0.0, 0.5, "今天"),
        Word(0.5, 1.0, "天氣"),   # phồn thể, để kiểm tra phần chuyển đổi
        Word(1.0, 1.5, "很好"),
        Word(1.5, 1.8, "。"),
    ]

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.device = "cpu"
        self.compute_type = "int8"
        self.loaded = False
        self.seen_prompt = None

    def supports_language(self, language):
        return True

    def load(self):
        self.loaded = True

    def unload(self):
        self.loaded = False

    def transcribe(self, wav, language=None, initial_prompt=None, on_progress=None):
        self.seen_prompt = initial_prompt
        if on_progress is not None:
            on_progress(1.8)
        return list(self.words), language or "zh"


@pytest.fixture
def stub_environment(monkeypatch, tmp_path):
    """Thay ffmpeg và faster-whisper bằng bản giả."""
    created = {}

    def fake_extract(video, out_wav):
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        out_wav.write_bytes(b"RIFF")
        return out_wav

    def make_transcriber(**kwargs):
        created["instance"] = FakeTranscriber(**kwargs)
        return created["instance"]

    monkeypatch.setattr(pipeline.audio_mod, "extract_audio", fake_extract)
    monkeypatch.setattr(pipeline.audio_mod, "probe_duration", lambda video: 10.0)
    monkeypatch.setattr(pipeline.gpu, "check_driver", lambda: None)
    monkeypatch.setattr(pipeline.gpu, "gpu_name", lambda: None)
    monkeypatch.setattr(pipeline, "Transcriber", make_transcriber)
    return created


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "phim1.mp4").write_bytes(b"x")
    (tmp_path / "phim2.mp4").write_bytes(b"x")
    return tmp_path


def make_settings(folder, **overrides):
    settings = Settings(input_dir=str(folder), language="zh")
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


class TestPromptSelection:
    def test_chinese_gets_the_mandarin_prompt(self):
        assert pipeline._prompt_for(Settings(language="zh")) == DEFAULT_ZH_PROMPT

    def test_english_does_not_get_the_chinese_prompt(self):
        assert pipeline._prompt_for(Settings(language="en")) is None

    def test_custom_prompt_applies_to_any_language(self):
        settings = Settings(language="en", initial_prompt="Hello there.")
        assert pipeline._prompt_for(settings) == "Hello there."

    def test_blank_prompt_becomes_none(self):
        assert pipeline._prompt_for(Settings(language="zh", initial_prompt="  ")) is None


class TestBuildSubtitle:
    def test_converts_to_simplified(self):
        cues = pipeline._build_subtitle(
            FakeTranscriber.words, "zh", Settings(chinese_variant="s"))
        assert "天气" in cues[0].text          # 氣 -> 气
        assert "天氣" not in cues[0].text

    def test_keeps_traditional_when_asked(self):
        cues = pipeline._build_subtitle(
            FakeTranscriber.words, "zh", Settings(chinese_variant="t"))
        assert "天氣" in cues[0].text

    def test_no_conversion_for_english(self):
        words = [Word(0.0, 0.5, " hello"), Word(0.5, 1.0, " world")]
        cues = pipeline._build_subtitle(words, "en", Settings(chinese_variant="s"))
        assert cues[0].text == "hello world"

    def test_junk_is_filtered_out(self):
        words = [Word(0.0, 2.0, "请不吝点赞订阅转发打赏支持明镜与点点栏目")]
        assert pipeline._build_subtitle(words, "zh", Settings()) == []


class TestWriteSrtWhenLocked:
    """Windows: phần mềm diệt virus khoá file vừa ghi, os.replace văng WinError 32."""

    def cue(self):
        from videoocr.subtitle import Cue
        return [Cue(0.0, 1.0, "你好")]

    def test_retries_until_the_lock_clears(self, tmp_path, monkeypatch):
        from pathlib import Path

        calls = {"n": 0}
        real = Path.replace

        def flaky(self, target):
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError(32, "file dang bi khoa")
            return real(self, target)

        monkeypatch.setattr(Path, "replace", flaky)
        monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)

        target = tmp_path / "phim.srt"
        pipeline._write_srt(self.cue(), target)
        assert target.read_text(encoding="utf-8-sig").startswith("1\n")
        assert calls["n"] == 3

    def test_falls_back_to_direct_write(self, tmp_path, monkeypatch):
        from pathlib import Path

        def always_locked(self, target):
            raise PermissionError(32, "file dang bi khoa")

        monkeypatch.setattr(Path, "replace", always_locked)
        monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)

        target = tmp_path / "phim.srt"
        pipeline._write_srt(self.cue(), target)
        # Công nhận dạng không được phép mất chỉ vì đổi tên hỏng.
        assert "你好" in target.read_text(encoding="utf-8-sig")
        assert not (tmp_path / "phim.srt.part").exists()

    def test_error_says_where_the_result_is(self, tmp_path, monkeypatch):
        from pathlib import Path

        def always_locked(self, target):
            raise PermissionError(32, "file dang bi khoa")

        def cannot_write(self, data, encoding=None):
            if self.name.endswith(".part"):
                return len(data)
            raise PermissionError(32, "dich cung bi khoa")

        monkeypatch.setattr(Path, "replace", always_locked)
        monkeypatch.setattr(Path, "write_text", cannot_write)
        monkeypatch.setattr(pipeline.time, "sleep", lambda s: None)

        with pytest.raises(RuntimeError) as info:
            pipeline._write_srt(self.cue(), tmp_path / "phim.srt")
        assert "phim.srt.part" in str(info.value)


class TestRecoverPartials:
    def test_renames_leftover_part_file(self, tmp_path):
        (tmp_path / "2.srt.part").write_text("1\n", encoding="utf-8")
        rescued = pipeline.recover_partials(tmp_path)
        assert [p.name for p in rescued] == ["2.srt"]
        assert (tmp_path / "2.srt").exists()
        assert not (tmp_path / "2.srt.part").exists()

    def test_leaves_part_alone_when_target_exists(self, tmp_path):
        (tmp_path / "2.srt").write_text("that", encoding="utf-8")
        (tmp_path / "2.srt.part").write_text("do", encoding="utf-8")
        assert pipeline.recover_partials(tmp_path) == []
        assert (tmp_path / "2.srt").read_text(encoding="utf-8") == "that"

    def test_ignores_empty_part_file(self, tmp_path):
        (tmp_path / "2.srt.part").write_bytes(b"")
        assert pipeline.recover_partials(tmp_path) == []

    def test_reaches_into_subfolders(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "3.srt.part").write_text("1\n", encoding="utf-8")
        assert len(pipeline.recover_partials(tmp_path)) == 1

    def test_skips_subfolders_when_not_recursive(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "3.srt.part").write_text("1\n", encoding="utf-8")
        assert pipeline.recover_partials(tmp_path, recursive=False) == []

    def test_nothing_to_do(self, tmp_path):
        assert pipeline.recover_partials(tmp_path) == []

    def test_run_rescues_before_processing(self, stub_environment, folder):
        (folder / "phim1.srt.part").write_text(
            "1\n00:00:01,000 --> 00:00:02,000\ncu\n", encoding="utf-8")
        summary = pipeline.run(make_settings(folder))
        assert (folder / "phim1.srt").exists()
        # Đã cứu được nên coi như đã có phụ đề, không nhận dạng lại nữa.
        assert [p.name for p in summary.skipped] == ["phim1.mp4"]


class TestWriteSrt:
    def test_writes_utf8_with_bom(self, tmp_path):
        from videoocr.subtitle import Cue

        target = tmp_path / "out.srt"
        pipeline._write_srt([Cue(0.0, 1.0, "你好")], target)
        assert target.read_bytes().startswith(b"\xef\xbb\xbf")
        assert target.read_text(encoding="utf-8-sig").startswith("1\n")

    def test_leaves_no_partial_file_behind(self, tmp_path):
        from videoocr.subtitle import Cue

        target = tmp_path / "out.srt"
        pipeline._write_srt([Cue(0.0, 1.0, "你好")], target)
        assert list(tmp_path.glob("*.part")) == []


class TestRun:
    def test_writes_one_srt_per_video(self, stub_environment, folder):
        summary = pipeline.run(make_settings(folder))
        assert len(summary.done) == 2
        assert (folder / "phim1.srt").exists()
        assert (folder / "phim2.srt").exists()

    def test_skips_videos_that_already_have_srt(self, stub_environment, folder):
        (folder / "phim1.srt").write_text("1\n", encoding="utf-8")
        summary = pipeline.run(make_settings(folder))
        assert [p.name for p in summary.skipped] == ["phim1.mp4"]
        assert len(summary.done) == 1

    def test_overwrite_redoes_everything(self, stub_environment, folder):
        (folder / "phim1.srt").write_text("cũ", encoding="utf-8")
        summary = pipeline.run(make_settings(folder, overwrite=True))
        assert len(summary.done) == 2
        assert "cũ" not in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_one_bad_file_does_not_stop_the_batch(self, stub_environment, folder, monkeypatch):
        def explode(video, out_wav):
            if video.name == "phim1.mp4":
                raise RuntimeError("file hỏng")
            out_wav.write_bytes(b"RIFF")
            return out_wav

        monkeypatch.setattr(pipeline.audio_mod, "extract_audio", explode)
        summary = pipeline.run(make_settings(folder))
        assert len(summary.failed) == 1
        assert len(summary.done) == 1
        assert (folder / "phim2.srt").exists()

    def test_cancel_stops_before_finishing(self, stub_environment, folder):
        cancel = threading.Event()
        cancel.set()
        summary = pipeline.run(make_settings(folder), cancel=cancel)
        assert summary.cancelled
        assert summary.done == []

    def test_emits_scan_and_finished_events(self, stub_environment, folder):
        events = []
        pipeline.run(make_settings(folder), emit=events.append)
        kinds = [e.kind for e in events]
        assert kinds[0] == "scan"
        assert kinds[-1] == "finished"
        assert kinds.count("file_done") == 2

    def test_empty_folder_finishes_cleanly(self, stub_environment, tmp_path):
        summary = pipeline.run(make_settings(tmp_path))
        assert summary.done == []
        assert summary.failed == []

    def test_missing_folder_raises(self, stub_environment, tmp_path):
        with pytest.raises(NotADirectoryError):
            pipeline.run(make_settings(tmp_path / "không-có"))

    def test_mandarin_prompt_reaches_the_model(self, stub_environment, folder):
        pipeline.run(make_settings(folder))
        assert stub_environment["instance"].seen_prompt == DEFAULT_ZH_PROMPT


class FakeTranslator:
    """Đóng thế GeminiTranslator: thêm tiền tố VI: cho mỗi câu."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.model = "gemini-gia"
        self.pool = ["k1"]
        self.seen: list[list[str]] = []
        self.speakers_seen = []
        self.diarizer_loaded = []

    def translate(self, texts, log=None, on_progress=None, should_cancel=None, speakers=None):
        self.seen.append(list(texts))
        self.speakers_seen.append(speakers)
        if FakeDiarizer.instances:
            self.diarizer_loaded.append(FakeDiarizer.instances[-1].loaded)
        return [f"VI:{t}" for t in texts]

    def key_report(self):
        return "key #1 (...k1): 1 lượt"


@pytest.fixture
def stub_translator(monkeypatch):
    made = {}

    def make(**kwargs):
        made["instance"] = FakeTranslator(**kwargs)
        return made["instance"]

    monkeypatch.setattr(pipeline, "GeminiTranslator", make)
    return made


def translating_settings(folder, **overrides):
    return make_settings(
        folder, translate_enabled=True, gemini_keys=["k1"], **overrides)


class TestTranslationDuringRun:
    """Sơ đồ file: video -> phim.stt (nguyên ngữ) -> phim.srt (tiếng Việt)."""

    def test_final_srt_is_vietnamese(self, stub_environment, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_stt_is_cleaned_up_by_default(self, stub_environment, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        assert not (folder / "phim1.stt").exists()
        assert not (folder / "phim2.stt").exists()

    def test_stt_is_kept_when_asked(self, stub_environment, stub_translator, folder):
        pipeline.run(translating_settings(folder, keep_stt=True))
        assert (folder / "phim1.stt").exists()
        assert "天气" in (folder / "phim1.stt").read_text(encoding="utf-8-sig")

    def test_timings_survive_translation(self, stub_environment, stub_translator, folder):
        from videoocr.subtitle import parse_srt

        pipeline.run(translating_settings(folder, keep_stt=True))
        source = parse_srt((folder / "phim1.stt").read_text(encoding="utf-8-sig"))
        final = parse_srt((folder / "phim1.srt").read_text(encoding="utf-8-sig"))
        assert [(c.start, c.end) for c in source] == [(c.start, c.end) for c in final]

    def test_without_translation_srt_holds_the_original(self, stub_environment, folder):
        pipeline.run(make_settings(folder))
        assert "天气" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")
        # .stt chỉ là bản trung gian, không để nó nằm lại làm rác.
        assert not (folder / "phim1.stt").exists()

    def test_missing_keys_skips_translation_without_failing(self, stub_environment, folder):
        # Không vá GeminiTranslator: bản thật sẽ từ chối vì danh sách key rỗng.
        summary = pipeline.run(make_settings(folder, translate_enabled=True, gemini_keys=[]))
        assert len(summary.done) == 2
        assert "天气" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_failed_translation_keeps_the_stt_for_a_retry(
        self, stub_environment, stub_translator, folder, monkeypatch
    ):
        def explode(*args, **kwargs):
            raise RuntimeError("Gemini hỏng")

        monkeypatch.setattr(FakeTranslator, "translate", explode)
        summary = pipeline.run(translating_settings(folder))

        # Video không bị tính là lỗi, và công nhận dạng vẫn còn nguyên trong .stt.
        assert len(summary.done) == 2
        assert (folder / "phim1.stt").exists()
        assert not (folder / "phim1.srt").exists()

    def test_second_run_reuses_the_stt(self, stub_environment, stub_translator, folder,
                                       monkeypatch):
        """Gemini hỏng lượt đầu; lượt sau phải dịch tiếp chứ không nhận dạng lại."""
        calls = {"n": 0}
        working = FakeTranslator.translate

        def flaky(self, texts, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("Gemini hỏng")
            return working(self, texts, **kwargs)

        monkeypatch.setattr(FakeTranslator, "translate", flaky)
        pipeline.run(translating_settings(folder))
        assert (folder / "phim1.stt").exists()
        assert not (folder / "phim1.srt").exists()

        events = []
        pipeline.run(translating_settings(folder), emit=events.append)
        assert any("Dùng lại" in e.message for e in events)
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")


class TestTranslateExisting:
    def stt(self, folder, name="phim1"):
        target = folder / f"{name}.stt"
        target.write_text(
            "1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8-sig")
        return target

    def test_translates_stt_without_transcribing(self, stub_translator, folder):
        self.stt(folder)
        summary = pipeline.translate_existing(translating_settings(folder))
        assert len(summary.done) == 1
        assert "VI:你好" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_removes_stt_afterwards(self, stub_translator, folder):
        self.stt(folder)
        pipeline.translate_existing(translating_settings(folder))
        assert not (folder / "phim1.stt").exists()

    def test_keeps_stt_when_asked(self, stub_translator, folder):
        self.stt(folder)
        pipeline.translate_existing(translating_settings(folder, keep_stt=True))
        assert (folder / "phim1.stt").exists()

    def test_skips_video_without_stt(self, stub_translator, folder):
        summary = pipeline.translate_existing(translating_settings(folder))
        assert summary.done == []

    def test_skips_when_final_srt_exists(self, stub_translator, folder):
        self.stt(folder)
        (folder / "phim1.srt").write_text("cũ", encoding="utf-8-sig")
        summary = pipeline.translate_existing(translating_settings(folder))
        assert [p.name for p in summary.skipped] == ["phim1.mp4"]

    def test_overwrite_redoes_translation(self, stub_translator, folder):
        self.stt(folder)
        (folder / "phim1.srt").write_text("cũ", encoding="utf-8-sig")
        pipeline.translate_existing(translating_settings(folder, overwrite=True))
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_cancel_stops_the_batch(self, stub_translator, folder):
        self.stt(folder, "phim1")
        self.stt(folder, "phim2")
        cancel = threading.Event()
        cancel.set()
        summary = pipeline.translate_existing(translating_settings(folder), cancel=cancel)
        assert summary.cancelled

    def test_missing_folder_raises(self, stub_translator, tmp_path):
        with pytest.raises(NotADirectoryError):
            pipeline.translate_existing(translating_settings(tmp_path / "khong-co"))

    def test_reports_total_time(self, stub_translator, folder):
        self.stt(folder)
        events = []
        pipeline.translate_existing(translating_settings(folder), emit=events.append)
        assert "Tổng thời gian" in events[-1].message


class TestFormatDuration:
    def test_seconds(self):
        assert pipeline.format_duration(12.3) == "12 giây"

    def test_minutes(self):
        assert pipeline.format_duration(754) == "12 phút 34 giây"

    def test_hours(self):
        assert pipeline.format_duration(7384) == "2 giờ 3 phút"

    def test_zero(self):
        assert pipeline.format_duration(0) == "0 giây"

    def test_negative_clamped(self):
        assert pipeline.format_duration(-5) == "0 giây"


# ===== Chế độ văn bản ======================================================

from videoocr.editor import DocumentEditor  # noqa: E402


class FakeEditor(DocumentEditor):
    """Đóng thế DocumentEditor: mỗi câu thành một đoạn, tóm tắt cố định.

    Giữ nguyên edit_full thật để thử cách nó ghép biên tập với tóm tắt, dàn trang;
    chỉ thay những chỗ gọi AI. Lượt gộp không trả kèm tóm tắt, nên lượt riêng
    cho tóm tắt, dàn trang luôn chạy.
    """

    def __init__(self, fail: bool = False):
        client = type("Client", (), {"model": "gemini-gia",
                                     "key_report": lambda self: "ok"})()
        super().__init__(client)
        self.fail = fail
        self.seen: list[list[str]] = []

    def _checked(self, lines, previous, log, label, summary=False, layout=False):
        return self.edit(lines), None

    def extras(self, paragraphs, summary=True, layout=True, log=None):
        return (self.summarize(paragraphs) if summary else None,
                self.layout(paragraphs) if layout else None)

    def edit(self, lines, log=None, on_progress=None, should_cancel=None):
        self.seen.append(list(lines))
        if self.fail:
            raise pipeline.TranslationError("Gemini hỏng")
        if on_progress:
            on_progress(1, 1)
        return [f"Đoạn: {line}" for line in lines]

    def summarize(self, paragraphs, log=None):
        from videoocr.editor import DocSummary
        return DocSummary(title="Tiêu đề thử", overview="Tổng quan.", points=["Ý một."])

    def layout(self, paragraphs, log=None):
        from videoocr.editor import DocLayout
        self.laid_out = list(paragraphs)
        return DocLayout(headings={1: "Mục thử"} if len(paragraphs) > 2 else {})


@pytest.fixture
def stub_editor(monkeypatch):
    made = {"fail": False}

    def make(settings, emit):
        made["instance"] = FakeEditor(fail=made["fail"])
        return made["instance"]

    monkeypatch.setattr(pipeline, "_make_editor", make)
    return made


def doc_settings(folder, **overrides):
    return make_settings(folder, gemini_keys=["k1"], doc_language="vi", **overrides)


class TestDocuments:
    def test_writes_txt_and_docx_per_video(self, stub_environment, stub_editor, folder):
        summary = pipeline.run_documents(doc_settings(folder))
        assert len(summary.done) == 2
        for name in ("phim1", "phim2"):
            assert (folder / f"{name}.txt").read_text(encoding="utf-8-sig").strip()
            assert (folder / f"{name}.docx").stat().st_size > 0
        assert not list(folder.glob("*.part"))

    def test_uses_document_language_not_subtitle_language(self, stub_environment,
                                                          stub_editor, folder):
        seen = {}
        original = FakeTranscriber.transcribe

        def spy(self, wav, language=None, initial_prompt=None, on_progress=None):
            seen["language"], seen["prompt"] = language, initial_prompt
            return original(self, wav, language, initial_prompt, on_progress)

        FakeTranscriber.transcribe = spy
        try:
            pipeline.run_documents(doc_settings(folder, language="zh"))
        finally:
            FakeTranscriber.transcribe = original
        # Câu mồi làm Whisper đọc lặp và đè lên lời thật, nên không dùng.
        assert seen == {"language": "vi", "prompt": None}

    def test_docx_contains_edited_text_and_summary(self, stub_environment, stub_editor, folder):
        import io
        from docx import Document

        pipeline.run_documents(doc_settings(folder))
        document = Document(io.BytesIO((folder / "phim1.docx").read_bytes()))
        text = [p.text for p in document.paragraphs]
        assert text[0] == "Tiêu đề thử"
        assert any(t.startswith("Đoạn: ") for t in text)
        assert "Tóm tắt ý chính" in text

    def test_existing_txt_is_not_transcribed_again(self, stub_environment, stub_editor, folder):
        for name in ("phim1", "phim2"):
            (folder / f"{name}.txt").write_text("Câu có sẵn.\n", encoding="utf-8-sig")
        pipeline.run_documents(doc_settings(folder))
        assert "instance" not in stub_environment     # không nạp model Whisper
        assert stub_editor["instance"].seen == [["Câu có sẵn."], ["Câu có sẵn."]]

    def test_skips_videos_with_docx(self, stub_environment, stub_editor, folder):
        (folder / "phim1.docx").write_bytes(b"x")
        summary = pipeline.run_documents(doc_settings(folder))
        assert [p.name for p in summary.skipped] == ["phim1.mp4"]
        assert [p.name for p in summary.done] == ["phim2.mp4"]

    def test_ai_failure_keeps_txt_and_writes_no_docx(self, stub_environment, stub_editor,
                                                     folder):
        stub_editor["fail"] = True
        events = []
        summary = pipeline.run_documents(doc_settings(folder), emit=events.append)
        assert len(summary.failed) == 2
        assert (folder / "phim1.txt").exists()
        assert not (folder / "phim1.docx").exists()
        done = [e for e in events if e.kind == "file_done"]
        assert all(e.translated == "failed" and e.mode == "docx" for e in done)

    def test_from_text_redoes_existing_docx(self, stub_environment, stub_editor, folder):
        (folder / "phim1.txt").write_text("Câu đã sửa tay.\n", encoding="utf-8-sig")
        (folder / "phim1.docx").write_bytes(b"cu")
        summary = pipeline.run_documents(doc_settings(folder), from_text=True)
        assert [p.name for p in summary.done] == ["phim1.mp4"]
        assert (folder / "phim1.docx").read_bytes() != b"cu"
        assert not (folder / "phim2.docx").exists()

    def test_missing_keys_stops_cleanly(self, stub_environment, folder):
        events = []
        summary = pipeline.run_documents(make_settings(folder, gemini_keys=[]),
                                         emit=events.append)
        assert not summary.done
        assert events[-1].kind == "finished" and events[-1].level == "error"

    def test_emits_stage_events_in_order(self, stub_environment, stub_editor, folder):
        events = []
        pipeline.run_documents(doc_settings(folder), emit=events.append)
        stages = [e.stage for e in events if e.kind == "stage" and e.path.name == "phim1.mp4"]
        # Dàn trang cũng thuộc bước "edit" nên bước này có thể báo hai lần liền.
        steps = [s for i, s in enumerate(stages) if i == 0 or s != stages[i - 1]]
        assert steps == ["txt", "edit", "summary", "docx"]

    def test_no_summary_skips_summary_stage(self, stub_environment, stub_editor, folder):
        events = []
        pipeline.run_documents(doc_settings(folder, doc_summary=False), emit=events.append)
        assert "summary" not in {e.stage for e in events if e.kind == "stage"}


class TestLocalAi:
    """Chọn LLM trên máy: không cần API key."""

    def test_editor_uses_local_client(self, folder):
        from videoocr.localllm import EDIT_CHUNK_CHARS, LocalClient
        settings = make_settings(folder, ai_provider="local", gemini_keys=[],
                                 local_url="localhost:1234", local_model="gemma")
        editor = pipeline._make_editor(settings, lambda event: None)
        assert isinstance(editor.client, LocalClient)
        assert editor.client.model == "gemma"
        assert editor.client.base_url == "http://localhost:1234/v1"
        assert editor.chunk_chars == EDIT_CHUNK_CHARS

    def test_translator_needs_no_key(self, folder):
        from videoocr.localllm import LocalTranslator
        events = []
        settings = make_settings(folder, translate_enabled=True, ai_provider="local",
                                 gemini_keys=[], local_model="qwen")
        translator = pipeline._make_translator(settings, events.append)
        assert isinstance(translator, LocalTranslator)
        assert any("qwen" in e.message for e in events)

    def test_gemini_without_keys_still_skips_translation(self, folder):
        events = []
        settings = make_settings(folder, translate_enabled=True, gemini_keys=[])
        assert pipeline._make_translator(settings, events.append) is None


class TestMagazineOption:
    def test_magazine_layout_is_asked_from_ai(self, stub_environment, stub_editor, folder):
        pipeline.run_documents(doc_settings(folder))
        assert hasattr(stub_editor["instance"], "laid_out")

    def test_plain_option_skips_ai_layout(self, stub_environment, stub_editor, folder):
        import io
        from docx import Document
        pipeline.run_documents(doc_settings(folder, doc_magazine=False))
        assert not hasattr(stub_editor["instance"], "laid_out")
        document = Document(io.BytesIO((folder / "phim1.docx").read_bytes()))
        assert len(document.sections) == 1

    def test_layout_failure_still_writes_docx(self, stub_environment, stub_editor, folder,
                                              monkeypatch):
        def broken(self, paragraphs, log=None):
            raise pipeline.TranslationError("hỏng")
        monkeypatch.setattr(FakeEditor, "layout", broken)
        summary = pipeline.run_documents(doc_settings(folder))
        assert len(summary.done) == 2
        assert (folder / "phim1.docx").exists()


class TestChosenVideos:
    """Giao diện gửi đúng các video đã tích, theo thứ tự đang hiện trên bảng."""

    def test_documents_follow_given_order_and_selection(self, stub_environment, stub_editor,
                                                        folder):
        events = []
        chosen = [folder / "phim2.mp4", folder / "phim1.mp4"]
        pipeline.run_documents(doc_settings(folder), emit=events.append, videos=chosen)
        started = [e.path.name for e in events if e.kind == "file_start"]
        assert started == ["phim2.mp4", "phim1.mp4"]

    def test_unchosen_videos_are_left_alone(self, stub_environment, stub_editor, folder):
        summary = pipeline.run_documents(doc_settings(folder), videos=[folder / "phim2.mp4"])
        assert [p.name for p in summary.done] == ["phim2.mp4"]
        assert not (folder / "phim1.docx").exists()

    def test_subtitles_follow_given_order(self, stub_environment, folder):
        events = []
        pipeline.run(make_settings(folder), emit=events.append,
                     videos=[folder / "phim2.mp4", folder / "phim1.mp4"])
        started = [e.path.name for e in events if e.kind == "file_start"]
        assert started == ["phim2.mp4", "phim1.mp4"]

    def test_missing_files_are_dropped(self, stub_environment, stub_editor, folder):
        summary = pipeline.run_documents(doc_settings(folder),
                                         videos=[folder / "mat.mp4", folder / "phim1.mp4"])
        assert [p.name for p in summary.done] == ["phim1.mp4"]


@pytest.fixture
def text_folder(tmp_path):
    """Một video kèm .txt/.docx của nó, cùng hai file văn bản lẻ."""
    from videoocr.document import DocInfo, render_docx
    (tmp_path / "phim.mp4").write_bytes(b"x")
    (tmp_path / "ghi chep.txt").write_text("câu một.\ncâu hai.\n", encoding="utf-8")
    (tmp_path / "bai viet.docx").write_bytes(render_docx(
        DocInfo(title="Tiêu đề cũ", source="x"), ["Đoạn một của bài.", "Đoạn hai của bài."]))
    (tmp_path / "bai viet (dàn trang).docx").write_bytes(b"x")
    return tmp_path


class TestTextSources:
    """File .txt/.docx lẻ: không nhận dạng; .docx chỉ tóm tắt và dàn trang lại."""

    def settings(self, folder, **overrides):
        settings = Settings(input_dir=str(folder), gemini_keys=["k1"], doc_language="vi")
        for key, value in overrides.items():
            setattr(settings, key, value)
        return settings

    def test_text_files_skip_transcription(self, text_folder, stub_editor, monkeypatch):
        def no_model(*a, **k):
            raise AssertionError("không được nạp model nhận dạng")
        monkeypatch.setattr(pipeline, "_load_transcriber", no_model)
        chosen = [text_folder / "ghi chep.txt", text_folder / "bai viet.docx"]
        summary = pipeline.run_documents(self.settings(text_folder, overwrite=True), videos=chosen)
        assert summary.done == chosen
        editor = stub_editor["instance"]
        assert editor.seen == [["câu một.", "câu hai."]]       # chỉ .txt qua bước biên tập
        out = Document(io.BytesIO((text_folder / "bai viet (dàn trang).docx").read_bytes()))
        texts = [p.text for p in out.paragraphs]
        assert "Đoạn một của bài." in texts and "Tóm tắt ý chính" in texts
        assert (text_folder / "bai viet.docx").read_bytes()                 # bản gốc còn nguyên
        assert (text_folder / "ghi chep.docx").exists()

    def test_existing_output_is_skipped_without_overwrite(self, text_folder, stub_editor):
        summary = pipeline.run_documents(self.settings(text_folder),
                                         videos=[text_folder / "bai viet.docx"])
        assert summary.skipped == [text_folder / "bai viet.docx"] and not summary.done

    def test_folder_run_without_list_takes_videos_only(self, text_folder, stub_editor):
        videos = pipeline._videos(text_folder, self.settings(text_folder), None)
        assert [v.name for v in videos] == ["phim.mp4"]

    def test_subtitle_mode_ignores_text_files(self, text_folder):
        chosen = [text_folder / "phim.mp4", text_folder / "ghi chep.txt"]
        videos = pipeline._videos(text_folder, self.settings(text_folder), chosen)
        assert videos == [text_folder / "phim.mp4"]


class FakeSeparator:
    """Đóng thế VocalSeparator: ghi ra file giọng giả, ghi lại đã tách video nào."""

    instances = []

    def __init__(self, folder, fail=False):
        self.folder = folder
        self.fail = fail
        self.separated = []
        self.loaded = False
        FakeSeparator.instances.append(self)

    def load(self):
        self.loaded = True

    def separate(self, video, out_wav):
        if self.fail:
            raise pipeline.separator_mod.SeparationError("Tách giọng hỏng.")
        self.separated.append(video.name)
        out_wav.write_bytes(b"RIFF-vocals")
        return out_wav

    def unload(self):
        self.loaded = False


class TestVocalSeparation:
    @pytest.fixture
    def seen(self, stub_environment, monkeypatch):
        """Ghi lại file WAV Whisper nhận được, và nó có phải bản tách giọng không."""
        FakeSeparator.instances = []
        monkeypatch.setattr(pipeline.separator_mod, "available", lambda: True)
        monkeypatch.setattr(pipeline.separator_mod, "VocalSeparator", FakeSeparator)
        heard = []
        original = FakeTranscriber.transcribe

        def transcribe(self, wav, **kwargs):
            heard.append((wav.name, wav.read_bytes()))
            return original(self, wav, **kwargs)

        monkeypatch.setattr(FakeTranscriber, "transcribe", transcribe)
        return heard

    def test_off_by_default(self, seen, folder):
        assert Settings().vocal_separation is False
        pipeline.run(make_settings(folder))
        assert FakeSeparator.instances == []
        assert all(data == b"RIFF" for _, data in seen)

    def test_whisper_hears_the_vocals(self, seen, folder, tmp_path):
        events = []
        summary = pipeline.run(make_settings(folder, vocal_separation=True), events.append)
        assert len(summary.done) == 2
        separator = FakeSeparator.instances[0]
        assert separator.separated == ["phim1.mp4", "phim2.mp4"]
        assert separator.folder.name == pipeline.SEPARATION_FOLDER
        assert [data for _, data in seen] == [b"RIFF-vocals", b"RIFF-vocals"]
        assert any("Đang tách giọng" in e.message for e in events)

    def test_missing_library_falls_back_to_original(self, seen, folder, monkeypatch):
        monkeypatch.setattr(pipeline.separator_mod, "available", lambda: False)
        events = []
        summary = pipeline.run(make_settings(folder, vocal_separation=True), events.append)
        assert len(summary.done) == 2
        assert FakeSeparator.instances == []
        assert all(data == b"RIFF" for _, data in seen)
        assert any(e.level == "warn" and "setup_gpu.bat" in e.message for e in events)

    def test_failed_separation_uses_original(self, seen, folder, monkeypatch):
        monkeypatch.setattr(pipeline.separator_mod, "VocalSeparator",
                            lambda folder: FakeSeparator(folder, fail=True))
        events = []
        summary = pipeline.run(make_settings(folder, vocal_separation=True), events.append)
        assert len(summary.done) == 2
        assert all(data == b"RIFF" for _, data in seen)
        assert any(e.level == "warn" and "Nhận dạng bản gốc" in e.message for e in events)


class FakeReader:
    """Đóng thế SubtitleReader: trả về sẵn hai khối phụ đề đọc từ hình."""

    made = []

    def __init__(self, language):
        self.language = language
        self.regions = []
        self.loaded = False
        self.device = "cpu"
        self.note = ""
        FakeReader.made.append(self)

    def load(self):
        self.loaded = True

    def unload(self):
        self.loaded = False

    def read(self, video, region, on_progress=None):
        from videoocr.subtitle import Cue
        self.regions.append(region)
        if on_progress is not None:
            on_progress(5.0)
        return [Cue(1.0, 2.5, "吉米，大家都去赶集了"), Cue(3.0, 4.0, "桌上有水果，可以吃")]


class TestOcrSource:
    @pytest.fixture
    def ocr_env(self, stub_environment, monkeypatch):
        FakeReader.made = []
        monkeypatch.setattr(pipeline.ocr_mod, "available", lambda: True)
        monkeypatch.setattr(pipeline.ocr_mod, "SubtitleReader", FakeReader)
        extracted = []
        monkeypatch.setattr(pipeline.audio_mod, "extract_audio",
                            lambda video, wav: extracted.append(video) or wav)
        return stub_environment, extracted

    def test_reads_subtitles_without_whisper_or_audio(self, ocr_env, folder):
        created, extracted = ocr_env
        settings = make_settings(folder, subtitle_source="ocr",
                                 ocr_region=[0.1, 0.8, 0.8, 0.15])
        summary = pipeline.run(settings)
        assert len(summary.done) == 2
        assert "instance" not in created          # không nạp Whisper
        assert extracted == []                    # không tách audio
        reader = FakeReader.made[0]
        assert reader.language == "zh"
        assert reader.regions[0] == pipeline.ocr_mod.Region(0.1, 0.8, 0.8, 0.15)
        text = (folder / "phim1.srt").read_text(encoding="utf-8-sig")
        assert "吉米，大家都去赶集了" in text and "00:00:01,000 --> 00:00:02,500" in text

    def test_missing_rapidocr_stops_with_a_clear_message(self, ocr_env, folder, monkeypatch):
        monkeypatch.setattr(pipeline.ocr_mod, "available", lambda: False)
        with pytest.raises(RuntimeError, match="RapidOCR"):
            pipeline.run(make_settings(folder, subtitle_source="ocr"))

    def test_nothing_read_is_reported_per_video(self, ocr_env, folder, monkeypatch):
        monkeypatch.setattr(FakeReader, "read", lambda self, video, region, on_progress=None: [])
        summary = pipeline.run(make_settings(folder, subtitle_source="ocr"))
        assert len(summary.failed) == 2
        assert "vùng phụ đề" in summary.failed[0][1]


    def test_logs_which_device_reads(self, ocr_env, folder, monkeypatch):
        def on_gpu(self):
            self.loaded, self.device = True, "cuda"

        monkeypatch.setattr(FakeReader, "load", on_gpu)
        events = []
        pipeline.run(make_settings(folder, subtitle_source="ocr"), events.append)
        assert any("GPU (CUDA)" in e.message for e in events)

    def test_gpu_fallback_is_a_warning(self, ocr_env, folder, monkeypatch):
        def fell_back(self):
            self.loaded, self.note = True, "Không đọc chữ bằng GPU được (hỏng), dùng CPU."

        monkeypatch.setattr(FakeReader, "load", fell_back)
        events = []
        summary = pipeline.run(make_settings(folder, subtitle_source="ocr"), events.append)
        assert len(summary.done) == 2
        assert any(e.level == "warn" and "dùng CPU" in e.message for e in events)
        assert any("setup_gpu.bat" in e.message for e in events)


class TestAiAfterAll:
    """"Nhận dạng hết rồi mới dịch": nghe xong cả loạt, trả Whisper, rồi AI mới chạy."""

    @pytest.fixture
    def timeline(self, stub_environment, monkeypatch):
        steps = []
        listen, release = FakeTranscriber.transcribe, FakeTranscriber.unload

        def transcribe(self, wav, **kwargs):
            steps.append("nghe")
            return listen(self, wav, **kwargs)

        def unload(self):
            if self.loaded:
                steps.append("trả")
            release(self)

        monkeypatch.setattr(FakeTranscriber, "transcribe", transcribe)
        monkeypatch.setattr(FakeTranscriber, "unload", unload)
        original = FakeTranslator.translate

        def translate(self, texts, **kwargs):
            steps.append("dịch")
            return original(self, texts, **kwargs)

        monkeypatch.setattr(FakeTranslator, "translate", translate)
        return steps

    def test_off_by_default_translates_each_video_right_away(self, timeline, stub_translator,
                                                             folder):
        assert Settings().ai_after_all is False
        pipeline.run(translating_settings(folder))
        assert timeline == ["nghe", "dịch", "nghe", "dịch", "trả"]

    def test_recognises_all_then_releases_then_translates(self, timeline, stub_translator,
                                                          folder):
        events = []
        summary = pipeline.run(translating_settings(folder, ai_after_all=True), events.append)
        assert timeline == ["nghe", "nghe", "trả", "dịch", "dịch"]
        assert len(summary.done) == 2
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")
        assert not list(folder.glob("*.stt"))
        waiting = [e for e in events if e.kind == "recognized"]
        assert [e.path.name for e in waiting] == ["phim1.mp4", "phim2.mp4"]
        assert any("Trả Whisper khỏi card" in e.message for e in events)
        done = [e for e in events if e.kind == "file_done"]
        assert all(e.stage == "translate" and e.translated == "done" for e in done)

    def test_without_translation_nothing_changes(self, timeline, folder):
        pipeline.run(make_settings(folder, ai_after_all=True))
        assert timeline == ["nghe", "nghe", "trả"]

    def test_cancel_during_recognition_skips_translation(self, timeline, stub_translator,
                                                         folder):
        cancel = threading.Event()

        def stop_after_first(event):
            if event.kind == "recognized":
                cancel.set()

        summary = pipeline.run(translating_settings(folder, ai_after_all=True),
                               stop_after_first, cancel)
        assert summary.cancelled
        assert "dịch" not in timeline
        assert (folder / "phim1.stt").exists()        # bản nguyên ngữ còn để chạy tiếp

    def test_failed_video_is_left_out_of_translation(self, timeline, stub_translator,
                                                     folder, monkeypatch):
        listen = FakeTranscriber.transcribe

        def flaky(self, wav, **kwargs):
            if wav.name.startswith("00000"):
                raise RuntimeError("hỏng")
            return listen(self, wav, **kwargs)

        monkeypatch.setattr(FakeTranscriber, "transcribe", flaky)
        summary = pipeline.run(translating_settings(folder, ai_after_all=True))
        assert [video.name for video, _ in summary.failed] == ["phim1.mp4"]
        assert [video.name for video in summary.done] == ["phim2.mp4"]

    def test_documents_edit_after_all_transcribed(self, timeline, stub_editor, folder,
                                                  monkeypatch):
        make = pipeline._make_document

        def edit(*args, **kwargs):
            timeline.append("biên tập")
            return make(*args, **kwargs)

        monkeypatch.setattr(pipeline, "_make_document", edit)
        summary = pipeline.run_documents(doc_settings(folder, ai_after_all=True))
        assert timeline == ["nghe", "nghe", "trả", "biên tập", "biên tập"]
        assert len(summary.done) == 2
        assert (folder / "phim2.docx").stat().st_size > 0

    def test_documents_default_interleaves(self, timeline, stub_editor, folder, monkeypatch):
        make = pipeline._make_document

        def edit(*args, **kwargs):
            timeline.append("biên tập")
            return make(*args, **kwargs)

        monkeypatch.setattr(pipeline, "_make_document", edit)
        pipeline.run_documents(doc_settings(folder))
        assert timeline == ["nghe", "biên tập", "nghe", "biên tập", "trả"]

class FakeDiarizer:
    """Đóng thế speakers.Diarizer: mọi câu do một người nữ (N1) nói."""

    instances = []
    fail = False

    def __init__(self, model_dir, log=None):
        self.model_dir = model_dir
        self.device = "cuda"
        self.loaded = False
        self.detected = []
        FakeDiarizer.instances.append(self)

    def load(self):
        self.loaded = True

    def detect(self, wav, cues):
        from videoocr.speakers import Speaker, SpeakerMap
        if FakeDiarizer.fail:
            raise pipeline.speakers_mod.SpeakerError("Hết VRAM khi tách người nói.")
        self.detected.append(wav)
        return SpeakerMap({"N1": Speaker("female", 220, 1.8)}, ["N1"] * len(cues))

    def unload(self):
        self.loaded = False


@pytest.fixture
def diar(stub_environment, monkeypatch):
    FakeDiarizer.instances = []
    FakeDiarizer.fail = False
    monkeypatch.setattr(pipeline.speakers_mod, "available", lambda: True)
    monkeypatch.setattr(pipeline.speakers_mod, "Diarizer", FakeDiarizer)
    return FakeDiarizer


def srt_blocks(path):
    from videoocr.subtitle import parse_srt
    return parse_srt(path.read_text(encoding="utf-8-sig"))


class TestSpeakers:
    def test_defaults_on(self):
        assert Settings().speaker_detection is True and Settings().speaker_export is True

    def test_file_kept_next_to_srt_after_translation(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        side = folder / "phim1.speakers.json"
        assert side.exists() and not (folder / "phim1.stt").exists()
        data = json.loads(side.read_text(encoding="utf-8"))
        blocks = srt_blocks(folder / "phim1.srt")
        assert len(data["cues"]) == len(blocks)
        assert [(c["start"], c["end"]) for c in data["cues"]] == \
            [(round(b.start, 2), round(b.end, 2)) for b in blocks]
        assert all(s["gender"] in ("male", "female", "unknown") for s in data["speakers"].values())

    def test_translator_gets_speakers(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        seen = stub_translator["instance"].speakers_seen
        assert len(seen) == 2 and seen[0].cues[0] == "N1"

    def test_log_line_per_video(self, diar, stub_translator, folder):
        events = []
        pipeline.run(translating_settings(folder), events.append)
        lines = [e.message for e in events if e.message.startswith("Người nói:")]
        assert len(lines) == 2 and "1 người (N1 nữ)" in lines[0]

    def test_export_off_removes_file_with_stt(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder, speaker_export=False))
        assert (folder / "phim1.srt").exists()
        assert not (folder / "phim1.speakers.json").exists()
        assert stub_translator["instance"].speakers_seen[0] is not None

    def test_export_off_keep_stt_keeps_file(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder, speaker_export=False, keep_stt=True))
        assert (folder / "phim1.stt").exists() and (folder / "phim1.speakers.json").exists()

    def test_no_translation_with_export_still_detects(self, diar, folder):
        pipeline.run(make_settings(folder))
        assert len(FakeDiarizer.instances[0].detected) == 2
        assert (folder / "phim1.srt").exists() and (folder / "phim1.speakers.json").exists()
        assert not (folder / "phim1.stt").exists()

    def test_no_translation_no_export_skips(self, diar, folder):
        pipeline.run(make_settings(folder, speaker_export=False))
        assert FakeDiarizer.instances == []

    def test_detection_off_skips(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder, speaker_detection=False))
        assert FakeDiarizer.instances == []
        assert stub_translator["instance"].speakers_seen == [None, None]

    def test_stale_file_removed_when_detection_off(self, diar, stub_translator, folder):
        (folder / "phim1.speakers.json").write_text('{"version": 1}', encoding="utf-8")
        (folder / "phim1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\ncũ\n",
                                          encoding="utf-8")
        pipeline.run(translating_settings(folder, speaker_detection=False, overwrite=True))
        assert not (folder / "phim1.speakers.json").exists()

    def test_skipped_video_file_untouched(self, diar, stub_translator, folder):
        (folder / "phim1.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\ncũ\n",
                                          encoding="utf-8")
        (folder / "phim1.speakers.json").write_text('{"giu": 1}', encoding="utf-8")
        pipeline.run(translating_settings(folder))
        assert (folder / "phim1.speakers.json").read_text(encoding="utf-8") == '{"giu": 1}'

    def test_detection_error_does_not_fail_video(self, diar, stub_translator, folder):
        FakeDiarizer.fail = True
        (folder / "phim1.speakers.json").write_text('{"version": 1}', encoding="utf-8")
        events = []
        summary = pipeline.run(translating_settings(folder, overwrite=True), events.append)
        assert len(summary.done) == 2 and not summary.failed
        assert any(e.level == "warn" and "Hết VRAM" in e.message for e in events)
        assert not (folder / "phim1.speakers.json").exists()
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")
        assert stub_translator["instance"].speakers_seen == [None, None]

    def test_missing_library_logs_once(self, diar, stub_translator, folder, monkeypatch):
        monkeypatch.setattr(pipeline.speakers_mod, "available", lambda: False)
        events = []
        summary = pipeline.run(translating_settings(folder), events.append)
        assert len(summary.done) == 2
        assert len([e for e in events if "nhận người nói" in e.message
                    and "setup_gpu.bat" in e.message]) == 1
        assert FakeDiarizer.instances == []

    def test_load_failure_warns_and_continues(self, diar, stub_translator, folder, monkeypatch):
        def broken(self):
            raise pipeline.speakers_mod.SpeakerError("Không tải được model")

        monkeypatch.setattr(FakeDiarizer, "load", broken)
        events = []
        summary = pipeline.run(translating_settings(folder), events.append)
        assert len(summary.done) == 2
        assert any(e.level == "warn" and "Không tải được model" in e.message for e in events)
        assert not (folder / "phim1.speakers.json").exists()

    def test_cpu_device_is_mentioned(self, diar, stub_translator, folder, monkeypatch):
        monkeypatch.setattr(FakeDiarizer, "load",
                            lambda self: setattr(self, "device", "cpu") or setattr(self, "loaded", True))
        events = []
        pipeline.run(translating_settings(folder), events.append)
        assert any("pyannote (cpu)" in e.message and "chậm hơn" in e.message for e in events)

    def test_whisper_wav_is_used_and_removed(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        wavs = FakeDiarizer.instances[0].detected
        assert len(wavs) == 2 and all(w.suffix == ".wav" for w in wavs)
        assert not any(w.exists() for w in wavs)

    def test_ocr_mode_extracts_audio_for_speakers(self, diar, stub_translator, folder, monkeypatch):
        FakeReader.made = []
        monkeypatch.setattr(pipeline.ocr_mod, "available", lambda: True)
        monkeypatch.setattr(pipeline.ocr_mod, "SubtitleReader", FakeReader)
        extracted = []

        def extract(video, wav):
            extracted.append(video.name)
            wav.write_bytes(b"RIFF")
            return wav

        monkeypatch.setattr(pipeline.audio_mod, "extract_audio", extract)
        summary = pipeline.run(translating_settings(folder, subtitle_source="ocr"))
        assert len(summary.done) == 2
        assert extracted == ["phim1.mp4", "phim2.mp4"]
        assert len(FakeDiarizer.instances[0].detected) == 2
        assert not any(w.exists() for w in FakeDiarizer.instances[0].detected)
        assert (folder / "phim2.speakers.json").exists()

    def test_resume_from_stt_detects_when_file_missing(self, diar, stub_translator, folder):
        (folder / "phim1.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                          encoding="utf-8-sig")
        summary = pipeline.run(translating_settings(folder))
        assert len(summary.done) == 2
        assert len(FakeDiarizer.instances[0].detected) == 2
        data = json.loads((folder / "phim1.speakers.json").read_text(encoding="utf-8"))
        assert len(data["cues"]) == 1
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_resume_from_stt_keeps_existing_file(self, diar, stub_translator, folder):
        from videoocr import speakers
        from videoocr.subtitle import Cue
        (folder / "phim1.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                          encoding="utf-8-sig")
        smap = speakers.SpeakerMap({"N1": speakers.Speaker("male", 100, 1.0)}, ["N1"])
        speakers.save_file(folder / "phim1.speakers.json", smap, [Cue(1, 2, "你好")])
        pipeline.run(translating_settings(folder))
        assert len(FakeDiarizer.instances[0].detected) == 1   # chỉ phim2
        assert stub_translator["instance"].speakers_seen[0].speakers["N1"].gender == "male"

    def test_diarizer_unloaded_with_whisper(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder, ai_after_all=True))
        assert stub_translator["instance"].diarizer_loaded == [False, False]
        assert FakeDiarizer.instances[0].loaded is False

    def test_diarizer_unloaded_at_end(self, diar, stub_translator, folder):
        pipeline.run(translating_settings(folder))
        assert FakeDiarizer.instances[0].loaded is False


class TestSpeakersTranslateExisting:
    def stt(self, folder, name="phim1"):
        target = folder / f"{name}.stt"
        target.write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n", encoding="utf-8-sig")
        return target

    def test_translate_existing_uses_saved_file(self, diar, stub_translator, folder):
        from videoocr import speakers
        from videoocr.subtitle import Cue
        self.stt(folder)
        smap = speakers.SpeakerMap({"N1": speakers.Speaker("male", 100, 1.0)}, ["N1"])
        speakers.save_file(folder / "phim1.speakers.json", smap, [Cue(1, 2, "你好")])
        summary = pipeline.translate_existing(translating_settings(folder))
        assert len(summary.done) == 1
        assert FakeDiarizer.instances == []
        assert stub_translator["instance"].speakers_seen[0].label_for(0) == "N1 (nam)"

    def test_translate_existing_detects_when_missing(self, diar, stub_translator, folder):
        self.stt(folder)
        self.stt(folder, "phim2")
        summary = pipeline.translate_existing(translating_settings(folder))
        assert len(summary.done) == 2
        assert len(FakeDiarizer.instances) == 1
        assert len(FakeDiarizer.instances[0].detected) == 2
        assert FakeDiarizer.instances[0].loaded is False
        assert (folder / "phim1.speakers.json").exists()
        assert stub_translator["instance"].speakers_seen[0].cues == ["N1"]

    def test_translate_existing_detection_off(self, diar, stub_translator, folder):
        self.stt(folder)
        pipeline.translate_existing(translating_settings(folder, speaker_detection=False))
        assert FakeDiarizer.instances == []
        assert stub_translator["instance"].speakers_seen == [None]

    def test_translate_existing_survives_extract_failure(self, diar, stub_translator, folder,
                                                         monkeypatch):
        def broken(video, wav):
            raise RuntimeError("ffmpeg không đọc được video")

        monkeypatch.setattr(pipeline.audio_mod, "extract_audio", broken)
        self.stt(folder)
        events = []
        summary = pipeline.translate_existing(translating_settings(folder), events.append)
        assert len(summary.done) == 1
        assert any(e.level == "warn" and "ffmpeg" in e.message for e in events)
        assert not (folder / "phim1.speakers.json").exists()
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")

    def test_translate_existing_settles_file(self, diar, stub_translator, folder):
        self.stt(folder)
        pipeline.translate_existing(translating_settings(folder, speaker_export=False))
        assert not (folder / "phim1.stt").exists()
        assert not (folder / "phim1.speakers.json").exists()
        assert stub_translator["instance"].speakers_seen[0] is not None

    def test_translate_existing_keeps_file_for_player(self, diar, stub_translator, folder):
        self.stt(folder)
        pipeline.translate_existing(translating_settings(folder))
        assert not (folder / "phim1.stt").exists()
        assert (folder / "phim1.speakers.json").exists()


class TestSpeakerReviewFixes:
    def test_cancel_after_whisper_keeps_the_stt(self, diar, stub_translator, folder, monkeypatch):
        cancel = threading.Event()
        original = FakeTranscriber.transcribe

        def transcribe(self, wav, **kwargs):
            result = original(self, wav, **kwargs)
            cancel.set()          # bấm Dừng lúc Whisper đang lấp khoảng lặng
            return result

        monkeypatch.setattr(FakeTranscriber, "transcribe", transcribe)
        summary = pipeline.run(translating_settings(folder), cancel=cancel)
        assert summary.cancelled
        assert (folder / "phim1.stt").exists()
        assert FakeDiarizer.instances[0].detected == []

    def test_detection_off_does_not_send_saved_labels(self, diar, stub_translator, folder):
        from videoocr import speakers
        from videoocr.subtitle import Cue
        (folder / "phim1.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                          encoding="utf-8-sig")
        smap = speakers.SpeakerMap({"N1": speakers.Speaker("male", 100, 1.0)}, ["N1"])
        speakers.save_file(folder / "phim1.speakers.json", smap, [Cue(1, 2, "你好")])
        pipeline.translate_existing(translating_settings(folder, speaker_detection=False))
        assert stub_translator["instance"].speakers_seen == [None]
        assert (folder / "phim1.speakers.json").exists()

    def test_resume_with_detection_off_does_not_send_saved_labels(self, diar, stub_translator,
                                                                  folder):
        from videoocr import speakers
        from videoocr.subtitle import Cue
        (folder / "phim1.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                          encoding="utf-8-sig")
        smap = speakers.SpeakerMap({"N1": speakers.Speaker("male", 100, 1.0)}, ["N1"])
        speakers.save_file(folder / "phim1.speakers.json", smap, [Cue(1, 2, "你好")])
        pipeline.run(translating_settings(folder, speaker_detection=False))
        assert stub_translator["instance"].speakers_seen[0] is None

    def test_locked_speaker_file_does_not_fail_video(self, diar, stub_translator, folder,
                                                     monkeypatch):
        import pathlib
        real_unlink = pathlib.Path.unlink

        def unlink(self, missing_ok=False):
            if self.name.endswith(".speakers.json"):
                raise PermissionError("đang bị khoá")
            return real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(pathlib.Path, "unlink", unlink)
        (folder / "phim1.speakers.json").write_text('{"version": 1}', encoding="utf-8")
        events = []
        summary = pipeline.run(translating_settings(folder, speaker_detection=False,
                                                    speaker_export=False), events.append)
        assert len(summary.done) == 2 and not summary.failed
        assert "VI:" in (folder / "phim1.srt").read_text(encoding="utf-8-sig")
        assert any(e.level == "warn" and "phim1.speakers.json" in e.message for e in events)
        done = [e for e in events if e.kind == "file_done"]
        assert all(e.translated == "done" for e in done)

    def test_locked_file_on_settle_keeps_translation_done(self, diar, stub_translator, folder,
                                                          monkeypatch):
        import pathlib
        real_unlink = pathlib.Path.unlink

        def unlink(self, missing_ok=False):
            if self.name.endswith(".speakers.json"):
                raise PermissionError("đang bị khoá")
            return real_unlink(self, missing_ok=missing_ok)

        monkeypatch.setattr(pathlib.Path, "unlink", unlink)
        events = []
        pipeline.run(translating_settings(folder, speaker_export=False), events.append)
        done = [e for e in events if e.kind == "file_done"]
        assert len(done) == 2 and all(e.translated == "done" for e in done)


class TestSpeakerMinorFixes:
    def test_translate_existing_unloads_diarizer_before_translating(self, diar, stub_translator,
                                                                     folder):
        for name in ("phim1", "phim2"):
            (folder / f"{name}.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                                encoding="utf-8-sig")
        pipeline.translate_existing(translating_settings(folder))
        assert len(FakeDiarizer.instances[0].detected) == 2
        assert stub_translator["instance"].diarizer_loaded == [False, False]
        assert all(s is not None for s in stub_translator["instance"].speakers_seen)

    def test_translate_existing_cancel_during_detection(self, diar, stub_translator, folder):
        for name in ("phim1", "phim2"):
            (folder / f"{name}.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                                encoding="utf-8-sig")
        cancel = threading.Event()

        def emit(event):
            if event.message.startswith("Người nói:"):
                cancel.set()

        summary = pipeline.translate_existing(translating_settings(folder), emit, cancel)
        assert summary.cancelled
        assert len(FakeDiarizer.instances[0].detected) == 1
        assert FakeDiarizer.instances[0].loaded is False

    def test_cancel_skips_resume_detection(self, diar, stub_translator, folder):
        (folder / "phim1.stt").write_text("1\n00:00:01,000 --> 00:00:02,000\n你好\n",
                                          encoding="utf-8-sig")
        cancel = threading.Event()

        def emit(event):
            if event.message.startswith("Dùng lại"):
                cancel.set()

        pipeline.run(translating_settings(folder), emit, cancel)
        assert FakeDiarizer.instances[0].detected == []

    def test_cancel_during_ocr_skips_detection_but_keeps_stt(self, diar, stub_translator, folder,
                                                             monkeypatch):
        cancel = threading.Event()
        FakeReader.made = []
        monkeypatch.setattr(pipeline.ocr_mod, "available", lambda: True)
        monkeypatch.setattr(pipeline.ocr_mod, "SubtitleReader", FakeReader)
        original = FakeReader.read

        def read(self, video, region, on_progress=None):
            cues = original(self, video, region, on_progress)
            cancel.set()
            return cues

        monkeypatch.setattr(FakeReader, "read", read)
        extracted = []
        monkeypatch.setattr(pipeline.audio_mod, "extract_audio",
                            lambda video, wav: extracted.append(video) or wav)
        pipeline.run(translating_settings(folder, subtitle_source="ocr"), cancel=cancel)
        assert extracted == []
        assert (folder / "phim1.stt").exists()

    def test_missing_library_warning_without_translation(self, diar, folder, monkeypatch):
        monkeypatch.setattr(pipeline.speakers_mod, "available", lambda: False)
        events = []
        pipeline.run(make_settings(folder), events.append)
        warns = [e.message for e in events if "setup_gpu.bat" in e.message]
        assert len(warns) == 1 and "dịch" not in warns[0].split(".")[0]

    def test_transcriber_unloaded_when_diarizer_setup_crashes(self, diar, stub_environment,
                                                              stub_translator, folder,
                                                              monkeypatch):
        def crash(*args, **kwargs):
            raise RuntimeError("hỏng bất ngờ")

        monkeypatch.setattr(pipeline, "_load_diarizer", crash)
        with pytest.raises(RuntimeError):
            pipeline.run(translating_settings(folder))
        assert stub_environment["instance"].loaded is False


class TestLanguageCheck:
    @pytest.fixture
    def heard(self, stub_environment, monkeypatch):
        state = {"result": ("en", 0.95), "calls": 0}

        def detect_language(self, wav):
            state["calls"] += 1
            return state["result"]

        monkeypatch.setattr(FakeTranscriber, "detect_language", detect_language, raising=False)
        return state

    def warnings(self, events):
        return [e.message for e in events if e.level == "warn" and "Ngôn ngữ nói" in e.message]

    def test_warns_when_video_sounds_like_another_language(self, heard, folder):
        events = []
        summary = pipeline.run(make_settings(folder, language="zh"), events.append)
        warns = self.warnings(events)
        assert len(summary.done) == 2 and len(warns) == 2
        assert "phim1.mp4" in warns[0] and "Tiếng Anh" in warns[0] and "Tiếng Trung" in warns[0]

    def test_no_warning_when_language_matches(self, heard, folder):
        heard["result"] = ("zh", 0.99)
        events = []
        pipeline.run(make_settings(folder, language="zh"), events.append)
        assert self.warnings(events) == []

    def test_no_warning_when_unsure(self, heard, folder):
        heard["result"] = ("en", 0.5)
        events = []
        pipeline.run(make_settings(folder, language="zh"), events.append)
        assert self.warnings(events) == []

    def test_cantonese_counts_as_chinese(self, heard, folder):
        heard["result"] = ("yue", 0.9)
        events = []
        pipeline.run(make_settings(folder, language="zh"), events.append)
        assert self.warnings(events) == []

    def test_auto_language_skips_the_check(self, heard, folder):
        pipeline.run(make_settings(folder, language=None))
        assert heard["calls"] == 0

    def test_detection_failure_is_silent(self, heard, folder):
        heard["result"] = None
        events = []
        summary = pipeline.run(make_settings(folder, language="zh"), events.append)
        assert len(summary.done) == 2 and self.warnings(events) == []
