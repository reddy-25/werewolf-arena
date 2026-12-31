from dataclasses import dataclass
from typing import Any, Literal, Protocol


class LLMError(Exception):
    """A provider call failed (transport, HTTP status, or an unusable response)."""


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    model: str
    provider: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    cost_usd: float
    upstream: str = ""  # the model id that actually served the call (after any gateway fallback), when known


class LLMClient(Protocol):
    async def complete(
        self,
        model: str,
        messages: list[ChatMessage],
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.7,
        seed: int | None = None,
        max_tokens: int = 400,
    ) -> Completion: ...
