"""Tests for JSON extraction (parse_model_json) and normalization (normalize_diagnosis)."""
import json

import pytest

from autopsy.validate import (ModelOutputError, normalize_diagnosis, parse_diagnosis, parse_model_json,
                              strip_trailing_commas)

GOOD = {
    "issue": "Whitespace in order_id",
    "failure_type": "tool_call",
    "root_cause": "order_id has leading and trailing spaces.",
    "problematic_step": "arguments.order_id",
    "confidence": "high",
    "improved_prompt": "Trim IDs.",
    "corrected_tool_call": {"tool": "get_order_status", "arguments": {"order_id": "ORD-10482"}},
    "next_steps": ["Trim", "Retest", "Add a test"],
}


# ---- extraction -----------------------------------------------------------------------------
def test_parses_plain_json():
    assert parse_model_json(json.dumps(GOOD)) == GOOD


def test_parses_markdown_fenced_json():
    assert parse_model_json("```json\n" + json.dumps(GOOD) + "\n```") == GOOD
    assert parse_model_json("```\n" + json.dumps(GOOD) + "\n```") == GOOD


def test_parses_json_surrounded_by_chatter():
    txt = "Sure! Here is the diagnosis:\n" + json.dumps(GOOD) + "\nHope this helps {really}."
    assert parse_model_json(txt) == GOOD


def test_repairs_trailing_commas_but_not_commas_inside_strings():
    v = parse_model_json('{"issue": "a, }", "root_cause": "x", "next_steps": ["one", "two",],}')
    assert v["issue"] == "a, }" and v["next_steps"] == ["one", "two"]
    assert strip_trailing_commas('{"a": "x,]"}') == '{"a": "x,]"}'


def test_braces_inside_strings_do_not_break_extraction():
    assert parse_model_json('note {"issue": "uses } brace", "root_cause": "r"} trailing')["issue"] == "uses } brace"


@pytest.mark.parametrize("bad", ["I cannot help with that.", "", "   ", None, "{not json", "[1,2,3]", 42])
def test_non_json_output_raises(bad):
    with pytest.raises(ModelOutputError):
        parse_model_json(bad)


# ---- normalization --------------------------------------------------------------------------
def test_valid_diagnosis_passes_without_warnings():
    d, warnings = normalize_diagnosis(GOOD)
    assert warnings == []
    assert d.failure_type == "tool_call" and d.confidence == "high"
    assert d.corrected_tool_call == GOOD["corrected_tool_call"]


def test_unknown_failure_type_falls_back_with_warning_and_casing_is_normalized():
    d, w = normalize_diagnosis({**GOOD, "failure_type": "hallucination"})
    assert d.failure_type == "workflow" and 'Unknown failure_type "hallucination"' in w[0]
    d, w = normalize_diagnosis({**GOOD, "failure_type": "  JSON_FORMAT "})
    assert d.failure_type == "json_format" and w == []


def test_invalid_or_missing_confidence_defaults_to_low():
    assert normalize_diagnosis({**GOOD, "confidence": "certain"})[0].confidence == "low"
    no_conf = {k: v for k, v in GOOD.items() if k != "confidence"}
    assert normalize_diagnosis(no_conf)[0].confidence == "low"


def test_missing_fields_get_safe_defaults_and_warnings():
    d, w = normalize_diagnosis({"root_cause": "Only a cause."})
    assert d.issue == "Agent failure" and d.problematic_step == "Not identified"
    assert d.improved_prompt == "" and d.corrected_tool_call is None and len(d.next_steps) == 1
    assert len(w) >= 4


@pytest.mark.parametrize("bad", [{"failure_type": "prompt"}, None, [GOOD], "text"])
def test_object_without_issue_or_root_cause_is_rejected(bad):
    with pytest.raises(ModelOutputError):
        normalize_diagnosis(bad)


def test_corrected_tool_call_string_is_parsed_null_becomes_none_garbage_kept_with_warning():
    d, _ = normalize_diagnosis({**GOOD, "corrected_tool_call": '{"tool":"x","arguments":{},}'})
    assert d.corrected_tool_call == {"tool": "x", "arguments": {}}
    for v in ("null", "NULL", "", "  ", None):
        assert normalize_diagnosis({**GOOD, "corrected_tool_call": v})[0].corrected_tool_call is None
    d, w = normalize_diagnosis({**GOOD, "corrected_tool_call": "call send_email()"})
    assert d.corrected_tool_call == "call send_email()" and "not valid JSON" in " ".join(w)


def test_next_steps_string_junk_and_cap():
    assert normalize_diagnosis({**GOOD, "next_steps": "Do X"})[0].next_steps == ["Do X"]
    assert normalize_diagnosis({**GOOD, "next_steps": ["a", "", "  ", "b"]})[0].next_steps == ["a", "b"]
    assert len(normalize_diagnosis({**GOOD, "next_steps": [f"s{i}" for i in range(12)]})[0].next_steps) == 8


def test_parse_diagnosis_on_messy_real_world_output():
    messy = "```json\n" + json.dumps({**GOOD, "confidence": "HIGH"}).rstrip("}") + ",}\n```"
    d, w = parse_diagnosis(messy)
    assert d.confidence == "high" and w == []
