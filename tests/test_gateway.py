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
CATALOG = load_catalog("infra/models.yaml")


def _ok(content: str = '{"type": "vote", "target": "Ada"}', headers: dict[str, str] | None = None) -> httpx.Response:
    body = {"model": "llama-3.3-70b", "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}
    return httpx.Response(200, json=body, headers=headers or {})


def _client(handler):
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatClient(http, "http://gateway/v1", "sk-test", CATALOG, max_retries=2, sleep=sleep), sleeps


async def test_retries_rate_limits_sends_model_params_prices_from_catalog_and_records_the_serving_provider():
    seen: list[httpx.Request] = []
    cf = {"x-litellm-model-name": "openai/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
          "x-litellm-model-api-base": "https://api.cloudflare.com/client/v4/accounts/x/ai/v1"}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(429, headers={"retry-after": "3"}) if len(seen) == 1 else _ok(headers=cf)

    client, sleeps = _client(handler)
    result = await client.complete("llama-3.3-70b", MESSAGES, json_schema=SCHEMA, seed=7)
    body = json.loads(seen[0].content)
    assert sleeps == [3.0] and len(seen) == 2
    assert str(seen[0].url) == "http://gateway/v1/chat/completions" and seen[0].headers["authorization"] == "Bearer sk-test"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA and body["seed"] == 7
    assert result.cost_usd == pytest.approx((1000 * 0.29 + 100 * 2.25) / 1_000_000)  # no header cost: catalog price
    assert (result.provider, result.upstream) == ("cloudflare", cf["x-litellm-model-name"])

    groq = {"x-litellm-response-cost": "0.042", "x-litellm-model-name": "groq/openai/gpt-oss-20b"}
    client, _ = _client(lambda r: (seen.append(r), _ok(headers=groq))[1])
    result = await client.complete("gpt-oss-20b", MESSAGES)
    assert json.loads(seen[-1].content)["reasoning_effort"] == "low"  # per-model params from the catalog
    assert (result.cost_usd, result.provider, result.upstream) == (0.042, "groq", "groq/openai/gpt-oss-20b")


async def test_client_errors_are_not_retried():
    calls = 0

    def bad(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": "bad model"})

    client, sleeps = _client(bad)
    with pytest.raises(LLMError, match="400"):
        await client.complete("gpt-oss-20b", MESSAGES)
    assert calls == 1 and sleeps == []


async def test_router_accepts_only_catalog_models_on_the_gateway_and_routes_fake_models():
    assert {"local-qwen3-4b", "gpt-oss-20b", "llama-3.3-70b", "mistral-small-3.1"} <= set(CATALOG)
    router = ModelRouter(NoOpTracer(), gateway=FakeClient(), fake=FakeClient(), catalog=CATALOG)
    assert router.supports("gpt-oss-20b") and not router.supports("gpt-oss-20b-typo")
    assert router.supports("fake/x") and not router.supports("ollama/qwen3:4b")
    reply = await router.complete("fake/x", MESSAGES, json_schema=SCHEMA)
    assert json.loads(reply.text) == {"type": "vote", "target": "Ada"} and reply.cost_usd > 0
