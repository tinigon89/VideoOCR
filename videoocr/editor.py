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
Trả về JSON có trường "doan" là danh sách các đoạn văn theo đúng thứ tự.{extra}

Bản chép lời (JSON):
{payload}"""

# Bài ngắn: cùng lượt biên tập, nhờ AI tóm tắt và dàn trang luôn - một lần gọi thay
# vì ba. Các trường thêm nằm riêng, không đụng vào "doan".
EDIT_EXTRA_TEMPLATE = """

Biên tập xong, đọc lại CHÍNH các đoạn trong "doan" và thêm vào JSON (các trường này \
nằm riêng, không chèn gì vào "doan"):
{tasks}"""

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

SUMMARY_TASK = """- "tieu_de": tiêu đề ngắn (tối đa 12 chữ) nói đúng chủ đề chính, không \
giật tít, không dấu ngoặc kép.
- "tong_quan": 2 đến 4 câu nói bài nói này về điều gì.
- "y_chinh": 3 đến 8 ý chính, mỗi ý là một câu trọn vẹn, theo thứ tự xuất hiện.
Tóm tắt CHỈ dựa vào nội dung có trong bài, không thêm hiểu biết bên ngoài, không nhận \
xét hay đánh giá."""

SUMMARY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "tieu_de": {"type": "STRING"},
        "tong_quan": {"type": "STRING"},
        "y_chinh": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["tieu_de", "tong_quan", "y_chinh"],
}

LAYOUT_TASK = """- "muc": chia bài thành các mục theo những chủ đề lớn, mỗi mục ít nhất \
{min_gap} đoạn, tối đa {max_sections} mục. Phần mở bài không cần tiêu đề, nên mục đầu tiên \
bắt đầu từ đoạn số 1 trở đi. Mỗi mục có "tu_doan" (số thứ tự đoạn mở đầu mục, {numbering}) \
và "tieu_de": tiêu đề ngắn tối đa 8 chữ, dùng chính từ ngữ có trong bài, nói đúng nội dung \
mục, không giật tít, không thêm ý mới, không dấu chấm cuối. Bài ngắn, ít chủ đề thì trả ít \
mục hoặc không mục nào.
- "trich_dan": 1 đến 2 câu đắt giá nhất để in to làm câu trích nổi bật, CHÉP NGUYÊN VĂN \
từng chữ một câu có trong bài (dài 8 đến 35 chữ), không sửa, không ghép hai câu."""

NUMBER_IN_EDIT = 'đếm từ 0 theo danh sách "doan" bạn trả về'
NUMBER_IN_PAYLOAD = 'chính là trường "so" của đoạn đó'

# Bài dài đã biên tập từng phần: một lượt chung cho tóm tắt và dàn trang.
EXTRAS_PROMPT = """Bạn là biên tập viên tạp chí. Dưới đây là một bài chép lời từ video, \
đã biên tập và chia đoạn, mỗi đoạn có số thứ tự "so". KHÔNG sửa chữ nào trong bài.

Trả về JSON:
{tasks}
{notes}
Bài (JSON):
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


def _schema(edit: bool, summary: bool, layout: bool) -> dict:
    """Ghép schema JSON cho đúng những phần cần hỏi trong một lượt."""
    properties: dict = {}
    required: list[str] = []
    for wanted, part in ((edit, EDIT_SCHEMA), (summary, SUMMARY_SCHEMA),
                         (layout, LAYOUT_SCHEMA)):
        if wanted:
            properties.update(part["properties"])
            required += part["required"]
    return {"type": "OBJECT", "properties": properties, "required": required}


def _tasks(summary: bool, layout: bool, numbering: str) -> str:
    parts = []
    if summary:
        parts.append(SUMMARY_TASK)
    if layout:
        parts.append(LAYOUT_TASK.format(min_gap=SECTION_MIN_GAP, max_sections=SECTION_MAX,
                                        numbering=numbering))
    return "\n".join(parts)


def _read_paragraphs(data: dict) -> list[str]:
    paragraphs = [" ".join(str(p).split()) for p in data.get("doan", [])]
    return [p for p in paragraphs if p]


def _read_summary(data: dict) -> DocSummary:
    title = " ".join(str(data.get("tieu_de", "")).split()).strip("\"'“”")
    points = [" ".join(str(p).split()) for p in data.get("y_chinh", [])]
    return DocSummary(
        title=title,
        overview=" ".join(str(data.get("tong_quan", "")).split()),
        points=[p for p in points if p],
    )


def _read_layout(data: dict, paragraphs: list[str]) -> DocLayout:
    if len(paragraphs) < LAYOUT_MIN_PARAGRAPHS:
        return DocLayout()
    return DocLayout(
        headings=clean_headings(data.get("muc"), len(paragraphs)),
        quotes=verbatim_quotes(data.get("trich_dan"), paragraphs),
    )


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


_PUNCTUATION = _QUOTE_MARKS + ".,;:!?…()[]-–—"


def _word(token: str) -> str:
    return token.strip(_PUNCTUATION).lower()


def _find_span(quote: str, text: str) -> str | None:
    """Đoạn chữ trong bài trùng từng chữ với câu trích, bỏ qua dấu câu và hoa thường.

    Trả về chính đoạn chữ lấy từ bài - dấu câu, chữ hoa đúng như trong bài.
    """
    wanted = [w for w in (_word(t) for t in quote.split()) if w]
    if not wanted:
        return None
    tokens = [m for m in re.finditer(r"\S+", text) if _word(m.group())]
    words = [_word(m.group()) for m in tokens]
    for start in range(len(words) - len(wanted) + 1):
        if words[start:start + len(wanted)] == wanted:
            span = text[tokens[start].start():tokens[start + len(wanted) - 1].end()]
            span = span.strip(_QUOTE_MARKS + " ").rstrip(",;:–—- ")
            return span[:1].upper() + span[1:]
    return None


def verbatim_quotes(candidates, paragraphs: list[str]) -> list[str]:
    """Chỉ giữ câu trích có nguyên văn trong bài.

    Câu trích in to giữa trang, người đọc sẽ tin đó là lời người nói - nên AI
    chép sai một chữ cũng bỏ, không sửa hộ. Chỉ bỏ qua dấu câu và hoa thường
    (AI hay chép "," thành ";"), rồi in đúng đoạn chữ lấy từ bài.
    """
    text = " ".join(" ".join(paragraphs).split())
    kept: list[str] = []
    for candidate in candidates or []:
        quote = _find_span(" ".join(str(candidate).split()), text)
        if quote is None or not QUOTE_MIN_CHARS <= len(quote) <= QUOTE_MAX_CHARS:
            continue
        if quote not in kept:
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

    def _ask_data(self, lines: list[str], previous: str, problem: str | None, log: Log,
                  summary: bool = False, layout: bool = False) -> dict:
        extra = ""
        if summary or layout:
            extra = EDIT_EXTRA_TEMPLATE.format(tasks=_tasks(summary, layout, NUMBER_IN_EDIT))
        prompt = EDIT_PROMPT.format(
            notes=self._notes_block(),
            context=CONTEXT_TEMPLATE.format(previous=previous) if previous else "",
            retry=RETRY_TEMPLATE.format(problem=problem) if problem else "",
            extra=extra,
            payload=json.dumps(lines, ensure_ascii=False),
        )
        raw = self.client._call(prompt, log, schema=_schema(True, summary, layout),
                                temperature=0.1)
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ResponseTruncated("AI trả về JSON hỏng.") from exc
        return data if isinstance(data, dict) else {}

    def _ask(self, lines: list[str], previous: str, problem: str | None,
             log: Log) -> list[str]:
        return _read_paragraphs(self._ask_data(lines, previous, problem, log))

    def _edit_chunk(self, lines: list[str], previous: str, log: Log,
                    label: str) -> list[str]:
        """Biên tập một phần, kiểm tra lại, gửi lại một lần nếu sửa quá tay."""
        return self._checked(lines, previous, log, label)[0]

    def _checked(self, lines: list[str], previous: str, log: Log, label: str,
                 summary: bool = False, layout: bool = False) -> tuple[list[str], dict | None]:
        """Gửi đi rồi so với bản gốc; trả về các đoạn và nguyên JSON AI trả về.

        AI sửa quá tay hai lần thì giữ bản chép lời, và JSON là None - phần tóm
        tắt, dàn trang đi kèm (nếu có hỏi) không còn khớp với các đoạn nữa.
        """
        original = " ".join(lines)
        words = len(_plain(original))
        problem: str | None = None
        for attempt in range(2):
            data = self._ask_data(lines, previous, problem, log, summary, layout)
            paragraphs = _read_paragraphs(data)
            added, dropped = fidelity(original, " ".join(paragraphs))
            problem = _problem(added, dropped, words)
            if problem is None:
                return paragraphs, data
            if attempt == 0:
                self.report.retried += 1
                log(f"{label}: AI {problem}, gửi lại với yêu cầu chặt hơn.", "warn")

        self.report.kept_raw += 1
        log(f"{label}: AI vẫn {problem}. Giữ nguyên bản chép lời cho phần này.", "warn")
        return plain_paragraphs(lines), None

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

    def edit_full(self, lines: list[str], summary: bool, layout: bool,
                  log: Log | None = None,
                  on_progress: Callable[[int, int], None] | None = None,
                  should_cancel: Callable[[], bool] | None = None,
                  on_extras: Callable[[], None] | None = None,
                  ) -> tuple[list[str], DocSummary | None, DocLayout | None]:
        """Biên tập, tóm tắt, dàn trang với ít lượt gọi AI nhất.

        Bài gọn trong một phần: một lượt làm cả ba. Bài dài: biên tập từng phần,
        rồi một lượt chung cho tóm tắt và dàn trang. Lượt gộp bị cụt hay sửa quá
        tay thì quay về gửi riêng. ``on_extras`` được gọi ngay trước lượt riêng
        cho tóm tắt, dàn trang (nếu cần tới lượt đó).

        Phần tóm tắt, dàn trang: xem ``complete``.
        """
        log = log or (lambda message, level: None)
        paragraphs: list[str] | None = None
        data: dict | None = None
        chunks = chunk_lines(lines, self.chunk_chars or CHUNK_CHARS)
        if (summary or layout) and len(chunks) == 1:
            try:
                paragraphs, data = self._checked(lines, "", log, "Biên tập", summary, layout)
            except ResponseTruncated:
                log("Một lượt không đủ chỗ cho cả biên tập lẫn tóm tắt, gửi riêng từng việc.",
                    "warn")
            else:
                self.report.chunks += 1
                if on_progress is not None:
                    on_progress(1, 1)
        if paragraphs is None:
            paragraphs = self.edit(lines, log, on_progress, should_cancel)
        if not paragraphs or not (summary or layout) or (should_cancel and should_cancel()):
            return paragraphs, None, None

        return (paragraphs,) + self.complete(paragraphs, summary, layout, log,
                                             on_extras=on_extras, data=data)

    def complete(self, paragraphs: list[str], summary: bool, layout: bool,
                 log: Log | None = None, on_extras: Callable[[], None] | None = None,
                 data: dict | None = None) -> tuple[DocSummary | None, DocLayout | None]:
        """Tóm tắt và dàn trang cho bài đã có đoạn văn (biên tập xong, hoặc lấy từ .docx).

        ``data``: JSON của lượt gộp, nếu đã có - phần nào trong đó dùng được thì
        khỏi hỏi lại. Tóm tắt hỏng thì báo lỗi; dàn trang hỏng thì chỉ cảnh báo.
        Lượt chung cho cả hai mà hỏng thì hỏi lại riêng phần tóm tắt.
        """
        log = log or (lambda message, level: None)
        got_summary = _read_summary(data) if data is not None and summary else None
        got_layout = _read_layout(data, paragraphs) if data is not None and layout else None
        need_summary = summary and (got_summary is None
                                    or not (got_summary.overview or got_summary.points))
        need_layout = layout and got_layout is None
        if need_summary or need_layout:
            if on_extras is not None:
                on_extras()
            try:
                extra_summary, extra_layout = self.extras(paragraphs, need_summary,
                                                          need_layout, log)
            except TranslationError as exc:
                if need_summary and not need_layout:
                    raise
                log(f"Không dàn trang được ({exc}), vẫn xuất file nhưng không chia mục.",
                    "warn")
                extra_summary, extra_layout = None, None
                if need_summary:
                    # Hỏng khi hỏi gộp: hỏi riêng phần tóm tắt, bỏ dàn trang.
                    extra_summary = self.extras(paragraphs, True, False, log)[0]
            if need_summary:
                got_summary = extra_summary
            if need_layout:
                got_layout = extra_layout
        return got_summary, got_layout

    def extras(self, paragraphs: list[str], summary: bool = True, layout: bool = True,
               log: Log | None = None) -> tuple[DocSummary | None, DocLayout | None]:
        """Một lượt cho tóm tắt và dàn trang trên bài đã biên tập.

        AI chỉ được đặt tiêu đề mục và chỉ ra câu trích; chữ trong bài không đổi.
        Câu trích sai một chữ so với bài là bỏ. Gửi cả bài mà vẫn quá dài với model
        (thường là model chạy trên máy) thì gửi lại phần đầu mỗi đoạn.
        """
        log = log or (lambda message, level: None)
        layout = layout and len(paragraphs) >= LAYOUT_MIN_PARAGRAPHS
        if not (summary or layout):
            return None, None

        def ask(preview: bool) -> dict:
            items, total = [], 0
            for index, text in enumerate(paragraphs):
                text = text[:PREVIEW_CHARS] if preview else text
                total += len(text)
                if total > SUMMARY_MAX_CHARS and items:
                    log("Văn bản quá dài, chỉ gửi phần đầu để tóm tắt.", "warn")
                    break
                items.append({"so": index, "doan": text})
            prompt = EXTRAS_PROMPT.format(
                tasks=_tasks(summary, layout, NUMBER_IN_PAYLOAD),
                notes=self._notes_block(),
                payload=json.dumps(items, ensure_ascii=False))
            raw = self.client._call(prompt, log, schema=_schema(False, summary, layout),
                                    temperature=0.2)
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise ResponseTruncated("AI trả về JSON hỏng.") from exc
            return data if isinstance(data, dict) else {}

        # Chỉ dàn trang mà bài quá dài: gửi phần đầu mỗi đoạn là đủ để chia mục.
        preview = not summary and sum(len(p) for p in paragraphs) > LAYOUT_MAX_CHARS
        try:
            data = ask(preview)
        except ResponseTruncated:
            if preview:
                raise TranslationError("Bài quá dài để AI tóm tắt, dàn trang.")
            log("Bài dài quá với model, gửi lại phần đầu mỗi đoạn.", "warn")
            try:
                data = ask(True)
            except ResponseTruncated as exc:
                raise TranslationError("Bài quá dài để AI tóm tắt, dàn trang.") from exc

        return (_read_summary(data) if summary else None,
                _read_layout(data, paragraphs) if layout else None)

    def summarize(self, paragraphs: list[str], log: Log | None = None) -> DocSummary:
        return self.extras(paragraphs, summary=True, layout=False, log=log)[0]

    def layout(self, paragraphs: list[str], log: Log | None = None) -> DocLayout:
        """Chỉ chia mục và chọn câu trích."""
        if len(paragraphs) < LAYOUT_MIN_PARAGRAPHS:
            return DocLayout()
        return self.extras(paragraphs, summary=False, layout=True, log=log)[1]
