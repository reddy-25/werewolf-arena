from typing import Any

from opentelemetry.trace import Tracer

from app.llm.base import ChatMessage, Completion, LLMClient, LLMError

OLLAMA_PREFIX = "ollama/"


class ModelRouter:
    """One adapter for every model: `ollama/<name>` goes to the host's Ollama, anything else to the LiteLLM gateway."""

    def __init__(self, tracer: Tracer, ollama: LLMClient | None, gateway: LLMClient | None) -> None:
        self._tracer = tracer
        self._ollama = ollama
        self._gateway = gateway

    def supports(self, model: str) -> bool:
        return (self._ollama if model.startswith(OLLAMA_PREFIX) else self._gateway) is not None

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
        if model.startswith(OLLAMA_PREFIX):
            client, name = self._ollama, model.removeprefix(OLLAMA_PREFIX)
        else:
            client, name = self._gateway, model
        if client is None:
            raise LLMError(f"no provider configured for model '{model}'")
        with self._tracer.start_as_current_span("model_call", attributes={"llm.model": model}) as span:
            result = await client.complete(name, messages, json_schema=json_schema, temperature=temperature,
                                           seed=seed, max_tokens=max_tokens)
            span.set_attribute("llm.prompt_tokens", result.prompt_tokens)
            span.set_attribute("llm.completion_tokens", result.completion_tokens)
            span.set_attribute("llm.latency_ms", result.latency_ms)
            return result
