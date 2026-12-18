"""Pydantic models: the request, the diagnosis schema and the response."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

MAX_FIELD_CHARS = 8000
MAX_TOTAL_CHARS = 30000

FailureType = Literal["prompt", "tool_call", "json_format", "missing_context", "model_output", "workflow"]
Confidence = Literal["high", "medium", "low"]
FAILURE_TYPES: tuple[str, ...] = FailureType.__args__  # type: ignore[attr-defined]
CONFIDENCES: tuple[str, ...] = Confidence.__args__  # type: ignore[attr-defined]


class DebugRequest(BaseModel):
    """JSON body from the frontend. Field names are camelCase on the wire (systemPrompt, toolCall, ...)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, protected_namespaces=(), extra="ignore")

    objective: str = Field("", max_length=MAX_FIELD_CHARS)
    system_prompt: str = Field("", max_length=MAX_FIELD_CHARS)
    model_response: str = Field("", max_length=MAX_FIELD_CHARS)
    tool_call: str = Field("", max_length=MAX_FIELD_CHARS)
    tool_schema: str = Field("", max_length=MAX_FIELD_CHARS)
    tool_output: str = Field("", max_length=MAX_FIELD_CHARS)
    error_message: str = Field("", max_length=MAX_FIELD_CHARS)
    expected_output: str = Field("", max_length=MAX_FIELD_CHARS)
    notes: str = Field("", max_length=MAX_FIELD_CHARS)

    @field_validator("*", mode="before")
    @classmethod
    def _none_is_empty(cls, v: Any) -> Any:
        return "" if v is None else v

    @model_validator(mode="after")
    def _check_required(self) -> "DebugRequest":
        if sum(len(v) for v in self.fields_dict().values()) > MAX_TOTAL_CHARS:
            raise ValueError("Input is too large.")
        if not self.objective.strip():
            raise ValueError("Please provide the user objective.")
        evidence = (self.model_response, self.tool_call, self.tool_output, self.error_message)
        if not any(s.strip() for s in evidence):
            raise ValueError("Provide at least one of: model response, tool call, tool output, or error message.")
        return self

    def fields_dict(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in type(self).model_fields}


class Diagnosis(BaseModel):
    """The fixed schema the UI, the copy buttons and the evals rely on."""

    issue: str
    failure_type: FailureType
    root_cause: str
    problematic_step: str
    confidence: Confidence
    improved_prompt: str
    corrected_tool_call: dict[str, Any] | list[Any] | str | None = None
    next_steps: list[str]


class Verification(BaseModel):
    status: Literal["skipped", "schema_invalid", "no_tool_call", "pass", "fail"]
    errors: list[str] = []
    ignoredKeywords: list[str] = []
    checked: str | None = None


class RedactionSummary(BaseModel):
    applied: bool
    total: int
    counts: dict[str, int]


class DebugResponse(BaseModel):
    diagnosis: Diagnosis
    warnings: list[str]
    verification: Verification
    redaction: RedactionSummary
    attempts: int
    model: str
