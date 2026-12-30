"""The real Google SDK against a local stand-in for the Gemini API."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from billdecoder.config import ConfigError, get_settings
from billdecoder.extract import extract_bill
from billdecoder.llm import GeminiClient, LLMError, make_client

SOURCE = Path(__file__).resolve().parent.parent
SETTINGS = replace(get_settings(), model_provider="gemini", model_name="gemini-4-hydrogen", api_key="test", use_cache=False,
                   effort="high")


def reply(text, reason="STOP"):
    return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": reason}]}


def error(code, status, message):
    return code, {"error": {"code": code, "status": status, "message": message}}


@pytest.fixture
def server():
    state = {"replies": [], "sent": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["sent"].append((self.path, body))
            code, data = state["replies"].pop(0)
            payload = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state["client"] = GeminiClient(SETTINGS, base_url=f"http://127.0.0.1:{httpd.server_port}")
    yield state
    httpd.shutdown()


def test_reads_a_bill(server):
    raw = (SOURCE / "tests/fixtures/KESC_0008.json").read_text(encoding="utf-8")
    server["replies"] = [reply("not json"), reply(raw)]
    res = extract_bill(SOURCE / "data/train/bills/KESC_0008.png", SETTINGS, server["client"])
    assert res.level1["provider"] == "KE" and res.level1["units_consumed"] == 151 and res.problems == []
    path, body = server["sent"][-1]
    assert path.endswith("/models/gemini-4-hydrogen:generateContent")
    parts = body["contents"][0]["parts"]
    assert sum("inlineData" in p for p in parts) == 3 and "text" in parts[-1]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert "HIGH" in config["thinkingConfig"].values()  # the SDK's own key spelling varies
    assert "temperature" not in config
    provider = config["responseJsonSchema"]["properties"]["provider"]
    assert "enum" not in provider and "LESCO" in provider["description"]


def test_text_answer(server):
    server["replies"] = [reply("Hello")]
    assert server["client"].complete("s", "u") == "Hello"


@pytest.mark.parametrize("response,expected", [
    (error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."), "key was rejected"),
    (error(404, "NOT_FOUND", "model not found"), "Check MODEL_NAME"),
    (reply("", "SAFETY"), "empty answer"),
    (reply("{", "MAX_TOKENS"), "ran out of output tokens"),
])
def test_errors_are_explained(server, response, expected):
    server["replies"] = [response]
    with pytest.raises(LLMError, match=expected):
        server["client"].complete("s", "u")


def test_busy_api_is_retried(server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    server["replies"] = [error(429, "RESOURCE_EXHAUSTED", "quota"), error(503, "UNAVAILABLE", "busy"), reply("ok")]
    assert server["client"].complete("s", "u") == "ok" and len(server["sent"]) == 3


def test_usage_limit_is_explained(server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    server["replies"] = [error(429, "RESOURCE_EXHAUSTED", "quota")] * 5
    with pytest.raises(LLMError, match="usage limit"):
        server["client"].complete("s", "u")


def test_no_connection_is_explained(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(LLMError, match="Could not reach"):
        GeminiClient(SETTINGS, base_url="http://127.0.0.1:9").complete("s", "u")


@pytest.mark.parametrize("change,expected", [
    ({"model_name": "claude-opus-5-6"}, "doesn't belong"), ({"model_provider": "other"}, "not supported"),
    ({"api_key": None}, "GEMINI_API_KEY")])
def test_wrong_settings_are_explained(change, expected):
    with pytest.raises(ConfigError, match=expected):
        make_client(replace(SETTINGS, **change))


def test_key_follows_the_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    for provider, key in (("gemini", "g"), ("anthropic", "a")):
        monkeypatch.setenv("MODEL_PROVIDER", provider)
        assert get_settings().api_key == key
