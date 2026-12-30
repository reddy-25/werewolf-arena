import random
from collections.abc import Callable

from app.domain.actions import Action, DecisionKind, DecisionRequest, Inspect, Kill, Protect, Speak, Suspect, Vote
from app.domain.view import PlayerView
from app.services.player import Decision


class RandomPlayer:
    """Plays legal moves at random from its own seeded RNG. The baseline and the workhorse of the tests."""

    kind = "random"
    model = None

    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)

    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision:
        return Decision(random_action(request, self._rng))


def random_action(request: DecisionRequest, rng: random.Random) -> Action:
    def pick() -> str:
        return rng.choice(request.options)

    match request.kind:
        case DecisionKind.SPEAK | DecisionKind.WOLF_CHAT:
            return Speak(text=f"I think {rng.choice(['nothing', 'something'])} is going on.")
        case DecisionKind.KILL:
            return Kill(target=pick())
        case DecisionKind.INSPECT:
            return Inspect(target=pick())
        case DecisionKind.PROTECT:
            return Protect(target=pick())
        case DecisionKind.VOTE:
            return Vote(target=pick())
        case DecisionKind.SUSPECT:
            return Suspect(target=pick())


Script = Callable[[DecisionRequest, PlayerView], Action | None]


class ScriptedPlayer:
    """Follows a script; when the script returns None it falls back to random play. Used to stage exact scenarios."""

    kind = "scripted"
    model = None

    def __init__(self, script: Script, seed: int = 0) -> None:
        self._script = script
        self._rng = random.Random(seed)

    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision:
        action = self._script(request, view)
        return Decision(action if action is not None else random_action(request, self._rng))
