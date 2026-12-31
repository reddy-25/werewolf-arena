"""A deterministic in-process provider for tests and dry runs: model ids `fake/<name>`.

It answers every request with a legal action read off the request's JSON schema (first legal target, a short canned
speech), reports token counts from the prompt size, and charges a configurable price, so tournaments, the cost report
and cost caps can be exercised end to end without a model or an API key.
"""

import json
import time
from typing import Any

from app.llm.base import ChatMessage, Completion
from app.llm.pricing import Price

FAKE_PRICE = Price(1.0, 5.0)  # USD per million tokens, about a small cloud model


class FakeClient:
    provider = "fake"

    def __init__(self, price: Price = FAKE_PRICE) -> None:
        self._price = price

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
        started = time.perf_counter()
        text = json.dumps(_legal_reply(json_schema)) if json_schema else "ok"
        prompt_tokens = sum(len(m.content) for m in messages) // 4
        completion_tokens = max(1, len(text) // 4)
        return Completion(text, model, self.provider, prompt_tokens, completion_tokens,
                          (time.perf_counter() - started) * 1000, self._price.cost(prompt_tokens, completion_tokens),
                          upstream=model)


def _legal_reply(schema: dict[str, Any]) -> dict[str, Any]:
    props = schema["properties"]
    kind = props["type"]["const"]
    if kind == "speak":
        return {"type": "speak", "text": "I have no hard evidence yet; I will watch how people vote."}
    target = next((t for t in props["target"]["enum"] if t is not None), None)
    return {"type": kind, "target": target}
