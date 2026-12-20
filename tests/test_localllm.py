"""LLM chạy trên máy (LM Studio, Ollama) qua API kiểu OpenAI."""

import io
import json
import urllib.error

import pytest

from videoocr import localllm
from videoocr.editor import DocumentEditor
from videoocr.localllm import (LocalClient, LocalTranslator, extract_json, list_local_models,
                               normalize_url, to_json_schema)
from videoocr.translator import RESPONSE_SCHEMA, ResponseTruncated, TranslationError


def reply(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def http_error(code, message):
    body = io.BytesIO(json.dumps({"error": message}).encode())
    return urllib.error.HTTPError("http://x", code, "err", {}, body)


@pytest.fixture
def server(monkeypatch):
    """Máy chủ giả: ghi lại yêu cầu, trả lời theo hàm ``answer``."""
    seen = []
    state = {"answer": lambda body: reply("{}")}

    def post(url, body, api_key="", timeout=0):
        seen.append((url, body))
        result = state["answer"](body)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(localllm, "_post", post)
    state["seen"] = seen
    return state


class TestUrl:
    @pytest.mark.parametrize("raw, expected", [
        ("", "http://localhost:1234/v1"),
        ("localhost:1234", "http://localhost:1234/v1"),
        ("http://localhost:11434/v1/", "http://localhost:11434/v1"),
        ("http://192.168.1.5:8080/api/v1", "http://192.168.1.5:8080/api/v1"),
    ])
    def test_normalize(self, raw, expected):
        assert normalize_url(raw) == expected


class TestSchema:
    def test_gemini_schema_becomes_json_schema(self):
        schema = to_json_schema(RESPONSE_SCHEMA)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        item = schema["properties"]["lines"]["items"]
        assert item["properties"]["id"]["type"] == "integer"
        assert item["required"] == ["id", "vi"]

    def test_extract_json_from_chatty_answer(self):
        text = '<think>suy nghĩ {lung tung}</think>Đây:\n```json\n{"doan": ["a"]}\n```'
        assert json.loads(extract_json(text)) == {"doan": ["a"]}


class TestModels:
    def test_lmstudio_lists_loaded_chat_models_first(self, monkeypatch):
        def get(url, api_key="", timeout=0):
            assert url == "http://localhost:1234/api/v0/models"
            return {"data": [
                {"id": "qwen3-14b", "type": "llm", "state": "not-loaded"},
                {"id": "nomic-embed", "type": "embeddings", "state": "loaded"},
                {"id": "gemma-4-e4b", "type": "vlm", "state": "loaded"},
            ]}
        monkeypatch.setattr(localllm, "_get", get)
        assert list_local_models("localhost:1234") == ["gemma-4-e4b", "qwen3-14b"]

    def test_other_servers_fall_back_to_openai_list(self, monkeypatch):
        def get(url, api_key="", timeout=0):
            if "/api/v0/" in url:
                raise urllib.error.HTTPError(url, 404, "nf", {}, io.BytesIO(b"{}"))
            return {"data": [{"id": "llama3"}, {"id": "nomic-embed-text"}]}
        monkeypatch.setattr(localllm, "_get", get)
        assert list_local_models("http://localhost:11434/v1") == ["llama3"]

    def test_server_down_gives_clear_advice(self, monkeypatch):
        def get(url, api_key="", timeout=0):
            raise urllib.error.URLError(ConnectionRefusedError("refused"))
        monkeypatch.setattr(localllm, "_get", get)
        with pytest.raises(TranslationError, match="Start Server"):
            list_local_models("localhost:1234")

    def test_empty_model_uses_first_available(self, monkeypatch, server):
        monkeypatch.setattr(localllm, "list_local_models", lambda url, key="": ["m-loaded"])
        client = LocalClient()
        client._call("x", lambda m, l: None)
        assert client.model == "m-loaded"
        assert server["seen"][0][1]["model"] == "m-loaded"


class TestCall:
    def test_sends_json_schema_and_returns_content(self, server):
        server["answer"] = lambda body: reply('{"doan": ["Một."]}')
        client = LocalClient(model="m")
        raw = client._call("lời nhắc", lambda m, l: None,
                           schema={"type": "OBJECT", "properties": {"doan": {
                               "type": "ARRAY", "items": {"type": "STRING"}}}})
        assert json.loads(raw) == {"doan": ["Một."]}
        url, body = server["seen"][0]
        assert url == "http://localhost:1234/v1/chat/completions"
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["schema"]["type"] == "object"

    def test_length_cut_is_truncation(self, server):
        server["answer"] = lambda body: reply('{"doan": ["Mộ', finish="length")
        with pytest.raises(ResponseTruncated):
            LocalClient(model="m")._call("x", lambda m, l: None, schema={"type": "OBJECT"})

    def test_context_overflow_is_truncation(self, server):
        server["answer"] = lambda body: http_error(
            400, "The number of tokens to keep from the initial prompt is greater than "
                 "the context length")
        with pytest.raises(ResponseTruncated):
            LocalClient(model="m")._call("x", lambda m, l: None, schema={"type": "OBJECT"})

    def test_falls_back_when_schema_not_supported(self, server):
        def answer(body):
            if "response_format" in body:
                return http_error(400, "response_format json_schema is not supported")
            return reply('Kết quả: {"doan": ["A."]}')
        server["answer"] = answer
        client = LocalClient(model="m")
        raw = client._call("x", lambda m, l: None, schema={"type": "OBJECT"})
        assert json.loads(raw) == {"doan": ["A."]}
        assert "Chỉ trả về đúng một đối tượng JSON" in server["seen"][-1][1]["messages"][0]["content"]

    def test_asks_thinking_models_not_to_think(self, server):
        LocalClient(model="m")._call("x", lambda m, l: None)
        assert server["seen"][0][1]["reasoning_effort"] == "none"

    def test_drops_reasoning_flag_when_server_rejects_it(self, server):
        def answer(body):
            if "reasoning_effort" in body:
                return http_error(400, "Unrecognized parameter: reasoning_effort")
            return reply("ok")
        server["answer"] = answer
        assert LocalClient(model="m")._call("x", lambda m, l: None) == "ok"

    def test_connection_refused_is_clear(self, server):
        server["answer"] = lambda body: urllib.error.URLError(ConnectionRefusedError())
        with pytest.raises(TranslationError, match="LM Studio"):
            LocalClient(model="m")._call("x", lambda m, l: None)


class TestTranslator:
    def test_translates_with_local_model_and_small_batches(self, server):
        def answer(body):
            payload = body["messages"][0]["content"]
            start = payload.index("[{")
            items = json.loads(payload[start:payload.index("]", start) + 1])
            return reply(json.dumps({"lines": [{"id": it["id"], "vi": "VI " + it["text"]}
                                               for it in items]}, ensure_ascii=False))
        server["answer"] = answer
        translator = LocalTranslator(model="m", batch_size=200)
        assert translator.batch_size == localllm.TRANSLATE_BATCH
        assert translator.translate(["你好", "再见"]) == ["VI 你好", "VI 再见"]


class TestEditor:
    def test_editor_runs_on_local_client(self, server):
        server["answer"] = lambda body: reply('{"doan": ["Xin chào các bạn."]}')
        editor = DocumentEditor(LocalClient(model="m"), chunk_chars=localllm.EDIT_CHUNK_CHARS)
        assert editor.edit(["xin chào các bạn"]) == ["Xin chào các bạn."]
