"""Nhờ AI (Gemini hoặc LLM trên máy) biên tập bản chép lời thành văn bản đọc được, rồi tóm tắt ý chính.

Biên tập ở đây nghĩa hẹp: sửa chính tả, dấu câu, viết hoa, gộp câu thành đoạn.
Không thêm ý, không lược bớt, không viết lại theo giọng khác. Model ngôn ngữ
rất hay "làm đẹp" quá tay, nên lời nhắc thôi là chưa đủ - mỗi phần trả về đều
được **đo lại bằng máy** so với bản gốc (xem ``fidelity``). Phần nào thêm hoặc
bớt quá nhiều chữ thì bị gửi lại một lần với lời nhắc gắt hơn, vẫn hỏng thì
giữ nguyên bản gốc cho phần đó. Thà đọc hơi thô còn hơn đọc phải câu AI bịa.

Trang tóm tắt là phần duy nhất AI được tự viết, và được ghi rõ là như vậy ngay
trong tài liệu.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from .translator import GeminiClient, ResponseTruncated, TranslationError

Log = Callable[[str, str], None]

# Mỗi lần gửi khoảng chừng này ký tự. Video nói liên tục 6-7 phút được chừng
# 6000 ký tự, tức một lần gọi; video một tiếng khoảng chục lần.
CHUNK_CHARS = 6000
MIN_SPLIT_CHARS = 600

# Ngưỡng cho phép, tính trên số chữ sau khi bỏ dấu: sửa chính tả và bỏ từ đệm
# làm lệch vài phần trăm, còn tự thêm câu hay tóm lược thì lệch hàng chục phần
# trăm. Bỏ dấu trước khi so, để sửa dấu thanh như "nỗi" -> "nổi" không bị
# tính là thêm chữ.
MAX_ADDED = 0.15
MAX_DROPPED = 0.20
# Với đoạn rất ngắn, sửa ba bốn từ nghe nhầm đã vượt phần trăm trên. Cho dư
# chừng này chữ để đoạn ngắn không bị coi oan là AI bịa.
SLACK_WORDS = 4

# Một đoạn văn dài quá thì khó đọc. Bản gốc ghép tạm khi AI hỏng cũng theo nhịp này.
FALLBACK_PARAGRAPH_CHARS = 700

# Văn bản gửi đi để tóm tắt. Gemini đọc được dài hơn nhiều, nhưng một bài nói
# vài tiếng đồng hồ vẫn nằm gọn trong mức này.
SUMMARY_MAX_CHARS = 200_000

EDIT_PROMPT = """Bạn là biên tập viên tiếng Việt. Dưới đây là bản chép lời TỰ ĐỘNG từ \
một video, mỗi phần tử là một câu theo đúng thứ tự người nói. Máy nghe có thể sai chính \
tả, sai dấu thanh, nhầm từ đồng âm và thiếu dấu câu.

Việc cần làm:
- Sửa lỗi chính tả, dấu thanh, và từ bị nghe nhầm khi ngữ cảnh cho thấy rõ từ đúng.
- Thêm hoặc sửa dấu câu; viết hoa đầu câu và tên riêng.
- Gộp các câu liền ý thành đoạn văn, mỗi đoạn khoảng 2 đến 6 câu, sang đoạn mới khi \
chuyển ý.
- Được bỏ từ đệm vô nghĩa (à, ừm, ờ) và câu bị lặp lại do lỗi máy nghe.

Tuyệt đối không:
- Thêm ý, câu, ví dụ, lời dẫn, tiêu đề hay lời giải thích không có trong bản gốc.
- Tóm tắt, lược bỏ câu có nội dung, hay viết lại sang văn phong khác.
- Đổi cách xưng hô, đổi giọng điệu, làm nhẹ hay làm nặng ý của người nói.
Giữ nguyên lời người nói, kể cả khi bạn không đồng tình với nội dung.
{notes}{context}{retry}
Trả về JSON có trường "doan" là danh sách các đoạn văn theo đúng thứ tự.

Bản chép lời (JSON):
{payload}"""

NOTES_TEMPLATE = """
Ghi chú của người dùng (tên riêng, thuật ngữ, cách viết đúng):
{notes}
"""

CONTEXT_TEMPLATE = """
Đoạn NGAY TRƯỚC phần này, đã biên tập xong. Chỉ để nối mạch, KHÔNG đưa vào kết quả:
{previous}
"""

RETRY_TEMPLATE = """
LƯU Ý: lần trước bạn đã {problem}. Lần này chỉ sửa chính tả, dấu câu và chia đoạn, \
giữ đủ và đúng từng câu của bản gốc.
"""

EDIT_SCHEMA = {
    "type": "OBJECT",
    "properties": {"doan": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["doan"],
}

SUMMARY_PROMPT = """Đọc văn bản dưới đây (chép lời từ một video) và viết phần tóm tắt \
bằng tiếng Việt, CHỈ dựa vào nội dung có trong văn bản, không thêm hiểu biết bên ngoài, \
không nhận xét hay đánh giá.

Trả về JSON:
- "tieu_de": tiêu đề ngắn (tối đa 12 chữ) nói đúng chủ đề chính, không giật tít, \
không dấu ngoặc kép.
- "tong_quan": 2 đến 4 câu nói bài nói này về điều gì.
- "y_chinh": 3 đến 8 ý chính, mỗi ý là một câu trọn vẹn, theo thứ tự xuất hiện.
{notes}
Văn bản:
{text}"""

SUMMARY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "tieu_de": {"type": "STRING"},
        "tong_quan": {"type": "STRING"},
        "y_chinh": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["tieu_de", "tong_quan", "y_chinh"],
}

LAYOUT_PROMPT = """Bạn là biên tập viên dàn trang tạp chí. Dưới đây là một bài đã chia \
đoạn, mỗi đoạn có số thứ tự. KHÔNG sửa chữ nào trong bài. Hãy:

1. Chia bài thành các mục theo những chủ đề lớn, mỗi mục ít nhất {min_gap} đoạn, tối đa \
{max_sections} mục. Phần mở bài không cần tiêu đề, nên mục đầu tiên có tiêu đề bắt đầu từ \
đoạn số 1 trở đi. Với mỗi mục cho "tu_doan" (số đoạn mở đầu mục) và "tieu_de": tiêu đề \
ngắn tối đa 8 chữ, dùng chính từ ngữ có trong bài, nói đúng nội dung mục, không giật tít, \
không thêm ý mới, không dấu chấm cuối. Bài ngắn, ít chủ đề thì trả ít mục hoặc không mục nào.
2. "trich_dan": 1 đến 2 câu đắt giá nhất để in to làm câu trích nổi bật, CHÉP NGUYÊN VĂN \
từng chữ một câu có trong bài (dài 8 đến 35 chữ), không sửa, không ghép hai câu.
{notes}
Bài (JSON, "so" là số thứ tự đoạn):
{payload}"""

LAYOUT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "muc": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "tu_doan": {"type": "INTEGER"},
                    "tieu_de": {"type": "STRING"},
                },
                "required": ["tu_doan", "tieu_de"],
            },
        },
        "trich_dan": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["muc", "trich_dan"],
}

LAYOUT_MIN_PARAGRAPHS = 4      # ít hơn thì dàn trang chẳng có gì để làm
SECTION_MIN_GAP = 2            # mỗi mục ít nhất chừng này đoạn
SECTION_MAX = 6
HEADING_MAX_CHARS = 70
LAYOUT_MAX_CHARS = 60_000      # dài hơn thì chỉ gửi phần đầu mỗi đoạn
PREVIEW_CHARS = 220

QUOTE_MIN_CHARS = 30
QUOTE_MAX_CHARS = 240
QUOTE_LIMIT = 2
_QUOTE_MARKS = "\"'“”‘’«»"


@dataclass
class DocSummary:
    title: str
    overview: str
    points: list[str] = field(default_factory=list)


@dataclass
class DocLayout:
    """Dàn trang kiểu tạp chí do AI đề xuất, đã kiểm lại bằng máy."""
    headings: dict[int, str] = field(default_factory=dict)   # số đoạn -> tiêu đề mục
    quotes: list[str] = field(default_factory=list)          # nguyên văn trong bài


def clean_headings(sections, count: int) -> dict[int, str]:
    """Giữ những tiêu đề mục hợp lệ: đúng chỗ, không sát nhau, ngắn gọn."""
    picked: dict[int, str] = {}
    last = 0
    items = []
    for item in sections or []:
        try:
            items.append((int(item["tu_doan"]), str(item["tieu_de"])))
        except (KeyError, TypeError, ValueError):
            continue
    for start, title in sorted(items):
        title = " ".join(title.split()).strip(_QUOTE_MARKS + " .:")
        if not title or len(title) > HEADING_MAX_CHARS:
            continue
        if not 1 <= start <= count - SECTION_MIN_GAP or start - last < SECTION_MIN_GAP:
            continue
        picked[start] = title
        last = start
        if len(picked) == SECTION_MAX:
            break
    return picked


def verbatim_quotes(candidates, paragraphs: list[str]) -> list[str]:
    """Chỉ giữ câu trích có nguyên văn trong bài.

    Câu trích in to giữa trang, người đọc sẽ tin đó là lời người nói - nên AI
    chép sai một chữ cũng bỏ, không sửa hộ.
    """
    text = " ".join(" ".join(paragraphs).split())
    kept: list[str] = []
    for candidate in candidates or []:
        quote = " ".join(str(candidate).split()).strip(_QUOTE_MARKS + " ")
        if not QUOTE_MIN_CHARS <= len(quote) <= QUOTE_MAX_CHARS:
            continue
        if quote in text and quote not in kept:
            kept.append(quote)
        if len(kept) == QUOTE_LIMIT:
            break
    return kept


@dataclass
class EditReport:
    chunks: int = 0
    retried: int = 0
    kept_raw: int = 0       # số phần phải giữ nguyên bản gốc vì AI sửa quá tay


# ----- đo độ trung thành --------------------------------------------------

_WORD = re.compile(r"\w+", re.UNICODE)


def _plain(text: str) -> list[str]:
    """Danh sách chữ đã hạ thường và bỏ dấu, để so nội dung chứ không so chính tả."""
    text = text.lower().replace("đ", "d")
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _WORD.findall(text)


def fidelity(original: str, edited: str) -> tuple[float, float]:
    """(tỉ lệ chữ thêm mới, tỉ lệ chữ bị bỏ) của bản biên tập so với bản gốc."""
    source, result = _plain(original), _plain(edited)
    if not source:
        return (1.0 if result else 0.0), 0.0
    if not result:
        return 0.0, 1.0
    matcher = difflib.SequenceMatcher(None, source, result, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return (len(result) - matched) / len(result), (len(source) - matched) / len(source)


def _problem(added: float, dropped: float, words: int = 0) -> str | None:
    """Lời nhận xét nếu bản biên tập lệch quá ngưỡng, None nếu chấp nhận được.

    ``words`` là số chữ của bản gốc, dùng để nới ngưỡng cho đoạn ngắn.
    """
    slack = SLACK_WORDS / words if words else 0.0
    too_many = added > max(MAX_ADDED, slack)
    too_few = dropped > max(MAX_DROPPED, slack)
    if too_many and too_few:
        return f"viết lại quá nhiều ({added:.0%} chữ mới, bỏ {dropped:.0%} chữ gốc)"
    if too_many:
        return f"thêm {added:.0%} chữ không có trong bản gốc"
    if too_few:
        return f"bỏ mất {dropped:.0%} chữ của bản gốc"
    return None


# ----- chia phần ----------------------------------------------------------

def chunk_lines(lines: list[str], limit: int = CHUNK_CHARS) -> list[list[str]]:
    """Gom câu thành từng phần không quá ``limit`` ký tự, không cắt ngang câu."""
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) > limit:
            chunks.append(current)
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        chunks.append(current)
    return chunks


def plain_paragraphs(lines: list[str],
                     limit: int = FALLBACK_PARAGRAPH_CHARS) -> list[str]:
    """Ghép câu thành đoạn theo độ dài, không sửa chữ nào. Đường lùi khi AI hỏng."""
    paragraphs: list[str] = []
    current = ""
    for line in lines:
        current = f"{current} {line}".strip()
        if len(current) >= limit:
            paragraphs.append(current)
            current = ""
    if current:
        paragraphs.append(current)
    return paragraphs


# ----- biên tập -----------------------------------------------------------

class DocumentEditor:
    def __init__(self, client: GeminiClient, notes: str = "",
                 chunk_chars: int | None = None) -> None:
        # client: GeminiClient hoặc localllm.LocalClient - chỉ cần _call().
        self.client = client
        self.notes = (notes or "").strip()
        # None = đọc CHUNK_CHARS lúc chạy (để test vá được).
        self.chunk_chars = chunk_chars
        self.report = EditReport()

    def _notes_block(self) -> str:
        return NOTES_TEMPLATE.format(notes=self.notes) if self.notes else ""

    def _ask(self, lines: list[str], previous: str, problem: str | None,
             log: Log) -> list[str]:
        prompt = EDIT_PROMPT.format(
            notes=self._notes_block(),
            context=CONTEXT_TEMPLATE.format(previous=previous) if previous else "",
            retry=RETRY_TEMPLATE.format(problem=problem) if problem else "",
            payload=json.dumps(lines, ensure_ascii=False),
        )
        raw = self.client._call(prompt, log, schema=EDIT_SCHEMA, temperature=0.1)
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ResponseTruncated("AI trả về JSON hỏng.") from exc
        paragraphs = [" ".join(str(p).split()) for p in data.get("doan", [])]
        return [p for p in paragraphs if p]

    def _edit_chunk(self, lines: list[str], previous: str, log: Log,
                    label: str) -> list[str]:
        """Biên tập một phần, kiểm tra lại, gửi lại một lần nếu sửa quá tay."""
        original = " ".join(lines)
        words = len(_plain(original))
        problem: str | None = None
        for attempt in range(2):
            paragraphs = self._ask(lines, previous, problem, log)
            added, dropped = fidelity(original, " ".join(paragraphs))
            problem = _problem(added, dropped, words)
            if problem is None:
                return paragraphs
            if attempt == 0:
                self.report.retried += 1
                log(f"{label}: AI {problem}, gửi lại với yêu cầu chặt hơn.", "warn")

        self.report.kept_raw += 1
        log(f"{label}: AI vẫn {problem}. Giữ nguyên bản chép lời cho phần này.", "warn")
        return plain_paragraphs(lines)

    def _edit_adaptive(self, lines: list[str], previous: str, log: Log,
                       label: str) -> list[str]:
        """Phần nào bị cắt cụt vì quá dài thì chia đôi rồi làm từng nửa."""
        try:
            return self._edit_chunk(lines, previous, log, label)
        except ResponseTruncated:
            size = sum(len(line) for line in lines)
            if len(lines) < 2 or size <= MIN_SPLIT_CHARS:
                raise TranslationError("AI vẫn trả lời cụt dù phần gửi đã rất ngắn.")
        log(f"{label}: câu trả lời bị cắt cụt, chia đôi gửi lại.", "warn")
        middle = len(lines) // 2
        first = self._edit_adaptive(lines[:middle], previous, log, label)
        tail = first[-1] if first else previous
        return first + self._edit_adaptive(lines[middle:], tail, log, label)

    def edit(self, lines: list[str], log: Log | None = None,
             on_progress: Callable[[int, int], None] | None = None,
             should_cancel: Callable[[], bool] | None = None) -> list[str]:
        """Biên tập cả bản chép lời, trả về danh sách đoạn văn."""
        log = log or (lambda message, level: None)
        chunks = chunk_lines(lines, self.chunk_chars or CHUNK_CHARS)
        paragraphs: list[str] = []
        for number, chunk in enumerate(chunks, start=1):
            if should_cancel is not None and should_cancel():
                break
            label = f"Phần {number}/{len(chunks)}"
            previous = paragraphs[-1] if paragraphs else ""
            paragraphs.extend(self._edit_adaptive(chunk, previous, log, label))
            self.report.chunks += 1
            if on_progress is not None:
                on_progress(number, len(chunks))
        return paragraphs

    def summarize(self, paragraphs: list[str], log: Log | None = None) -> DocSummary:
        log = log or (lambda message, level: None)
        text = "\n\n".join(paragraphs)
        if len(text) > SUMMARY_MAX_CHARS:
            text = text[:SUMMARY_MAX_CHARS]
            log("Văn bản quá dài, chỉ gửi phần đầu để tóm tắt.", "warn")

        prompt = SUMMARY_PROMPT.format(notes=self._notes_block(), text=text)
        raw = self.client._call(prompt, log, schema=SUMMARY_SCHEMA, temperature=0.2)
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise TranslationError("AI trả về phần tóm tắt hỏng.") from exc

        title = " ".join(str(data.get("tieu_de", "")).split()).strip("\"'“”")
        points = [" ".join(str(p).split()) for p in data.get("y_chinh", [])]
        return DocSummary(
            title=title,
            overview=" ".join(str(data.get("tong_quan", "")).split()),
            points=[p for p in points if p],
        )

    def layout(self, paragraphs: list[str], log: Log | None = None) -> DocLayout:
        """Nhờ AI chia mục và chọn câu trích để dàn trang kiểu tạp chí.

        AI chỉ được đặt tiêu đề mục và chỉ ra câu trích; chữ trong bài không đổi.
        Câu trích sai một chữ so với bài là bỏ. Gửi cả bài mà vẫn quá dài với model
        (thường là model chạy trên máy) thì gửi lại phần đầu mỗi đoạn.
        """
        log = log or (lambda message, level: None)
        if len(paragraphs) < LAYOUT_MIN_PARAGRAPHS:
            return DocLayout()

        def ask(preview: bool) -> dict:
            items = [{"so": index, "doan": text[:PREVIEW_CHARS] if preview else text}
                     for index, text in enumerate(paragraphs)]
            prompt = LAYOUT_PROMPT.format(
                min_gap=SECTION_MIN_GAP, max_sections=SECTION_MAX,
                notes=self._notes_block(),
                payload=json.dumps(items, ensure_ascii=False))
            raw = self.client._call(prompt, log, schema=LAYOUT_SCHEMA, temperature=0.2)
            try:
                return json.loads(raw)
            except ValueError as exc:
                raise ResponseTruncated("AI trả về phần dàn trang hỏng.") from exc

        preview = sum(len(p) for p in paragraphs) > LAYOUT_MAX_CHARS
        try:
            data = ask(preview)
        except ResponseTruncated:
            if preview:
                raise TranslationError("Bài quá dài để AI dàn trang.")
            log("Bài dài quá với model, gửi lại phần đầu mỗi đoạn để dàn trang.", "warn")
            data = ask(True)

        return DocLayout(
            headings=clean_headings(data.get("muc"), len(paragraphs)),
            quotes=verbatim_quotes(data.get("trich_dan"), paragraphs),
        )
