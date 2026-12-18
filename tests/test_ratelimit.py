"""Rate limiter: in-memory fallback, Redis path (stubbed, no network), daily cap, Redis failure."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from autopsy import ratelimit


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"  # anyio ships with starlette, so no extra test dependency is needed


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ("UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN",
                 "DAILY_REQUEST_CAP", "RATE_LIMIT_PER_MIN"):
        monkeypatch.delenv(name, raising=False)
    ratelimit.HITS.clear()


class FakeRedis:
    """Counts INCR calls per key, like Redis would."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.calls = 0

    async def pipeline(self, url: str, token: str, commands: list[list[Any]], transport: Any = None) -> list[Any]:
        self.calls += 1
        out: list[Any] = []
        for cmd in commands:
            if cmd[0] == "INCR":
                self.counts[cmd[1]] = self.counts.get(cmd[1], 0) + 1
                out.append(self.counts[cmd[1]])
            else:
                out.append(1)
        return out


def _use_redis(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io/")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "test-token")
    monkeypatch.setattr(ratelimit, "_pipeline", fake.pipeline)
    return fake


@pytest.mark.anyio
async def test_memory_fallback_limits_per_ip(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    results = [await ratelimit.check("1.1.1.1") for _ in range(3)]
    assert results == [None, None, ratelimit.IP_LIMIT_MESSAGE]
    assert await ratelimit.check("2.2.2.2") is None


@pytest.mark.anyio
async def test_redis_limits_per_ip(monkeypatch):
    fake = _use_redis(monkeypatch)
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "2")
    results = [await ratelimit.check("1.1.1.1") for _ in range(3)]
    assert results == [None, None, ratelimit.IP_LIMIT_MESSAGE]
    assert fake.calls == 3 and not ratelimit.HITS  # shared counter used, memory untouched


@pytest.mark.anyio
async def test_vercel_kv_variable_names_are_accepted(monkeypatch):
    monkeypatch.setenv("KV_REST_API_URL", "https://example.upstash.io")
    monkeypatch.setenv("KV_REST_API_TOKEN", "t")
    assert ratelimit.redis_settings() == ("https://example.upstash.io", "t")


@pytest.mark.anyio
async def test_daily_cap_blocks_all_callers_and_only_counts_allowed_requests(monkeypatch):
    fake = _use_redis(monkeypatch)
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "100")
    monkeypatch.setenv("DAILY_REQUEST_CAP", "2")
    results = [await ratelimit.check(ip) for ip in ("1.1.1.1", "2.2.2.2", "3.3.3.3")]
    assert results == [None, None, ratelimit.DAILY_LIMIT_MESSAGE]

    # A request blocked by the per-IP limit must not use up the daily budget.
    fake.counts.clear()
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "1")
    monkeypatch.setenv("DAILY_REQUEST_CAP", "5")
    await ratelimit.check("9.9.9.9")
    await ratelimit.check("9.9.9.9")
    day_total = sum(v for k, v in fake.counts.items() if ":day:" in k)
    assert day_total == 1


@pytest.mark.anyio
async def test_redis_failure_falls_back_to_memory(monkeypatch):
    async def boom(*_a: Any, **_k: Any) -> list[Any]:
        raise httpx.ConnectError("down")

    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "t")
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "1")
    monkeypatch.setattr(ratelimit, "_pipeline", boom)
    assert await ratelimit.check("1.1.1.1") is None
    assert await ratelimit.check("1.1.1.1") == ratelimit.IP_LIMIT_MESSAGE


@pytest.mark.anyio
async def test_pipeline_request_shape_and_error_handling():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=[{"result": 3}, {"result": 1}])

    out = await ratelimit._pipeline("https://x.upstash.io", "tok", [["INCR", "k"], ["EXPIRE", "k", 60, "NX"]],
                                    transport=httpx.MockTransport(handler))
    assert out == [3, 1]
    assert seen["url"] == "https://x.upstash.io/pipeline" and seen["auth"] == "Bearer tok"
    assert seen["body"] == [["INCR", "k"], ["EXPIRE", "k", 60, "NX"]]

    bad = httpx.MockTransport(lambda r: httpx.Response(200, json=[{"error": "WRONGTYPE"}]))
    with pytest.raises(ValueError):
        await ratelimit._pipeline("https://x.upstash.io", "tok", [["INCR", "k"]], transport=bad)
