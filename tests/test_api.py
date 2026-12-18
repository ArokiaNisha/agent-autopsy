import json

import pytest
from fastapi.testclient import TestClient

from api.debug import HITS, app
from autopsy import service

GOOD = {
    "issue": "Whitespace in order_id", "failure_type": "tool_call", "root_cause": "order_id has stray spaces.",
    "problematic_step": "arguments.order_id", "confidence": "high", "improved_prompt": "Trim IDs.",
    "corrected_tool_call": {"tool": "get_order_status", "arguments": {"order_id": "ORD-10482"}},
    "next_steps": ["Trim", "Retest", "Add a test"],
}
INPUT = {
    "objective": "Look up order ORD-10482",
    "toolCall": '{"tool":"get_order_status","arguments":{"order_id":" ORD-10482 "}}',
    "errorMessage": "ORDER_NOT_FOUND",
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
    for name in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN", "DAILY_REQUEST_CAP"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "1000")
    HITS.clear()


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def model(monkeypatch):
    """Replace the model call. `replies` is a list of contents (or exceptions) returned in order."""
    class Fake:
        def __init__(self):
            self.replies = [json.dumps(GOOD)]
            self.calls = []

        def set(self, *replies):
            self.replies = list(replies)

    fake = Fake()

    async def call(messages, timeout_s):
        fake.calls.append(messages)
        reply = fake.replies[min(len(fake.calls), len(fake.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply, "stub-model"

    monkeypatch.setattr(service, "call_llm", call)
    return fake


def post(client, body, path="/api/debug", **kw):
    return client.post(path, json=body, **kw)


def test_happy_path_shape(client, model):
    r = post(client, INPUT)
    assert r.status_code == 200
    body = r.json()
    assert body["attempts"] == 1 and body["warnings"] == [] and body["model"] == "stub-model"
    assert body["diagnosis"]["failure_type"] == "tool_call"
    assert body["redaction"] == {"applied": False, "total": 0, "counts": {}}
    assert body["verification"]["status"] == "skipped"
    assert len(model.calls) == 1


def test_secrets_emails_phones_are_redacted_before_the_model_call(client, model):
    dirty = {**INPUT, "objective": "Email priya@example.com, phone +91 98765 43210",
             "systemPrompt": "Use key sk-proj-AbCdEf1234567890XyZ and password=hunter2"}
    r = post(client, dirty)
    sent = json.dumps(model.calls[0])
    for secret in ("priya@example.com", "98765 43210", "AbCdEf1234567890", "hunter2"):
        assert secret not in sent
    assert "[REDACTED_EMAIL]" in sent
    assert r.json()["redaction"]["counts"] == {"api_key": 1, "secret_value": 1, "email": 1, "phone": 1}


def test_fenced_json_trailing_comma_and_wrong_enum_repaired_without_retry(client, model):
    messy = "```json\n" + json.dumps({**GOOD, "failure_type": "weird"}).rstrip("}") + ",}\n```"
    model.set(messy)
    body = post(client, INPUT).json()
    assert len(model.calls) == 1
    assert body["diagnosis"]["failure_type"] == "workflow" and "Unknown failure_type" in body["warnings"][0]


def test_non_json_first_answer_retries_once_with_the_correction(client, model):
    model.set("Sorry, a long essay with no JSON.", json.dumps(GOOD))
    r = post(client, INPUT)
    assert r.status_code == 200 and r.json()["attempts"] == 2 and len(model.calls) == 2
    retry = model.calls[1]
    assert retry[-2]["role"] == "assistant" and "ONLY the single JSON object" in retry[-1]["content"]


def test_non_json_twice_returns_502_after_exactly_two_calls(client, model):
    model.set("still not json")
    r = post(client, INPUT)
    assert r.status_code == 502 and len(model.calls) == 2
    assert "did not return a usable diagnosis after a retry" in r.json()["error"]


def test_empty_model_content_is_retried(client, model):
    model.set(None, json.dumps(GOOD))
    assert post(client, INPUT).status_code == 200 and len(model.calls) == 2


def test_upstream_errors_are_mapped_and_not_retried(client, model):
    model.set(service.UpstreamError(402, "Need a plan"))
    r = post(client, INPUT)
    assert r.status_code == 502 and len(model.calls) == 1
    assert "402" in r.json()["error"] and "Need a plan" in r.json()["error"]
    model.calls.clear()
    model.set(service.UpstreamError(401, "bad"))
    assert "401" in post(client, INPUT).json()["error"]


@pytest.mark.parametrize("body,status", [
    ({"toolCall": "x"}, 400),                              # no objective
    ({"objective": "x"}, 400),                             # no evidence
    ({**INPUT, "notes": "a" * 9000}, 413),                 # field too long
    ({**INPUT, "notes": 5}, 400),                          # wrong type
    ({**INPUT, "notes": None}, 200),                       # null is treated as empty
    ({**INPUT, **{k: "a" * 7000 for k in ("notes", "systemPrompt", "toolOutput", "modelResponse", "expectedOutput")}}, 413),
])
def test_input_validation(client, model, body, status):
    r = post(client, body)
    assert r.status_code == status
    if status != 200:
        assert "error" in r.json() and len(model.calls) == 0


def test_bad_bodies(client, model):
    assert post(client, [1, 2]).status_code == 400
    assert client.post("/api/debug", content="{not json", headers={"content-type": "application/json"}).json() == {"error": "Request body must be valid JSON."}
    assert client.post("/api/debug").status_code == 400


def test_get_is_405_with_error_key(client):
    r = client.get("/api/debug")
    assert r.status_code == 405 and r.json() == {"error": "Use POST /api/debug"}


def test_missing_api_key_is_500_and_model_not_called(client, model, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    r = post(client, INPUT)
    assert r.status_code == 500 and "OPENAI_API_KEY" in r.json()["error"] and not model.calls


def test_api_key_never_appears_in_a_response(client, model):
    assert "test-key-not-real" not in post(client, INPUT).text


def test_unexpected_exception_returns_generic_500(client, model):
    model.set(RuntimeError("boom with secrets"))
    r = post(client, INPUT)
    assert r.status_code == 500 and r.json() == {"error": "Unexpected server error."}


def test_verify_fix_pass_fail_and_schema_sent_to_model(client, model):
    schema = json.dumps({"type": "object", "required": ["order_id"], "properties": {"order_id": {"type": "string", "pattern": r"^ORD-\d+$"}}})
    r = post(client, {**INPUT, "toolSchema": schema})
    assert r.json()["verification"]["status"] == "pass"
    assert "TOOL SCHEMA" in json.dumps(model.calls[0])
    bad = {**GOOD, "corrected_tool_call": {"tool": "t", "arguments": {"order_id": " ORD-10482 "}}}
    model.set(json.dumps(bad))
    v = post(client, {**INPUT, "toolSchema": schema}).json()["verification"]
    assert v["status"] == "fail" and "order_id" in v["errors"][0]


def test_cors_allowed_origin_is_case_insensitive_and_others_get_no_header(client, monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://ArokiaNisha.github.io/")
    ok = client.options("/api/debug", headers={"origin": "https://arokianisha.github.io"})
    assert ok.status_code == 204 and ok.headers["access-control-allow-origin"] == "https://arokianisha.github.io"
    other = client.options("/api/debug", headers={"origin": "https://evil.example"})
    assert "access-control-allow-origin" not in other.headers


def test_cors_defaults_to_wildcard_when_not_configured(client):
    assert client.options("/api/debug").headers["access-control-allow-origin"] == "*"


@pytest.mark.parametrize("path", ["/api/debug", "/debug", "/"])
def test_all_three_paths_work(client, model, path):
    assert post(client, INPUT, path=path).status_code == 200


def test_rate_limit_returns_429(client, model, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    codes = [post(client, INPUT).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
