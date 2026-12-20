"""Dùng LLM chạy ngay trên máy (LM Studio, Ollama...) thay cho Gemini.

Nói chuyện qua API kiểu OpenAI (``/v1/chat/completions``) mà LM Studio,
Ollama, llama.cpp server, vLLM... đều có. Không cần API key, không gửi chữ nào
ra ngoài, không tốn hạn mức - đổi lại chậm hơn và model nhỏ biên tập kém hơn.

Model chạy trên máy thường để ngữ cảnh ngắn (LM Studio mặc định 4096 token),
nên mỗi lần gửi ít chữ hơn Gemini. Gửi quá dài thì máy chủ báo lỗi "context
length": lỗi đó được coi như câu trả lời bị cắt cụt, để phần dịch và biên tập
tự chia đôi rồi gửi lại - cùng cơ chế đã dùng cho Gemini.

Model "biết suy nghĩ" (Gemma 4, Qwen 3...) mặc định nghĩ một hồi dài trước khi
trả lời - với đoạn văn vài nghìn chữ, phần nghĩ ngốn hết ngữ cảnh và câu trả lời
bị cắt cụt mãi. Biên tập chính tả không cần nghĩ, nên mỗi yêu cầu gửi kèm
``reasoning_effort: "none"`` (LM Studio hiểu); máy chủ nào không nhận thì bỏ đi.

JSON được ép theo schema bằng ``response_format: json_schema`` (LM Studio và
Ollama mới đều hỗ trợ). Máy chủ nào không hiểu thì gửi lại không có schema,
kèm lời dặn chỉ trả JSON, rồi tự gỡ JSON ra khỏi câu trả lời.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from .translator import (DEFAULT_BATCH, ResponseTruncated, SubtitleTranslation,
                         TranslationError, TranslationStats)

DEFAULT_URL = "http://localhost:1234/v1"       # LM Studio
OLLAMA_URL = "http://localhost:11434/v1"
REQUEST_TIMEOUT = 900       # giây; lần đầu còn phải nạp model vào card đồ hoạ
LIST_TIMEOUT = 10
MAX_ATTEMPTS = 3
RETRY_PAUSE = 3.0

# Bằng Gemini: bài video ngắn gửi một lượt là xong cả biên tập, tóm tắt, dàn
# trang. Model để ngữ cảnh ngắn quá thì máy chủ báo tràn, app tự chia đôi gửi lại.
EDIT_CHUNK_CHARS = 6000
TRANSLATE_BATCH = 50

_NOT_CHAT = ("embed", "rerank", "whisper", "tts")
_CONTEXT_HINTS = ("context", "n_ctx", "too many tokens", "token limit", "maximum tokens",
                  "exceeds", "too long")
_JSON_ONLY = ("\n\nChỉ trả về đúng một đối tượng JSON theo mô tả ở trên, không giải thích, "
              "không bọc trong ```.")

Log = Callable[[str, str], None]


def normalize_url(url: str) -> str:
    """'localhost:1234' -> 'http://localhost:1234/v1'. Giữ nguyên đường dẫn có sẵn."""
    url = (url or "").strip() or DEFAULT_URL
    if "://" not in url:
        url = "http://" + url
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/")
    if not path:
        path = "/v1"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _root(base_url: str) -> str:
    parts = urllib.parse.urlsplit(base_url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def _request(url: str, body: dict | None, api_key: str, timeout: float) -> dict:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if body is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _post(url: str, body: dict, api_key: str = "", timeout: float = REQUEST_TIMEOUT) -> dict:
    return _request(url, body, api_key, timeout)


def _get(url: str, api_key: str = "", timeout: float = LIST_TIMEOUT) -> dict:
    return _request(url, None, api_key, timeout)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:
        return str(exc)
    error = payload.get("error", payload)
    if isinstance(error, dict):
        return str(error.get("message") or error) or str(exc)
    return str(error) or str(exc)


def _unreachable(base_url: str, reason) -> TranslationError:
    return TranslationError(
        f"Không kết nối được máy chủ AI tại {base_url} ({reason}). Mở LM Studio, vào "
        f"Developer và bật Start Server (hoặc chạy Ollama), rồi thử lại.")


def list_local_models(base_url: str, api_key: str = "") -> list[str]:
    """Model chat có trên máy chủ, model đang nạp sẵn đứng đầu.

    LM Studio có API riêng ``/api/v0/models`` cho biết loại model và model nào
    đang nạp; máy chủ khác thì dùng ``/v1/models`` rồi lọc bỏ model nhúng.
    """
    base_url = normalize_url(base_url)
    try:
        data = _get(f"{_root(base_url)}/api/v0/models", api_key)
        items = data.get("data") or []
        if items and "type" in items[0]:
            chat = [m for m in items if m.get("type") in ("llm", "vlm")]
            chat.sort(key=lambda m: m.get("state") != "loaded")
            return [str(m["id"]) for m in chat if m.get("id")]
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        pass

    try:
        data = _get(f"{base_url}/models", api_key)
    except urllib.error.HTTPError as exc:
        raise TranslationError(f"Máy chủ AI lỗi {exc.code}: {_error_detail(exc)}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _unreachable(base_url, getattr(exc, "reason", exc)) from exc
    names = [str(m.get("id", "")) for m in data.get("data") or []]
    return [n for n in names if n and not any(hint in n.lower() for hint in _NOT_CHAT)]


def check_server(base_url: str, api_key: str = "") -> tuple[bool, str]:
    try:
        models = list_local_models(base_url, api_key)
    except TranslationError as exc:
        return False, str(exc)
    if not models:
        return False, "Kết nối được nhưng máy chủ chưa có model chat nào."
    return True, f"Kết nối được, có {len(models)} model. Đầu danh sách: {models[0]}."


def to_json_schema(schema: dict) -> dict:
    """Schema kiểu Gemini (type viết hoa) -> JSON Schema chuẩn cho OpenAI."""
    out: dict = {}
    for key, value in schema.items():
        if key == "type":
            out["type"] = str(value).lower()
        elif key == "properties":
            out["properties"] = {name: to_json_schema(sub) for name, sub in value.items()}
        elif key == "items":
            out["items"] = to_json_schema(value)
        else:
            out[key] = value
    if out.get("type") == "object":
        out.setdefault("required", list(out.get("properties", {})))
        out["additionalProperties"] = False
    return out


def extract_json(text: str) -> str:
    """Gỡ JSON ra khỏi câu trả lời: bỏ phần <think>, bỏ ```json, cắt từ { tới }."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return text[start:end + 1]
    return text


def _is_context_overflow(detail: str) -> bool:
    lowered = detail.lower()
    return any(hint in lowered for hint in _CONTEXT_HINTS)


class LocalClient:
    """Cùng giao diện với ``GeminiClient`` (``_call``, ``stats``, ``model``,
    ``describe``, ``key_report``) để phần dịch và biên tập dùng chung."""

    def __init__(self, base_url: str = DEFAULT_URL, model: str = "", api_key: str = "") -> None:
        self.base_url = normalize_url(base_url)
        self.model = (model or "").strip()
        self.api_key = (api_key or "").strip()
        self.stats = TranslationStats()
        self._structured = True
        self._no_think = True

    def describe(self) -> str:
        return f"{self.model or 'model đang nạp'} trên máy ({self.base_url})"

    def key_report(self) -> str:
        return f"{self.stats.requests} lượt gọi máy chủ {self.base_url}"

    def _ensure_model(self, log: Log) -> None:
        if self.model:
            return
        models = list_local_models(self.base_url, self.api_key)
        if not models:
            raise TranslationError("Máy chủ AI chưa có model chat nào. Tải và nạp một model "
                                   "trong LM Studio trước.")
        self.model = models[0]
        log(f"Chưa chọn model, dùng {self.model}.", "info")

    def _body(self, prompt: str, schema: dict | None, temperature: float) -> dict:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "stream": False,
        }
        if self._no_think:
            body["reasoning_effort"] = "none"
        if schema is not None and self._structured:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "ket_qua", "strict": True,
                                "schema": to_json_schema(schema)},
            }
        elif schema is not None:
            body["messages"][0]["content"] = prompt + _JSON_ONLY
        return body

    def _call(self, prompt: str, log: Log, schema: dict | None = None,
              temperature: float = 0.2) -> str:
        self._ensure_model(log)
        url = f"{self.base_url}/chat/completions"
        last_error = "không rõ"
        for attempt in range(MAX_ATTEMPTS):
            self.stats.requests += 1
            try:
                response = _post(url, self._body(prompt, schema, temperature), self.api_key)
            except urllib.error.HTTPError as exc:
                last_error = _error_detail(exc)
                if _is_context_overflow(last_error):
                    raise ResponseTruncated(f"Vượt độ dài ngữ cảnh của model: {last_error}")
                if exc.code == 400 and self._no_think and "reasoning" in last_error.lower():
                    self._no_think = False
                    log("Máy chủ không nhận tham số tắt suy nghĩ, gửi lại không có nó.", "warn")
                    continue
                if exc.code == 400 and self._structured and schema is not None and (
                        "response_format" in last_error or "json_schema" in last_error):
                    self._structured = False
                    log("Máy chủ không nhận JSON schema, gửi lại kiểu thường.", "warn")
                    continue
                if exc.code >= 500 and attempt + 1 < MAX_ATTEMPTS:
                    log(f"Máy chủ AI lỗi {exc.code}, thử lại.", "warn")
                    time.sleep(RETRY_PAUSE)
                    continue
                raise TranslationError(f"Máy chủ AI lỗi {exc.code}: {last_error}") from exc
            except TimeoutError as exc:
                raise TranslationError(
                    f"Model trên máy không trả lời sau {REQUEST_TIMEOUT} giây.") from exc
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, TimeoutError):
                    raise TranslationError(
                        f"Model trên máy không trả lời sau {REQUEST_TIMEOUT} giây.") from exc
                raise _unreachable(self.base_url, exc.reason) from exc
            return self._read(response, schema)
        raise TranslationError(f"Thử nhiều lần vẫn hỏng. Lỗi cuối: {last_error}")

    @staticmethod
    def _read(response: dict, schema: dict | None) -> str:
        choices = response.get("choices") or []
        if not choices:
            raise TranslationError("Máy chủ AI không trả về nội dung.")
        choice = choices[0]
        if choice.get("finish_reason") == "length":
            raise ResponseTruncated("Câu trả lời bị cắt ngang vì quá dài.")
        content = (choice.get("message") or {}).get("content") or ""
        return extract_json(content) if schema is not None else content.strip()


class LocalTranslator(SubtitleTranslation, LocalClient):
    def __init__(
        self,
        base_url: str = DEFAULT_URL,
        model: str = "",
        api_key: str = "",
        batch_size: int = DEFAULT_BATCH,
        target_language: str = "tiếng Việt",
        instructions: str = "",
    ) -> None:
        LocalClient.__init__(self, base_url, model, api_key)
        self._setup_translation(min(batch_size, TRANSLATE_BATCH), target_language, instructions)
