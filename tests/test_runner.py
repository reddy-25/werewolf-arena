import contextlib
import uuid

from app.domain.actions import DecisionKind, Vote
from app.domain.events import EventType
from app.repositories.records import GameRecord, GameStatus
from app.services.player import Decision
from app.services.scripted import RandomPlayer

from .conftest import fixed_clock
from .helpers import NAMES, new_engine


class Flaky:
    """Gives a bad vote `bad` times per request (wrong target, or a parse error), then plays randomly."""

    kind, model = "scripted", None

    def __init__(self, bad: int, seed: int) -> None:
        self.bad, self.random, self.attempts, self.tries = bad, RandomPlayer(seed), [], 0

    async def decide(self, request, view, error=None):
        self.attempts.append((request.kind, error))
        if request.kind is DecisionKind.VOTE:
            self.tries = 0 if error is None else self.tries + 1
            if self.tries < self.bad:
                return Decision(Vote(target="Nobody")) if self.tries == 0 else Decision(None, error="invalid JSON")
        return await self.random.decide(request, view)


async def _setup(repos, seed=1):
    game = GameRecord(id=uuid.uuid4(), seed=seed, config={}, created_at=fixed_clock())
    await repos.games.create(game, [])
    return game.id


async def test_invalid_action_gets_one_retry_with_the_error_then_succeeds(repos, runner):
    game_id = await _setup(repos)
    flaky = Flaky(bad=1, seed=0)
    players = {n: (flaky if n == NAMES[0] else RandomPlayer(i)) for i, n in enumerate(NAMES)}
    engine = new_engine(seed=1)
    await runner.run(game_id, engine, players)
    retries = [e for k, e in flaky.attempts if k is DecisionKind.VOTE and e]
    assert retries and all("not a valid target" in e for e in retries)
    assert not any(e.type is EventType.ACTION_DEFAULTED for e in engine.events)


async def test_second_invalid_action_falls_back_to_a_logged_safe_default(repos, runner):
    game_id = await _setup(repos)
    flaky = Flaky(bad=2, seed=0)
    players = {n: (flaky if n == NAMES[0] else RandomPlayer(i)) for i, n in enumerate(NAMES)}
    engine = new_engine(seed=1)
    await runner.run(game_id, engine, players)
    defaults = [e for e in engine.events if e.type is EventType.ACTION_DEFAULTED]
    assert defaults and all(e.actor == NAMES[0] and e.payload["kind"] == "vote" for e in defaults)
    assert all(e.payload["action"]["target"] is None and e.payload["reason"] == "invalid JSON" for e in defaults)
    assert all(e.visibility.audience.value == "nobody" for e in defaults)


async def test_runner_persists_every_event_and_marks_the_game_finished(repos, runner):
    game_id = await _setup(repos, seed=3)
    engine = new_engine(seed=3)
    result = await runner.run(game_id, engine, {n: RandomPlayer(i) for i, n in enumerate(NAMES)})
    stored = await repos.events.for_game(game_id)
    assert stored == [e.to_dict() for e in engine.events]
    game = await repos.games.get(game_id)
    assert game.status is GameStatus.FINISHED and game.days == result.days
    assert game.winner == (result.winner.value if result.winner else None)


async def test_a_crashing_player_marks_the_game_failed(repos, runner):
    class Broken(RandomPlayer):
        async def decide(self, request, view, error=None):
            raise RuntimeError("boom")

    game_id = await _setup(repos)
    players = {n: Broken(i) for i, n in enumerate(NAMES)}
    with contextlib.suppress(RuntimeError):
        await runner.run(game_id, new_engine(seed=1), players)
    game = await repos.games.get(game_id)
    assert game.status is GameStatus.FAILED and "boom" in game.error
    assert await repos.events.for_game(game_id)  # setup events are kept for debugging
