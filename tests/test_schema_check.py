import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from autopsy.schema_check import verify_tool_call

SCHEMA = json.dumps({
    "type": "object", "required": ["order_id"],
    "properties": {"order_id": {"type": "string", "pattern": r"^ORD-\d+$"}, "qty": {"type": "integer", "minimum": 1}},
    "additionalProperties": False,
})


def test_passes_a_correct_call_and_checks_the_arguments_part():
    r = verify_tool_call(SCHEMA, {"tool": "get_order_status", "arguments": {"order_id": "ORD-10482"}})
    assert r.status == "pass" and r.checked == "arguments" and r.errors == []


def test_fails_stray_whitespace_via_pattern_with_readable_error():
    r = verify_tool_call(SCHEMA, {"tool": "x", "arguments": {"order_id": " ORD-10482 "}})
    assert r.status == "fail" and r.errors[0].startswith("$.order_id:")


def test_reports_missing_required_wrong_type_minimum_and_extra_property():
    text = "\n".join(verify_tool_call(SCHEMA, {"arguments": {"qty": "2", "extra": 1}}).errors)
    assert "'order_id' is a required property" in text
    assert "$.qty: '2' is not of type 'integer'" in text
    assert "'extra' was unexpected" in text
    assert verify_tool_call(SCHEMA, {"arguments": {"order_id": "ORD-1", "qty": 0}}).errors[0].startswith("$.qty: 0 is less than")


def test_enum_items_and_oneof():
    s = json.dumps({"type": "object", "properties": {
        "priority": {"enum": ["low", "high"]},
        "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
        "id": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}})
    assert verify_tool_call(s, {"arguments": {"priority": "high", "tags": ["a"], "id": 5}}).status == "pass"
    bad = "\n".join(verify_tool_call(s, {"arguments": {"priority": "urgent", "tags": ["a", 2, "c"], "id": 1.5}}).errors)
    assert "$.priority" in bad and "$.tags[1]" in bad and "$.tags" in bad and "$.id" in bad


def test_accepts_whole_tool_definitions_openai_and_anthropic_style():
    openai = json.dumps({"type": "function", "function": {"name": "t", "parameters": json.loads(SCHEMA)}})
    anthropic = json.dumps({"name": "t", "input_schema": json.loads(SCHEMA)})
    for d in (openai, anthropic):
        assert verify_tool_call(d, {"arguments": {"order_id": "ORD-1"}}).status == "pass"
        assert verify_tool_call(d, {"arguments": {"order_id": "bad"}}).status == "fail"


def test_arguments_as_json_string_flat_call_and_string_call():
    assert verify_tool_call(SCHEMA, {"arguments": '{"order_id":"ORD-9"}'}).status == "pass"
    flat = verify_tool_call(SCHEMA, {"order_id": "ORD-9"})
    assert flat.status == "pass" and flat.checked == "whole call"
    assert verify_tool_call(SCHEMA, '{"arguments":{"order_id":"ORD-3"}}').status == "pass"


def test_format_keyword_is_reported_as_not_enforced():
    s = json.dumps({"type": "object", "properties": {"when": {"type": "string", "format": "date"}}})
    r = verify_tool_call(s, {"arguments": {"when": "not a date"}})
    assert r.status == "pass" and r.ignoredKeywords == ["format"]


def test_skipped_schema_invalid_and_no_tool_call_states():
    assert verify_tool_call("", {"arguments": {}}).status == "skipped"
    assert verify_tool_call(None, {"arguments": {}}).status == "skipped"
    assert verify_tool_call("{not json", {"arguments": {}}).status == "schema_invalid"
    assert verify_tool_call("[1,2]", {"arguments": {}}).status == "schema_invalid"
    assert verify_tool_call('{"type": "nonsense"}', {"arguments": {}}).status == "schema_invalid"
    assert verify_tool_call(SCHEMA, None).status == "no_tool_call"
    assert verify_tool_call(SCHEMA, "call send_email()").status == "no_tool_call"


def test_remote_ref_is_never_fetched():
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"type":"string"}')

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = json.dumps({"type": "object", "properties": {"a": {"$ref": f"http://127.0.0.1:{srv.server_address[1]}/x.json"}}})
        r = verify_tool_call(s, {"arguments": {"a": 5}})
    finally:
        srv.shutdown()
    assert r.status == "schema_invalid" and hits == []
