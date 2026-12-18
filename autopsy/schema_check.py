"""Verify a corrected tool call against a JSON Schema the user pasted (uses the `jsonschema` library).

Safety: remote $ref lookups are disabled. A pasted schema can never make the server fetch a URL.
`format` is not enforced (jsonschema does not by default); it is reported in `ignoredKeywords`.
"""
from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from referencing import Registry
from referencing.exceptions import NoSuchResource

from .models import Verification
from .validate import strip_trailing_commas

MAX_ERRORS = 10


def _no_remote(uri: str):  # pragma: no cover - trivial
    raise NoSuchResource(ref=uri)


_REGISTRY = Registry(retrieve=_no_remote)  # type: ignore[call-arg]


def unwrap_schema(s: Any) -> Any:
    """Accept a plain JSON Schema, or a whole tool definition that wraps one (OpenAI / Anthropic style)."""
    if not isinstance(s, dict):
        return s
    fn = s.get("function")
    if isinstance(fn, dict) and isinstance(fn.get("parameters"), dict):
        return fn["parameters"]
    if isinstance(s.get("parameters"), dict):
        return s["parameters"]
    if isinstance(s.get("input_schema"), dict):
        return s["input_schema"]
    return s


def pick_arguments(call: Any) -> tuple[Any, str]:
    """Which part of the corrected call does the schema describe? The arguments, if there are any."""
    if not isinstance(call, dict):
        return call, "whole call"
    for key in ("arguments", "args", "parameters", "input"):
        if key in call:
            value = call[key]
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    pass  # validate the raw string; the type check will fail on it
            return value, key
    return call, "whole call"


def _path(error) -> str:
    out = "$"
    for part in error.absolute_path:
        out += f"[{part}]" if isinstance(part, int) else f".{part}"
    return out


def _has_format_keyword(node: Any) -> bool:
    if isinstance(node, dict):
        if isinstance(node.get("format"), str):
            return True
        return any(_has_format_keyword(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_format_keyword(v) for v in node)
    return False


def _load_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return json.loads(strip_trailing_commas(text))


def verify_tool_call(schema_text: str | None, corrected_tool_call: Any) -> Verification:
    """Check the corrected call's arguments against the pasted schema.

    Status: skipped | schema_invalid | no_tool_call | pass | fail
    """
    if not isinstance(schema_text, str) or not schema_text.strip():
        return Verification(status="skipped")

    try:
        schema = _load_json(schema_text)
    except ValueError:
        return Verification(status="schema_invalid", errors=["The pasted tool schema is not valid JSON."])
    schema = unwrap_schema(schema)
    if not isinstance(schema, (dict, bool)):
        return Verification(status="schema_invalid", errors=["The pasted tool schema must be a JSON object."])

    call = corrected_tool_call
    if isinstance(call, str):
        try:
            call = json.loads(call)
        except ValueError:
            call = None
    if not isinstance(call, (dict, list)):
        return Verification(status="no_tool_call")

    try:
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema, registry=_REGISTRY)
        value, where = pick_arguments(call)
        errors = sorted(validator.iter_errors(value), key=lambda e: [str(p) for p in e.absolute_path])
    except SchemaError as e:
        return Verification(status="schema_invalid", errors=[f"The pasted tool schema is not a valid JSON Schema: {e.message}"])
    except Exception as e:  # unresolvable $ref, bad regex, ...
        return Verification(
            status="schema_invalid",
            errors=[f"The schema could not be checked ({type(e).__name__}). Remote $ref lookups are disabled."],
        )

    messages = [f"{_path(e)}: {e.message}" for e in errors[:MAX_ERRORS]]
    if len(errors) > MAX_ERRORS:
        messages.append(f"...and {len(errors) - MAX_ERRORS} more.")
    return Verification(
        status="fail" if errors else "pass",
        errors=messages,
        ignoredKeywords=["format"] if _has_format_keyword(schema) else [],
        checked=where,
    )
