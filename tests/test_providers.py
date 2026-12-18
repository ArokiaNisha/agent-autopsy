"""Provider layer: config, request shapes, response parsing, error mapping. No real network calls."""
import asyncio
import json

import httpx
import pytest

from autopsy import providers
from autopsy.providers import ApiError, ConfigError, UpstreamError, call_llm, load_config

MSGS = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}]
OPENAI_ENV = {"OPENAI_API_KEY": "k", "OPENAI_MODEL": "m1"}
ANTHROPIC_ENV = {"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "ak"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for v in ("LLM_PROVIDER OPENAI_API_KEY OPENAI_MODEL OPENAI_BASE_URL ANTHROPIC_API_KEY ANTHROPIC_MODEL "
              "ANTHROPIC_BASE_URL LLM_MAX_TOKENS LLM_TEMPERATURE").split():
        monkeypatch.delenv(v, raising=False)


REAL_CLIENT = httpx.AsyncClient


def use_transport(monkeypatch, handler):
    real = REAL_CLIENT
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def run(env, monkeypatch, handler):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    use_transport(monkeypatch, handler)
    return asyncio.run(call_llm(MSGS, 5))


# ---- config ----
def test_default_provider_is_openai():
    assert load_config(dict(OPENAI_ENV)).provider == "openai"


@pytest.mark.parametrize("env,var", [
    ({}, "OPENAI_API_KEY"),
    ({"OPENAI_API_KEY": "k"}, "OPENAI_MODEL"),
    ({"LLM_PROVIDER": "anthropic"}, "ANTHROPIC_API_KEY"),
])
def test_missing_vars_are_named(env, var):
    with pytest.raises(ConfigError) as e:
        load_config(env)
    assert var in e.value.message and e.value.status == 500


def test_unknown_provider_rejected():
    with pytest.raises(ConfigError, match="LLM_PROVIDER"):
        load_config({"LLM_PROVIDER": "bard", **OPENAI_ENV})


def test_bad_numbers_rejected():
    with pytest.raises(ConfigError, match="LLM_MAX_TOKENS"):
        load_config({**OPENAI_ENV, "LLM_MAX_TOKENS": "lots"})
    with pytest.raises(ConfigError, match="LLM_TEMPERATURE"):
        load_config({**OPENAI_ENV, "LLM_TEMPERATURE": "hot"})


def test_anthropic_default_model_and_temperature_omitted_by_default():
    cfg = load_config(ANTHROPIC_ENV)
    assert cfg.model == "claude-haiku-5-5" and cfg.temperature is None


def test_provider_name_is_case_insensitive():
    assert load_config({"LLM_PROVIDER": " Anthropic ", "ANTHROPIC_API_KEY": "x"}).provider == "anthropic"


# ---- request shapes ----
def test_openai_request_shape():
    url, headers, body = providers.build_request(load_config(OPENAI_ENV), MSGS)
    assert url == "https://api.openai.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer k"
    assert body["messages"] == MSGS and body["model"] == "m1"
    assert body["max_completion_tokens"] == 8000
    assert "max_tokens" not in body and "temperature" not in body


def test_openai_temperature_sent_only_when_set_and_base_url_override():
    cfg = load_config({**OPENAI_ENV, "LLM_TEMPERATURE": "0.2", "OPENAI_BASE_URL": "http://localhost:9/v1/"})
    url, _, body = providers.build_request(cfg, MSGS)
    assert body["temperature"] == 0.2 and url == "http://localhost:9/v1/chat/completions"


def test_anthropic_request_shape_puts_system_at_top_level():
    url, headers, body = providers.build_request(load_config(ANTHROPIC_ENV), MSGS)
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["x-api-key"] == "ak" and headers["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in headers
    assert body["system"] == "SYS" and body["messages"] == [{"role": "user", "content": "hi"}]
    assert body["max_tokens"] == 8000


# ---- end to end through call_llm with a mock transport ----
def test_openai_call_returns_content_and_model(monkeypatch):
    seen = {}

    def handler(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"model": "m1-2026", "choices": [{"message": {"content": "OK"}}]})

    assert run(OPENAI_ENV, monkeypatch, handler) == ("OK", "m1-2026")
    assert seen["url"].endswith("/chat/completions") and seen["auth"] == "Bearer k"
    assert seen["body"]["max_completion_tokens"] == 8000


def test_anthropic_call_joins_text_blocks(monkeypatch):
    def handler(req):
        assert req.headers["x-api-key"] == "ak"
        return httpx.Response(200, json={"model": "claude-haiku-5-5", "content": [
            {"type": "text", "text": '{"a":'}, {"type": "thinking", "thinking": "x"}, {"type": "text", "text": "1}"}]})

    assert run(ANTHROPIC_ENV, monkeypatch, handler) == ('{"a":1}', "claude-haiku-5-5")


@pytest.mark.parametrize("env,payload", [
    (OPENAI_ENV, {"choices": []}),
    (OPENAI_ENV, {"nope": 1}),
    (ANTHROPIC_ENV, {"content": []}),
    (ANTHROPIC_ENV, {"content": [{"type": "tool_use"}]}),
])
def test_odd_success_shapes_give_none_not_a_crash(monkeypatch, env, payload):
    content, _ = run(env, monkeypatch, lambda r: httpx.Response(200, json=payload))
    assert content is None


def test_non_json_success_body_gives_none(monkeypatch):
    content, model = run(OPENAI_ENV, monkeypatch, lambda r: httpx.Response(200, text="<html>"))
    assert content is None and model == "m1"


def test_upstream_error_carries_status_detail_provider(monkeypatch):
    h = lambda r: httpx.Response(429, json={"error": {"message": "You exceeded your quota"}})
    with pytest.raises(UpstreamError) as e:
        run(OPENAI_ENV, monkeypatch, h)
    assert (e.value.status, e.value.detail, e.value.provider) == (429, "You exceeded your quota", "openai")
    h2 = lambda r: httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
    with pytest.raises(UpstreamError) as e2:
        run(ANTHROPIC_ENV, monkeypatch, h2)
    assert e2.value.provider == "anthropic" and "x-api-key" in e2.value.detail


def test_timeout_and_network_errors_map_to_504_502(monkeypatch):
    def boom(exc):
        def h(r):
            raise exc
        return h
    with pytest.raises(ApiError) as e:
        run(OPENAI_ENV, monkeypatch, boom(httpx.ReadTimeout("slow")))
    assert e.value.status == 504
    with pytest.raises(ApiError) as e:
        run(OPENAI_ENV, monkeypatch, boom(httpx.ConnectError("down")))
    assert e.value.status == 502


def test_missing_config_fails_before_any_network_call(monkeypatch):
    use_transport(monkeypatch, lambda r: pytest.fail("network must not be touched"))
    with pytest.raises(ConfigError):
        asyncio.run(call_llm(MSGS, 5))


# ---- user-facing messages ----
@pytest.mark.parametrize("status,needle", [(401, "OPENAI_API_KEY"), (402, "billing"), (403, "denied"),
                                           (404, "model name"), (429, "quota"), (503, "busy"), (529, "busy")])
def test_upstream_messages(status, needle):
    assert needle in providers.upstream_message(UpstreamError(status, "", "openai"))


def test_upstream_message_names_the_right_provider_and_key():
    m = providers.upstream_message(UpstreamError(401, "", "anthropic"))
    assert "Anthropic" in m and "ANTHROPIC_API_KEY" in m


def test_no_bharatcode_left_in_code():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    hits = [str(p) for p in list(root.glob("autopsy/*.py")) + list(root.glob("api/*.py")) if "bharat" in p.read_text().lower()]
    assert hits == []
