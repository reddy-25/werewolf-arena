import asyncio
from collections.abc import Mapping
from typing import Any

from opentelemetry.trace import Tracer

from app.llm.base import ChatMessage, Completion, LLMClient, LLMError
from app.llm.catalog import ModelInfo

OLLAMA_PREFIX = "ollama/"
FAKE_PREFIX = "fake/"


class ModelRouter:
    """One adapter for every model.

    - `ollama/<name>` goes to the host's Ollama.
    - `fake/<name>` goes to the in-process fake provider (tests, dry runs), when enabled.
    - Anything else goes to the LiteLLM gateway. If a gateway catalog is configured, only its model names are accepted,
      and a model's `max_parallel` caps how many of its calls run at once.
    """

    def __init__(self, tracer: Tracer, ollama: LLMClient | None, gateway: LLMClient | None, *,
                 fake: LLMClient | None = None, catalog: Mapping[str, ModelInfo] | None = None) -> None:
        self._tracer = tracer
        self._ollama = ollama
        self._gateway = gateway
        self._fake = fake
        self._catalog = dict(catalog or {})
        self._limits = {name: asyncio.Semaphore(info.max_parallel)
                        for name, info in self._catalog.items() if info.max_parallel}

    def _route(self, model: str) -> tuple[LLMClient | None, str]:
        if model.startswith(OLLAMA_PREFIX):
            return self._ollama, model.removeprefix(OLLAMA_PREFIX)
        if model.startswith(FAKE_PREFIX):
            return self._fake, model
        if self._catalog and model not in self._catalog:
            return None, model
        return self._gateway, model

    def supports(self, model: str) -> bool:
        return self._route(model)[0] is not None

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
        client, name = self._route(model)
        if client is None:
            raise LLMError(f"no provider configured for model '{model}'")
        limit = self._limits.get(model)
        with self._tracer.start_as_current_span("model_call", attributes={"llm.model": model}) as span:
            if limit is not None:
                async with limit:
                    result = await client.complete(name, messages, json_schema=json_schema, temperature=temperature,
                                                   seed=seed, max_tokens=max_tokens)
            else:
                result = await client.complete(name, messages, json_schema=json_schema, temperature=temperature,
                                               seed=seed, max_tokens=max_tokens)
            span.set_attribute("llm.prompt_tokens", result.prompt_tokens)
            span.set_attribute("llm.completion_tokens", result.completion_tokens)
            span.set_attribute("llm.latency_ms", result.latency_ms)
            span.set_attribute("llm.cost_usd", result.cost_usd)
            return result
