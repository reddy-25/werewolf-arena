import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.llm.base import ChatMessage, Completion, LLMError
from app.llm.pricing import Price, estimate_cost

RETRYABLE = {408, 409, 429, 500, 502, 503, 504}


class OpenAICompatClient:
    """Any OpenAI-compatible /v1/chat/completions endpoint; in practice the LiteLLM gateway.

    Rate limits and transient errors (429, 5xx, transport) are retried with exponential backoff and jitter, honouring
    Retry-After. Cost comes from the gateway's `x-litellm-response-cost` header when present, else from the price table.
    """

    provider = "litellm"

    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str | None, prices: dict[str, Price], *,
                 max_retries: int = 3, backoff_s: float = 1.0,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._prices = prices
        self._max_retries = max_retries
        self._backoff_s = backoff_s
        self._sleep = sleep

    async def complete(
        self,
        model: str,
        messages: list[ChatMessage],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.7,
        seed: int | None = None,
        max_tokens: int = 400,
    ) -> Completion:
        body: dict[str, Any] = {
            "model": model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if seed is not None:
            body["seed"] = seed
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "action", "schema": json_schema},
            }
        started = time.perf_counter()
        resp = await self._post(body)
        latency_ms = (time.perf_counter() - started) * 1000
        data = resp.json()
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        header_cost = resp.headers.get("x-litellm-response-cost")
        cost = float(header_cost) if header_cost else estimate_cost(model, prompt_tokens, completion_tokens, self._prices)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as exc:
            raise LLMError(f"gateway response without a message: {str(data)[:300]}") from exc
        return Completion(text, model, self.provider, prompt_tokens, completion_tokens, latency_ms, cost)

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        url = f"{self._base_url}/v1/chat/completions"
        for attempt in range(self._max_retries + 1):
            last = attempt == self._max_retries
            try:
                resp = await self._http.post(url, json=body, headers=self._headers)
            except httpx.HTTPError as exc:
                if last:
                    raise LLMError(f"gateway transport error: {exc!r}") from exc
                await self._sleep(self._delay(attempt, None))
                continue
            if resp.status_code == 200:
                return resp
            if resp.status_code not in RETRYABLE or last:
                raise LLMError(f"gateway returned {resp.status_code}: {resp.text[:300]}")
            await self._sleep(self._delay(attempt, resp.headers.get("retry-after")))
        raise AssertionError("unreachable")

    def _delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), 60.0)
            except ValueError:
                pass
        return float(self._backoff_s * 2**attempt * (0.5 + random.random() / 2))
