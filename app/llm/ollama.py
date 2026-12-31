import time
from typing import Any

import httpx

from app.llm.base import ChatMessage, Completion, LLMError


class OllamaClient:
    """Talks to Ollama's native /api/chat, which supports JSON-schema constrained output and a seed."""

    provider = "ollama"

    def __init__(self, http: httpx.AsyncClient, base_url: str, num_ctx: int = 8192, keep_alive: str = "10m") -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._num_ctx = num_ctx
        self._keep_alive = keep_alive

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
        options: dict[str, Any] = {"temperature": temperature, "num_ctx": self._num_ctx, "num_predict": max_tokens}
        if seed is not None:
            options["seed"] = seed
        body: dict[str, Any] = {
            "model": model,
            "messages": [m.to_dict() for m in messages],
            "stream": False,
            "options": options,
            "keep_alive": self._keep_alive,
        }
        if model.startswith("qwen3"):
            body["think"] = False  # qwen3 reasons at length by default; the game needs short structured replies
        if json_schema is not None:
            body["format"] = json_schema
        started = time.perf_counter()
        try:
            resp = await self._http.post(f"{self._base_url}/api/chat", json=body)
        except httpx.HTTPError as exc:
            raise LLMError(f"ollama transport error: {exc!r}") from exc
        latency_ms = (time.perf_counter() - started) * 1000
        if resp.status_code != 200:
            raise LLMError(f"ollama returned {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        message = data.get("message", {})
        # Some models (qwen3-vl with think=false) put the whole reply in "thinking" and leave "content" empty.
        text = message.get("content") or message.get("thinking") or ""
        return Completion(
            text=text,
            model=model,
            provider=self.provider,
            prompt_tokens=int(data.get("prompt_eval_count", 0)),
            completion_tokens=int(data.get("eval_count", 0)),
            latency_ms=latency_ms,
            cost_usd=0.0,
        )
