"""The debug flow: redact -> call the LLM provider -> parse + validate (one retry) -> verify tool call."""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable

from .providers import ApiError, ConfigError, UpstreamError, call_llm, upstream_message  # noqa: F401
from .models import DebugRequest, DebugResponse, RedactionSummary
from .prompt import SYSTEM_PROMPT, build_user_message
from .redact import redact_fields
from .schema_check import verify_tool_call
from .validate import ModelOutputError, parse_diagnosis

TOTAL_BUDGET_S = 55.0  # Vercel maxDuration is 60 s
MIN_RETRY_BUDGET_S = 15.0  # do not start a retry with less time than this


# call_model(messages, timeout_s) -> (content, model_name). Tests replace this.
CallModel = Callable[[list[dict[str, str]], float], Awaitable[tuple[Any, str]]]


async def run_debug(req: DebugRequest, call_model: CallModel | None = None) -> DebugResponse:
    call = call_model or call_llm
    clean, redaction = redact_fields(req.fields_dict())  # secrets never reach the model
    base = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_message(clean)},
    ]
    messages = base
    started = time.monotonic()
    last_reason = ""

    # At most 2 attempts: the first call, plus ONE retry if the answer is not usable JSON.
    for attempt in (1, 2):
        remaining = TOTAL_BUDGET_S - (time.monotonic() - started)
        if attempt == 2 and remaining < MIN_RETRY_BUDGET_S:
            break
        try:
            content, model = await call(messages, max(remaining, 1.0))
        except UpstreamError as e:
            raise ApiError(502, upstream_message(e)) from e

        try:
            diagnosis, warnings = parse_diagnosis(content)
        except ModelOutputError as e:
            last_reason = str(e)
            messages = list(base)
            if isinstance(content, str) and content.strip():
                messages.append({"role": "assistant", "content": content[:3000]})
            messages.append(
                {
                    "role": "user",
                    "content": f"Your previous reply could not be used ({e}). Reply again with ONLY the single "
                    "JSON object described in your instructions: no markdown, no commentary.",
                }
            )
            continue

        return DebugResponse(
            diagnosis=diagnosis,
            warnings=warnings,
            verification=verify_tool_call(req.tool_schema, diagnosis.corrected_tool_call),  # original schema, not redacted
            redaction=RedactionSummary(**redaction),
            attempts=attempt,
            model=model,
        )

    raise ApiError(
        502,
        f"The model did not return a usable diagnosis after a retry ({last_reason or 'no time left'}). Please try again.",
    )
