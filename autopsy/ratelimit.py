"""Rate limiting for POST /api/debug.

Two layers, both optional and both off the model's critical path:

* Per-IP limit (RATE_LIMIT_PER_MIN, default 10).
* Global daily cap on allowed requests (DAILY_REQUEST_CAP, unset = no cap). Needs Redis.

When Upstash Redis is configured (UPSTASH_REDIS_REST_URL + UPSTASH_REDIS_REST_TOKEN, or the
KV_REST_API_URL + KV_REST_API_TOKEN pair that Vercel's Upstash integration creates), counters are
shared by every serverless instance and survive cold starts. Without Redis, or if Redis is
unreachable, the per-IP limit falls back to a best-effort in-memory counter (resets on cold start)
and the daily cap is not enforced.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx

WINDOW_S = 60
HITS: dict[str, list[float]] = {}  # in-memory fallback state
REDIS_TIMEOUT_S = 2.0

IP_LIMIT_MESSAGE = "Too many requests. Please wait a minute and try again."
DAILY_LIMIT_MESSAGE = "The public demo has reached its daily limit. Please try again tomorrow."


def _env_int(name: str, default: int | None) -> int | None:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def redis_settings() -> tuple[str, str] | None:
    url = os.environ.get("UPSTASH_REDIS_REST_URL") or os.environ.get("KV_REST_API_URL") or ""
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or os.environ.get("KV_REST_API_TOKEN") or ""
    url, token = url.strip().rstrip("/"), token.strip()
    return (url, token) if url and token else None


def memory_limited(ip: str, limit: int) -> bool:
    now = time.monotonic()
    recent = [t for t in HITS.get(ip, []) if now - t < WINDOW_S]
    recent.append(now)
    HITS[ip] = recent
    if len(HITS) > 5000:
        HITS.clear()
    return len(recent) > limit


async def _pipeline(
    url: str, token: str, commands: list[list[Any]], transport: httpx.AsyncBaseTransport | None = None
) -> list[Any]:
    """Run Redis commands through the Upstash REST pipeline endpoint. Returns one result per command."""
    async with httpx.AsyncClient(timeout=REDIS_TIMEOUT_S, transport=transport) as client:
        resp = await client.post(f"{url}/pipeline", headers={"Authorization": f"Bearer {token}"}, json=commands)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list) or len(data) != len(commands):
        raise ValueError("unexpected Redis response")
    results: list[Any] = []
    for item in data:
        if not isinstance(item, dict) or "error" in item:
            raise ValueError("Redis command failed")
        results.append(item.get("result"))
    return results


async def _count(url: str, token: str, key: str, ttl_s: int) -> int:
    """Increment a counter and make sure it expires (EXPIRE NX only sets a TTL when none exists)."""
    res = await _pipeline(url, token, [["INCR", key], ["EXPIRE", key, ttl_s, "NX"]])
    return int(res[0])


async def check(ip: str) -> str | None:
    """Return None if the request may proceed, otherwise the message for a 429 response."""
    ip_limit = _env_int("RATE_LIMIT_PER_MIN", 10) or 10
    daily_cap = _env_int("DAILY_REQUEST_CAP", None)
    redis = redis_settings()
    if redis is None:
        return IP_LIMIT_MESSAGE if memory_limited(ip, ip_limit) else None

    url, token = redis
    try:
        minute = int(time.time() // WINDOW_S)
        if await _count(url, token, f"agent-autopsy:ip:{ip}:{minute}", WINDOW_S * 2) > ip_limit:
            return IP_LIMIT_MESSAGE
        if daily_cap:  # only requests that passed the per-IP check use up the daily budget
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if await _count(url, token, f"agent-autopsy:day:{day}", 60 * 60 * 48) > daily_cap:
                return DAILY_LIMIT_MESSAGE
        return None
    except (httpx.HTTPError, ValueError):
        # Redis is down or misconfigured: keep a basic per-IP limit instead of failing the request.
        return IP_LIMIT_MESSAGE if memory_limited(ip, ip_limit) else None
