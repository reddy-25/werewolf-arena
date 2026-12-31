import json

import httpx
import pytest
from opentelemetry.trace import NoOpTracer

from app.llm.base import ChatMessage, LLMError
from app.llm.catalog import load_catalog
from app.llm.fake import FakeClient
from app.llm.openai_compat import OpenAICompatClient
from app.llm.router import ModelRouter

MESSAGES = [ChatMessage("user", "vote")]
SCHEMA = {"type": "object", "properties": {"type": {"const": "vote"}, "target": {"enum": ["Ada", None]}}}


def _ok(content: str = '{"type": "vote", "target": "Ada"}', headers: dict[str, str] | None = None) -> httpx.Response:
    body = {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}
    return httpx.Response(200, json=body, headers=headers or {})


def _client(handler, catalog_prices=None):
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    catalog = load_catalog("infra/litellm.yaml")
    prices = catalog_prices or {n: i.price for n, i in catalog.items() if i.price}
    return OpenAICompatClient(http, "http://gateway", "sk-test", prices, max_retries=2, sleep=sleep), sleeps


async def test_gateway_retries_rate_limits_honours_retry_after_and_prices_from_the_catalog():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer sk-test"
        return httpx.Response(429, headers={"retry-after": "3"}) if len(seen) == 1 else _ok()

    client, sleeps = _client(handler)
    result = await client.complete("claude-haiku", MESSAGES, json_schema=SCHEMA, seed=7)
    assert sleeps == [3.0] and len(seen) == 2
    assert seen[0]["response_format"]["json_schema"]["schema"] == SCHEMA and seen[0]["seed"] == 7
    assert result.cost_usd == pytest.approx((1000 * 1.0 + 100 * 5.0) / 1_000_000)  # model_info prices


async def test_gateway_reported_cost_wins_and_client_errors_are_not_retried():
    client, _ = _client(lambda r: _ok(headers={"x-litellm-response-cost": "0.042"}))
    assert (await client.complete("gpt-4o-mini", MESSAGES)).cost_usd == 0.042

    calls = 0

    def bad(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad model"})

    client, sleeps = _client(bad)
    with pytest.raises(LLMError, match="400"):
        await client.complete("gpt-4o-mini", MESSAGES)
    assert calls == 1 and sleeps == []


async def test_router_accepts_only_catalog_models_on_the_gateway_and_routes_fake_models():
    catalog = load_catalog("infra/litellm.yaml")
    assert {"claude-haiku", "gpt-4o-mini", "qwen3-4b"} <= set(catalog)
    router = ModelRouter(NoOpTracer(), ollama=None, gateway=FakeClient(), fake=FakeClient(), catalog=catalog)
    assert router.supports("claude-haiku") and not router.supports("claude-opus-typo")
    assert router.supports("fake/x") and not router.supports("ollama/qwen3:4b")
    reply = await router.complete("fake/x", MESSAGES, json_schema=SCHEMA)
    assert json.loads(reply.text) == {"type": "vote", "target": "Ada"} and reply.cost_usd > 0
