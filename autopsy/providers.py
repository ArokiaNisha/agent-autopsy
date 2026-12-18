"""LLM provider layer: OpenAI (Chat Completions shape) or Anthropic (Messages API).

Selected with LLM_PROVIDER (default "openai"). Keys are read from the server environment only.

  openai:     OPENAI_API_KEY, OPENAI_MODEL (both required), OPENAI_BASE_URL (optional)
  anthropic:  ANTHROPIC_API_KEY (required), ANTHROPIC_MODEL (default claude-haiku-5-5),
              ANTHROPIC_BASE_URL (optional)
  both:       LLM_MAX_TOKENS (default 8000), LLM_TEMPERATURE (unset = not sent, which is what
              reasoning models require; set e.g. 0.2 for models that accept it)

OPENAI_BASE_URL works with any OpenAI-compatible server, which is also how the tests use a local stub.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

OPENAI_DEFAULT_BASE = "https://api.openai.com/v1"
ANTHROPIC_DEFAULT_BASE = "https://api.anthropic.com/v1"
ANTHROPIC_DEFAULT_MODEL = "claude-haiku-5-5"
ANTHROPIC_VERSION = "2023-06-01"
PROVIDERS = ("openai", "anthropic")


class ApiError(Exception):
    """An error that should be returned to the browser as {"error": message}."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class ConfigError(ApiError):
    """The server is missing configuration (a 500, never the caller's fault)."""

    def __init__(self, message: str):
        super().__init__(500, f"Server is not configured: {message}")


class UpstreamError(Exception):
    def __init__(self, status: int, detail: str = "", provider: str = "openai"):
        super().__init__(f"upstream {status}")
        self.status = status
        self.detail = detail
        self.provider = provider


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    api_key: str
    model: str
    base_url: str
    max_tokens: int
    temperature: float | None


def load_config(env: dict[str, str] | None = None) -> LLMConfig:
    """Read and validate configuration. Raises ConfigError naming the missing variable."""
    e = os.environ if env is None else env
    provider = (e.get("LLM_PROVIDER") or "openai").strip().lower()
    if provider not in PROVIDERS:
        raise ConfigError(f'LLM_PROVIDER must be "openai" or "anthropic" (got "{provider}").')

    if provider == "openai":
        key, model = e.get("OPENAI_API_KEY", "").strip(), e.get("OPENAI_MODEL", "").strip()
        if not key:
            raise ConfigError("OPENAI_API_KEY is missing.")
        if not model:
            raise ConfigError("OPENAI_MODEL is missing.")
        base = (e.get("OPENAI_BASE_URL") or OPENAI_DEFAULT_BASE).strip()
    else:
        key = e.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            raise ConfigError("ANTHROPIC_API_KEY is missing.")
        model = (e.get("ANTHROPIC_MODEL") or ANTHROPIC_DEFAULT_MODEL).strip()
        base = (e.get("ANTHROPIC_BASE_URL") or ANTHROPIC_DEFAULT_BASE).strip()

    try:
        max_tokens = int(e.get("LLM_MAX_TOKENS") or 8000)
    except ValueError as err:
        raise ConfigError("LLM_MAX_TOKENS must be a whole number.") from err
    raw_temp = (e.get("LLM_TEMPERATURE") or "").strip().lower()
    try:
        temperature = None if raw_temp in ("", "off", "none") else float(raw_temp)
    except ValueError as err:
        raise ConfigError("LLM_TEMPERATURE must be a number (or empty to omit it).") from err
    return LLMConfig(provider, key, model, base.rstrip("/"), max_tokens, temperature)


def build_request(cfg: LLMConfig, messages: list[dict[str, str]]) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Return (url, headers, json_body) for the chosen provider."""
    if cfg.provider == "openai":
        body: dict[str, Any] = {"model": cfg.model, "messages": messages, "max_completion_tokens": cfg.max_tokens}
        if cfg.temperature is not None:
            body["temperature"] = cfg.temperature
        return (
            f"{cfg.base_url}/chat/completions",
            {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
            body,
        )
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    chat = [m for m in messages if m["role"] != "system"]
    body = {"model": cfg.model, "max_tokens": cfg.max_tokens, "messages": chat}
    if system:
        body["system"] = system
    if cfg.temperature is not None:
        body["temperature"] = cfg.temperature
    return (
        f"{cfg.base_url}/messages",
        {"x-api-key": cfg.api_key, "anthropic-version": ANTHROPIC_VERSION, "Content-Type": "application/json"},
        body,
    )


def extract_content(cfg: LLMConfig, data: Any) -> Any:
    """Pull the assistant text out of a provider response. Returns None if the shape is unexpected."""
    try:
        if cfg.provider == "openai":
            return data["choices"][0]["message"]["content"]
        parts = [b["text"] for b in data["content"] if isinstance(b, dict) and b.get("type") == "text"]
        return "".join(parts) if parts else None
    except (KeyError, IndexError, TypeError):
        return None


async def call_llm(messages: list[dict[str, str]], timeout_s: float) -> tuple[Any, str]:
    """One request to the configured provider. Returns (content, model_name)."""
    cfg = load_config()
    url, headers, body = build_request(cfg, messages)
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(url, headers=headers, json=body)
    except httpx.TimeoutException as e:
        raise ApiError(504, "The model API timed out. Try again.") from e
    except httpx.HTTPError as e:
        raise ApiError(502, "Could not reach the model API. Try again.") from e

    if resp.status_code != 200:
        detail = ""
        try:
            j = resp.json()
            if isinstance(j, dict):
                err = j.get("error")
                detail = (err.get("message") if isinstance(err, dict) else err) or j.get("message") or ""
        except ValueError:
            pass
        raise UpstreamError(resp.status_code, str(detail), cfg.provider)

    try:
        data = resp.json()
    except ValueError:
        return None, cfg.model  # unusable answer; the caller retries once
    model = str(data.get("model") or cfg.model) if isinstance(data, dict) else cfg.model
    return extract_content(cfg, data), model


def upstream_message(e: UpstreamError) -> str:
    name = "Anthropic" if e.provider == "anthropic" else "OpenAI"
    key = "ANTHROPIC_API_KEY" if e.provider == "anthropic" else "OPENAI_API_KEY"
    d = f" {e.detail}".rstrip() if e.detail else ""
    known = {
        400: f"{name} rejected the request (400).{d}",
        401: f"{name} rejected the API key (401). Check {key}.",
        402: f"{name} says the account needs billing or credit (402).{d}",
        403: f"{name} denied access (403). Check the key's permissions and the model name.",
        404: f"{name} endpoint or model not found (404). Check the model name and base URL.",
        429: f"{name} rate limit or quota reached (429). Try again shortly.{d}",
    }
    if e.status in known:
        return known[e.status]
    if e.status >= 500:
        return f"The {name} API is busy or down ({e.status}). Wait a few seconds and try again."
    return f"{name} API error ({e.status}).{d}"
