import random
from collections.abc import Callable

from app.domain.actions import Action, DecisionKind, DecisionRequest, Inspect, Kill, Protect, Speak, Suspect, Vote
from app.domain.config import GameConfig
from app.domain.engine import GameEngine
from app.domain.roles import DEFAULT_NAMES, Role
from app.domain.view import PlayerView
from app.services.scripted import random_action

NAMES = DEFAULT_NAMES[:7]
Policy = Callable[[DecisionRequest, PlayerView, GameEngine], Action | None]


def new_engine(seed: int = 1, **config: object) -> GameEngine:
    return GameEngine(NAMES, GameConfig(**config), seed)  # type: ignore[arg-type]


def drive(engine: GameEngine, policy: Policy | None = None, rng_seed: int = 0, max_steps: int = 5000) -> GameEngine:
    """Play to the end. The policy can return None to fall back to a seeded random legal action."""
    rng = random.Random(rng_seed)
    for _ in range(max_steps):
        req = engine.pending
        if req is None:
            return engine
        action = policy(req, engine.view(req.player), engine) if policy else None
        engine.submit(action if action is not None else random_action(req, rng))
    raise AssertionError("game did not finish")


def by_role(engine: GameEngine, role: Role) -> list[str]:
    return [n for n, r in engine.roles.items() if r is role]


def kill_target_and_protect(target_of: Callable[[GameEngine], str]) -> Policy:
    """Wolves kill target_of(engine); the doctor protects the same player."""

    def policy(req: DecisionRequest, view: PlayerView, engine: GameEngine) -> Action | None:
        if req.kind is DecisionKind.KILL:
            return Kill(target=target_of(engine))
        if req.kind is DecisionKind.PROTECT and target_of(engine) in req.options:
            return Protect(target=target_of(engine))
        return None

    return policy


__all__ = ["Inspect", "Kill", "Protect", "Speak", "Suspect", "Vote"]
