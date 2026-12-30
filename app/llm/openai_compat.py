import time
from typing import Any

import httpx

from app.llm.base import ChatMessage, Completion, LLMError
from app.llm.pricing import Price, estimate_cost


class OpenAICompatClient:
    """Any OpenAI-compatible /v1/chat/completions endpoint; in practice the LiteLLM gateway."""

    provider = "litellm"

    def __init__(self, http: httpx.AsyncClient, base_url: str, api_key: str | None, prices: dict[str, Price]) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._prices = prices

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
        try:
            resp = await self._http.post(f"{self._base_url}/v1/chat/completions", json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise LLMError(f"gateway transport error: {exc!r}") from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if resp.status_code != 200:
            raise LLMError(f"gateway returned {resp.status_code}: {resp.text[:300]}")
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
