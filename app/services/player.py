"""The player interface. Random bots, LLM agents and (later) humans all sit behind this one protocol."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from app.domain.actions import Action, DecisionRequest
from app.domain.view import PlayerView


@dataclass(frozen=True, slots=True)
class ModelCall:
    model: str
    provider: str
    kind: str
    attempt: int
    messages: list[dict[str, str]]
    response: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    cost_usd: float
    error: str | None = None
    upstream: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "provider": self.provider,
            "kind": self.kind,
            "attempt": self.attempt,
            "messages": self.messages,
            "response": self.response,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "latency_ms": round(self.latency_ms, 1),
            "cost_usd": self.cost_usd,
            "error": self.error,
            "upstream": self.upstream,
        }


@dataclass(frozen=True, slots=True)
class Decision:
    """A player's answer: an action, or the reason it could not produce one, plus any model calls it made."""

    action: Action | None
    error: str | None = None
    calls: list[ModelCall] = field(default_factory=list)


class Player(Protocol):
    @property
    def kind(self) -> str: ...

    @property
    def model(self) -> str | None: ...

    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision:
        """Answer the request. `error` is the engine's rejection of the previous attempt, if this is a retry."""
        ...
