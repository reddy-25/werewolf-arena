from dataclasses import dataclass
from typing import Literal

from app.domain.errors import ConfigError
from app.llm.router import ModelRouter
from app.services.llm_player import LLMPlayer
from app.services.player import Player
from app.services.prompts import PromptBuilder
from app.services.scripted import RandomPlayer

PlayerKind = Literal["random", "llm"]


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    kind: PlayerKind
    model: str | None = None


def parse_entrant(entrant: str) -> PlayerSpec:
    """A tournament entrant is "random" or a model id."""
    return PlayerSpec("random") if entrant == "random" else PlayerSpec("llm", entrant)


def entrant_label(kind: str, model: str | None) -> str:
    return model or kind


class PlayerFactory:
    def __init__(self, router: ModelRouter, prompts: PromptBuilder, temperature: float) -> None:
        self._router = router
        self._prompts = prompts
        self._temperature = temperature

    def check(self, spec: PlayerSpec) -> None:
        if spec.kind == "llm":
            if not spec.model:
                raise ConfigError("an llm player needs a model")
            if not self._router.supports(spec.model):
                raise ConfigError(f"no provider configured for model '{spec.model}'")

    def build(self, spec: PlayerSpec, seed: int) -> Player:
        self.check(spec)
        if spec.kind == "random":
            return RandomPlayer(seed)
        assert spec.model is not None
        return LLMPlayer(self._router, spec.model, self._prompts, seed=seed, temperature=self._temperature)
