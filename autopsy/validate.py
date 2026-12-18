"""Parse and normalize the model's JSON diagnosis. Pure functions, no network."""
from __future__ import annotations

import json
import re
from typing import Any

from .models import CONFIDENCES, FAILURE_TYPES, Diagnosis

FALLBACK_TYPE = "workflow"
FALLBACK_CONFIDENCE = "low"


class ModelOutputError(ValueError):
    """The model's answer could not be turned into a usable diagnosis."""


def strip_trailing_commas(text: str) -> str:
    """Remove commas that sit right before } or ] (outside of strings)."""
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif ch == ",":
            j = i + 1
            while j < n and text[j].isspace():
                j += 1
            if not (j < n and text[j] in "}]"):
                out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def first_json_object(text: str) -> str | None:
    """Return the first balanced {...} block, ignoring braces inside strings."""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _strip_fence(text: str) -> str:
    t = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    return re.sub(r"\s*```\s*$", "", t)


def parse_model_json(text: Any) -> dict[str, Any]:
    """Turn raw model text into a dict.

    Handles markdown fences, text before/after the JSON and trailing commas.
    Raises ModelOutputError when no JSON object can be recovered.
    """
    if not isinstance(text, str) or not text.strip():
        raise ModelOutputError("The model returned an empty answer.")
    t = _strip_fence(text)
    candidates = [t]
    block = first_json_object(t)
    if block and block != t:
        candidates.append(block)
    for candidate in candidates:
        for attempt in (candidate, strip_trailing_commas(candidate)):
            try:
                value = json.loads(attempt)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    raise ModelOutputError("The model did not return a valid JSON object.")


def _as_str(v: Any) -> str:
    return v.strip() if isinstance(v, str) and v.strip() else ""


def _parse_tool_call(value: Any, warnings: list[str]) -> Any:
    if not isinstance(value, str):
        return value  # dict / list / None stay as they are
    s = _strip_fence(value)
    if not s or s.lower() == "null":
        return None
    for attempt in (s, strip_trailing_commas(s)):
        try:
            return json.loads(attempt)
        except ValueError:
            continue
    warnings.append("corrected_tool_call is not valid JSON; shown as plain text.")
    return s


def normalize_diagnosis(raw: Any) -> tuple[Diagnosis, list[str]]:
    """Validate and normalize a parsed object into the fixed schema.

    Returns (diagnosis, warnings). Raises ModelOutputError if there is nothing usable.
    """
    if not isinstance(raw, dict):
        raise ModelOutputError("The model JSON is not an object.")
    warnings: list[str] = []

    issue = _as_str(raw.get("issue"))
    root_cause = _as_str(raw.get("root_cause"))
    if not issue and not root_cause:
        raise ModelOutputError("The model JSON has neither 'issue' nor 'root_cause'.")

    failure_type = _as_str(raw.get("failure_type")).lower()
    if failure_type not in FAILURE_TYPES:
        if failure_type:
            warnings.append(f'Unknown failure_type "{failure_type}", defaulted to "{FALLBACK_TYPE}".')
        else:
            warnings.append(f'Missing failure_type, defaulted to "{FALLBACK_TYPE}".')
        failure_type = FALLBACK_TYPE

    confidence = _as_str(raw.get("confidence")).lower()
    if confidence not in CONFIDENCES:
        warnings.append(f'Invalid or missing confidence, defaulted to "{FALLBACK_CONFIDENCE}".')
        confidence = FALLBACK_CONFIDENCE

    corrected = _parse_tool_call(raw.get("corrected_tool_call"), warnings)

    steps_raw = raw.get("next_steps")
    if isinstance(steps_raw, list):
        steps = [str(s).strip() for s in steps_raw if str(s).strip()][:8]
    elif isinstance(steps_raw, str) and steps_raw.strip():
        steps = [steps_raw.strip()]
    else:
        steps = []
    if not steps:
        warnings.append("The model gave no next_steps.")
        steps = ["Re-run the agent with the improved prompt and compare the result."]

    improved_prompt = _as_str(raw.get("improved_prompt"))
    if not improved_prompt:
        warnings.append("The model gave no improved_prompt.")
    problematic_step = _as_str(raw.get("problematic_step"))
    if not problematic_step:
        warnings.append("The model did not name a problematic_step.")
    if not root_cause:
        warnings.append("The model gave no root_cause.")
    if not issue:
        warnings.append("The model gave no issue title.")

    diagnosis = Diagnosis(
        issue=issue or "Agent failure",
        failure_type=failure_type,  # type: ignore[arg-type]
        root_cause=root_cause or "The model did not provide a root cause.",
        problematic_step=problematic_step or "Not identified",
        confidence=confidence,  # type: ignore[arg-type]
        improved_prompt=improved_prompt,
        corrected_tool_call=corrected,
        next_steps=steps,
    )
    return diagnosis, warnings


def parse_diagnosis(text: Any) -> tuple[Diagnosis, list[str]]:
    """parse_model_json + normalize_diagnosis in one call."""
    return normalize_diagnosis(parse_model_json(text))
