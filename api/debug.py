"""Agent Autopsy backend: POST /api/debug (FastAPI, runs as a Vercel Python function).

Env vars (see .env.example; keys stay on the server, never in the browser or the repo):
  LLM_PROVIDER         openai (default) | anthropic
  OPENAI_API_KEY, OPENAI_MODEL            required when LLM_PROVIDER=openai
  ANTHROPIC_API_KEY, ANTHROPIC_MODEL      required key when LLM_PROVIDER=anthropic
  ALLOWED_ORIGINS      (optional, comma separated, e.g. https://arokianisha.github.io)
  RATE_LIMIT_PER_MIN   (optional, default 10 requests per IP per minute)
  SERVE_STATIC=1       (local dev only) also serve index.html, app.js, styles.css
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # make `autopsy` importable on Vercel and with `uvicorn api.debug:app`
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request, Response  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from autopsy import providers, service  # noqa: E402
from autopsy.models import MAX_FIELD_CHARS, DebugRequest, DebugResponse  # noqa: E402

app = FastAPI(title="Agent Autopsy API", docs_url=None, redoc_url=None, openapi_url=None)

RATE_WINDOW_S = 60.0
HITS: dict[str, list[float]] = {}  # best effort, in memory (resets on cold start)


def rate_limited(ip: str) -> bool:
    limit = int(os.environ.get("RATE_LIMIT_PER_MIN") or 10)
    now = time.monotonic()
    recent = [t for t in HITS.get(ip, []) if now - t < RATE_WINDOW_S]
    recent.append(now)
    HITS[ip] = recent
    if len(HITS) > 5000:
        HITS.clear()
    return len(recent) > limit


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


@app.middleware("http")
async def cors(request: Request, call_next):
    response = Response(status_code=204) if request.method == "OPTIONS" else await call_next(request)
    allowed = [o.strip().rstrip("/").lower() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    origin = request.headers.get("origin", "").rstrip("/")
    if not allowed:
        response.headers["Access-Control-Allow-Origin"] = "*"
    elif origin.lower() in allowed:
        response.headers["Access-Control-Allow-Origin"] = origin.lower()
        response.headers["Vary"] = "Origin"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@app.exception_handler(service.ApiError)
async def _api_error(_: Request, exc: service.ApiError):
    return _error(exc.status, exc.message)


@app.exception_handler(StarletteHTTPException)
async def _http_error(_: Request, exc: StarletteHTTPException):
    if exc.status_code == 405:
        return _error(405, "Use POST /api/debug")
    return _error(exc.status_code, str(exc.detail))


@app.exception_handler(RequestValidationError)
async def _validation_error(_: Request, exc: RequestValidationError):
    err = exc.errors()[0]
    kind = err.get("type", "")
    field = str(err["loc"][-1]) if err.get("loc") else ""
    if kind == "json_invalid":
        return _error(400, "Request body must be valid JSON.")
    if kind in ("missing", "model_attributes_type", "dict_type") and len(err.get("loc", ())) <= 1:
        return _error(400, "Request body must be a JSON object.")
    if kind == "string_too_long":
        return _error(413, f'Field "{field}" is too long (max {MAX_FIELD_CHARS} characters).')
    if kind == "string_type":
        return _error(400, f'Field "{field}" must be a string.')
    message = str(err.get("msg", "Invalid request.")).removeprefix("Value error, ")
    return _error(413 if "too large" in message else 400, message)


@app.exception_handler(Exception)
async def _unexpected(_: Request, __: Exception):
    return _error(500, "Unexpected server error.")


async def debug(body: DebugRequest, request: Request) -> DebugResponse:
    providers.load_config()  # raises ConfigError (500) naming the missing variable
    ip = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip() or (request.client.host if request.client else "unknown")
    if rate_limited(ip):
        raise service.ApiError(429, "Too many requests. Please wait a minute and try again.")
    # Looked up at call time so tests (and a future swap) can replace service.call_llm.
    return await service.run_debug(body, call_model=service.call_llm)


# Vercel may pass the full path (/api/debug) or only the part after the function name; accept both.
for _path in ("/api/debug", "/debug", "/"):
    app.add_api_route(_path, debug, methods=["POST"], response_model=DebugResponse, include_in_schema=False)

if os.environ.get("SERVE_STATIC") == "1":  # local development only
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=str(ROOT), html=True), name="static")
