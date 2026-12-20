"""Biên tập bằng Gemini giả: kiểm tra phần đo độ trung thành và đường lùi."""

import json

import pytest

from videoocr import editor
from videoocr.editor import (
    DocumentEditor,
    chunk_lines,
    fidelity,
    plain_paragraphs,
)
from videoocr.translator import GeminiClient, TranslationError


def respond(payload: dict) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(payload,
                                                                       ensure_ascii=False)}]}}]}


class FakeGemini:
    """Trả lời theo một hàm nhận (lời nhắc, schema) và ghi lại mọi lần gọi."""

    def __init__(self, answer):
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, url, api_key, body):
        prompt = body["contents"][0]["parts"][0]["text"]
        self.prompts.append(prompt)
        schema = body["generationConfig"]["responseSchema"]
        return respond(self.answer(prompt, schema))


@pytest.fixture
def gemini(monkeypatch):
    def install(answer):
        fake = FakeGemini(answer)
        monkeypatch.setattr("videoocr.translator._post", fake)
        monkeypatch.setattr("videoocr.translator.time.sleep", lambda s: None)
        return fake
    return install


def lines_in(prompt: str) -> list[str]:
    return json.loads(prompt.rsplit("Bản chép lời (JSON):\n", 1)[1])


def make_editor(notes: str = "") -> DocumentEditor:
    return DocumentEditor(GeminiClient(["k1"], "gemini-test"), notes=notes)


RAW = ["bố mẹ cả đời ăn rè để dụm", "xin lễ đưa 100 triệu", "trả chất mua nhà một tỷ"]


class TestFidelity:
    def test_identical_text(self):
        assert fidelity("một hai ba", "một hai ba") == (0.0, 0.0)

    def test_punctuation_and_case_do_not_count(self):
        assert fidelity("xin chào các bạn", "Xin chào, các bạn!") == (0.0, 0.0)

    def test_tone_mark_fixes_do_not_count(self):
        added, dropped = fidelity("không nuôi nỗi", "không nuôi nổi")
        assert added == 0.0 and dropped == 0.0

    def test_invented_sentence_is_measured(self):
        added, _ = fidelity("trời mưa", "trời mưa, và đây là một câu hoàn toàn mới do AI tự viết")
        assert added > 0.5

    def test_summarising_is_measured(self):
        _, dropped = fidelity(" ".join(RAW), "bố mẹ tốn tiền")
        assert dropped > 0.5


class TestChunks:
    def test_never_splits_a_sentence(self):
        chunks = chunk_lines(["a" * 40, "b" * 40, "c" * 40], limit=90)
        assert chunks == [["a" * 40, "b" * 40], ["c" * 40]]

    def test_plain_paragraphs_keep_every_word(self):
        paragraphs = plain_paragraphs(RAW, limit=30)
        assert " ".join(paragraphs).split() == " ".join(RAW).split()


class TestEdit:
    def test_accepts_faithful_edit(self, gemini):
        fixed = ["Bố mẹ cả đời ăn dè để dụm, sính lễ đưa 100 triệu, trả góp mua nhà một tỷ."]
        gemini(lambda prompt, schema: {"doan": fixed})
        ed = make_editor()
        assert ed.edit(RAW) == fixed
        assert ed.report.kept_raw == 0

    def test_retries_then_keeps_raw_when_ai_invents(self, gemini):
        fake = gemini(lambda prompt, schema: {"doan": [
            "Đây là một đoạn văn hoàn toàn khác, AI tự nghĩ ra để kể chuyện cho hay hơn."]})
        logs = []
        ed = make_editor()
        result = ed.edit(RAW, log=lambda m, l: logs.append((l, m)))

        assert len(fake.prompts) == 2              # một lần đầu, một lần gửi lại
        assert "LƯU Ý" in fake.prompts[1]
        assert " ".join(result).split() == " ".join(RAW).split()
        assert ed.report.retried == 1 and ed.report.kept_raw == 1
        assert any(level == "warn" for level, _ in logs)

    def test_second_attempt_can_succeed(self, gemini):
        answers = iter([
            {"doan": ["Tóm lại là tốn tiền."]},
            {"doan": [" ".join(RAW)]},
        ])
        gemini(lambda prompt, schema: next(answers))
        ed = make_editor()
        assert ed.edit(RAW) == [" ".join(RAW)]
        assert ed.report.kept_raw == 0

    def test_each_chunk_gets_previous_paragraph_as_context(self, gemini, monkeypatch):
        monkeypatch.setattr(editor, "CHUNK_CHARS", 30)
        fake = gemini(lambda prompt, schema: {"doan": [" ".join(lines_in(prompt))]})
        make_editor().edit(RAW)
        assert len(fake.prompts) == 3
        assert "NGAY TRƯỚC" not in fake.prompts[0]
        assert RAW[0] in fake.prompts[1].split("KHÔNG đưa vào kết quả:")[1]

    def test_user_notes_reach_the_prompt(self, gemini):
        fake = gemini(lambda prompt, schema: {"doan": [" ".join(lines_in(prompt))]})
        make_editor(notes="Pop Mart viết hoa").edit(RAW)
        assert "Pop Mart viết hoa" in fake.prompts[0]

    def test_truncated_answer_is_split_in_half(self, gemini, monkeypatch):
        monkeypatch.setattr(editor, "MIN_SPLIT_CHARS", 1)

        def answer(prompt, schema):
            lines = lines_in(prompt)
            if len(lines) > 1:
                return None   # đánh dấu để trả lời cụt
            return {"doan": lines}

        def post(url, api_key, body):
            prompt = body["contents"][0]["parts"][0]["text"]
            result = answer(prompt, None)
            if result is None:
                return {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
            return respond(result)

        monkeypatch.setattr("videoocr.translator._post", post)
        assert make_editor().edit(RAW) == RAW


class TestSummary:
    def test_reads_title_overview_and_points(self, gemini):
        gemini(lambda prompt, schema: {
            "tieu_de": "  “Vòng luẩn quẩn của đồng tiền”  ",
            "tong_quan": "Bài nói về tiền.",
            "y_chinh": ["Ý một.", "", "Ý hai."],
        })
        summary = make_editor().summarize(["Đoạn một.", "Đoạn hai."])
        assert summary.title == "Vòng luẩn quẩn của đồng tiền"
        assert summary.overview == "Bài nói về tiền."
        assert summary.points == ["Ý một.", "Ý hai."]

    def test_broken_json_raises(self, monkeypatch):
        monkeypatch.setattr("videoocr.translator._post", lambda url, key, body: {
            "candidates": [{"content": {"parts": [{"text": "{không phải json"}]}}]})
        with pytest.raises(TranslationError):
            make_editor().summarize(["x"])


BODY = [
    "Tiền không mua được thời gian. Nhưng thời gian thì có thể đổi ra tiền nếu ta biết cách.",
    "Đoạn hai.", "Đoạn ba.", "Đoạn bốn.", "Đoạn năm.", "Đoạn sáu.",
]


class TestLayout:
    def test_reads_sections_and_verbatim_quotes(self, gemini):
        gemini(lambda prompt, schema: {
            "muc": [{"tu_doan": 4, "tieu_de": "Mục sau."},
                    {"tu_doan": 2, "tieu_de": "“Mục giữa”"},
                    {"tu_doan": 3, "tieu_de": "Sát mục trước quá"},
                    {"tu_doan": 0, "tieu_de": "Mở bài không cần tiêu đề"}],
            "trich_dan": [
                "“Nhưng thời gian thì có thể đổi ra tiền nếu ta biết cách.”",
                "Nhưng thời gian luôn có thể đổi ra tiền nếu ta biết cách.",   # sai một chữ
            ],
        })
        layout = make_editor().layout(BODY)
        assert layout.headings == {2: "Mục giữa", 4: "Mục sau"}
        assert layout.quotes == ["Nhưng thời gian thì có thể đổi ra tiền nếu ta biết cách."]

    def test_short_text_needs_no_layout(self, gemini):
        calls = []
        gemini(lambda prompt, schema: calls.append(1) or {"muc": [], "trich_dan": []})
        layout = make_editor().layout(["Một.", "Hai."])
        assert layout.headings == {} and layout.quotes == [] and not calls

    def test_too_long_for_model_retries_with_previews(self, monkeypatch):
        from videoocr.translator import ResponseTruncated
        prompts = []

        class Client:
            def _call(self, prompt, log, schema=None, temperature=0.2):
                prompts.append(prompt)
                if len(prompts) == 1:
                    raise ResponseTruncated("ngữ cảnh")
                return '{"muc": [{"tu_doan": 3, "tieu_de": "Phần sau"}], "trich_dan": []}'

        body = [("Đoạn dài " * 60).strip() for _ in range(6)]
        from videoocr.editor import DocumentEditor, PREVIEW_CHARS
        layout = DocumentEditor(Client()).layout(body)
        assert layout.headings == {3: "Phần sau"}
        assert len(prompts[1]) < len(prompts[0])
