"""Vision-model providers: the same read through the CSIC gateway, Gemini or an OpenAI-style server, each person with their own keys."""
import json

import pytest

from diga import lib, readers


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGA_HOME", str(tmp_path / "library"))
    (tmp_path / "library").mkdir()
    for v in ("DIGA_VLM_PROVIDER", "DIGA_VLM_URL", "DIGA_VLM_MODEL", "DIGA_VLM_KEY", "CSIC_LLM_API_KEY", "CSIC_API_KEY",
              "ANTHROPIC_API_KEY", "DIGA_GEMINI_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DIGA_GEMINI_MODEL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setitem(readers.VLM_PROVIDERS["gemini"], "key_file", str(tmp_path / "no-such-key"))
    return tmp_path / "library"


def _capture(monkeypatch, answer):
    sent = []

    def post(req):
        sent.append(req)
        return answer
    monkeypatch.setattr(readers, "_post", post)
    return sent


def test_the_default_is_the_csic_gateway_through_its_relay(home, monkeypatch):
    monkeypatch.setenv("DIGA_VLM_KEY", "k1")
    monkeypatch.setenv("DIGA_VLM_MODEL", "Qwen/Qwen3.8-27B")
    monkeypatch.setenv("DIGA_RELAY_URL", "http://127.0.0.1:18799")
    sent = _capture(monkeypatch, {"content": [{"type": "text", "text": '{"kind": "table"}'}], "model": "Qwen/Qwen3.8-27B",
                                  "usage": {"input_tokens": 5, "output_tokens": 2}})
    got, meta = readers._ask(b"img", "p")
    assert got == {"kind": "table"}
    assert sent[0].full_url == "http://127.0.0.1:18799/v1/messages" and sent[0].get_header("X-api-key") is None
    assert sent[0].get_header("Authorization") is None and sent[0].get_header("X-diga-run")
    assert meta["provider"] == "csic" and meta["family"] == "qwen" and meta["usage"]["output_tokens"] == 2


def test_gemini_is_asked_in_its_own_api_and_its_usage_counted(home, monkeypatch, tmp_path):
    key = tmp_path / "gemini-key"
    key.write_text("gk\n", encoding="utf-8")
    monkeypatch.setitem(readers.VLM_PROVIDERS["gemini"], "key_file", str(key))
    sent = _capture(monkeypatch, {"candidates": [{"content": {"parts": [{"text": "thinking…", "thought": True},
                                                                        {"text": '{"lines": ["a"]}'}]}, "finishReason": "STOP"}],
                                  "modelVersion": "gemini-3.8-flash",
                                  "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3, "thoughtsTokenCount": 4}})
    with readers.use("gemini"):
        got, meta = readers._ask(b"img", "p", 500)
    req = sent[0]
    body = json.loads(req.data)
    assert req.full_url.endswith("/models/gemini-3.8-flash:generateContent") and req.get_header("X-goog-api-key") == "gk"
    assert "gk" not in req.full_url                                          # the key goes in a header, never in what is recorded
    assert body["generationConfig"]["maxOutputTokens"] == 500 and body["contents"][0]["parts"][1]["text"] == "p"
    assert got == {"lines": ["a"]}                                           # the thought part is not the answer
    assert meta["provider"] == "gemini" and meta["family"] == "gemini" and "gk" not in json.dumps(meta)
    assert meta["usage"]["input_tokens"] == 10 and meta["usage"]["output_tokens"] == 7


def test_a_model_can_be_named_with_the_provider(home, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gk")
    sent = _capture(monkeypatch, {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})
    assert readers.parse_reader("vlm:gemini:gemini-3.1-flash-lite") == ("gemini", "gemini-3.1-flash-lite")
    with readers.use(*readers.parse_reader("vlm:gemini:gemini-3.1-flash-lite")):
        _got, meta = readers._ask(b"img", "p")
    assert "/models/gemini-3.1-flash-lite:" in sent[0].full_url and meta["requested_model"] == "gemini-3.1-flash-lite"


def test_a_library_adds_an_openai_style_provider_without_its_key(home, monkeypatch):
    (home / "readers.toml").write_text('[vlm.local]\napi = "openai"\nurl = "http://127.0.0.1:8000/v1/chat/completions"\n'
                                       'model = "Qwen2.5-VL"\nkey_env = "LOCAL_VLM_KEY"\n\n'
                                       '[paddle]\nmodel = "PaddleOCR-VL"\ncommand = ["x", "{image}"]\n', encoding="utf-8")
    assert "vlm" not in readers.configured() and "paddle" in readers.configured()
    with readers.use("local"), pytest.raises(lib.DigaError, match="no key .* 'local' .*LOCAL_VLM_KEY"):
        readers._ask(b"img", "p")
    monkeypatch.setenv("LOCAL_VLM_KEY", "lk")
    sent = _capture(monkeypatch, {"choices": [{"message": {"content": '```json\n{"lines": []}\n```'}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": 8, "completion_tokens": 1}})
    with readers.use("local"):
        got, meta = readers._ask(b"img", "p")
    body = json.loads(sent[0].data)
    assert body["messages"][0]["content"][0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert got == {"lines": []} and meta["family"] == "qwen" and meta["usage"]["input_tokens"] == 8


def test_an_unknown_provider_or_api_is_said_plainly(home):
    with pytest.raises(lib.DigaError, match="unknown vision-model provider 'nope'"):
        readers.parse_reader("vlm:nope")
    (home / "readers.toml").write_text('[vlm.bad]\napi = "soap"\nurl = "u"\nmodel = "m"\n', encoding="utf-8")
    with pytest.raises(lib.DigaError, match="api must be one of"):
        readers.providers()


def test_the_default_provider_can_be_another(home, monkeypatch):
    monkeypatch.setenv("DIGA_VLM_PROVIDER", "gemini")
    assert readers.parse_reader("vlm") == ("gemini", None)
    assert readers.provider_cfg()[0] == "gemini"
