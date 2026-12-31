from dataclasses import dataclass
from typing import Literal

from app.domain.errors import ConfigError
from app.llm.router import ModelRouter
from app.services.llm_player import LLMPlayer
from app.services.player import Player
from app.services.prompts import PROMPT_VARIANTS, PromptBuilder
from app.services.scripted import RandomPlayer

PlayerKind = Literal["random", "llm", "human"]


@dataclass(frozen=True, slots=True)
class PlayerSpec:
    kind: PlayerKind
    model: str | None = None
    variant: str = "baseline"  # prompt variant, for llm players


def parse_entrant(entrant: str) -> PlayerSpec:
    """A tournament entrant (an "agent") is "random", a model id, or `model#variant` for a prompt variant."""
    if entrant == "random":
        return PlayerSpec("random")
    model, _, variant = entrant.partition("#")
    return PlayerSpec("llm", model, variant or "baseline")


def entrant_label(kind: str, model: str | None, variant: str = "baseline") -> str:
    if model is None:
        return kind
    return model if variant == "baseline" else f"{model}#{variant}"


class PlayerFactory:
    def __init__(self, router: ModelRouter, prompts: PromptBuilder, temperature: float) -> None:
        self._router = router
        self._prompts = {prompts.variant: prompts}
        self._temperature = temperature

    def check(self, spec: PlayerSpec) -> None:
        if spec.kind == "llm":
            if not spec.model:
                raise ConfigError("an llm player needs a model")
            if not self._router.supports(spec.model):
                raise ConfigError(f"no provider configured for model '{spec.model}'")
            if spec.variant not in PROMPT_VARIANTS:
                raise ConfigError(f"unknown prompt variant '{spec.variant}'; known: {sorted(PROMPT_VARIANTS)}")

    def build(self, spec: PlayerSpec, seed: int) -> Player:
        self.check(spec)
        if spec.kind == "random":
            return RandomPlayer(seed)
        if spec.kind == "human":
            raise ConfigError("human seats are created by GameService, which owns the WebSocket hub")
        assert spec.model is not None
        prompts = self._prompts.setdefault(spec.variant, PromptBuilder(spec.variant))
        return LLMPlayer(self._router, spec.model, prompts, seed=seed, temperature=self._temperature)
