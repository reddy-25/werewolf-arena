import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol

from opentelemetry import trace
from opentelemetry.trace import Span, Tracer

from app.domain.actions import DecisionRequest
from app.domain.engine import GameEngine, GameResult
from app.repositories.base import LeaseLostError, NotFoundError, Repositories
from app.repositories.records import GameStatus
from app.services.player import Decision, Player

log = logging.getLogger(__name__)


class EventSink(Protocol):
    async def publish(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None: ...


class GameRunner:
    """Drives one game: asks the right player for each pending decision, enforces retry-then-default, persists events
    and model calls as they happen, and records totals at the end."""

    def __init__(self, repos: Repositories, tracer: Tracer, clock: Callable[[], datetime], max_retries: int = 1,
                 sink: EventSink | None = None) -> None:
        """`sink` receives every persisted event (the human-player hub uses it to stream the game to browsers)."""
        self._repos = repos
        self._sink = sink
        self._tracer = tracer
        self._clock = clock
        self._max_retries = max_retries

    async def run(self, game_id: uuid.UUID, engine: GameEngine, players: Mapping[str, Player], *,
                  persisted: tuple[int, int] = (0, 0), heartbeat: Callable[[], Awaitable[None]] | None = None,
                  owner: str | None = None) -> GameResult:
        """Play `engine` to the end. For a resumed game, `persisted` is (events, actions) already stored and the
        engine has been replayed up to that point. `heartbeat` is awaited after every decision (worker leases).
        `owner` names the process running an unleased game, so only that process resumes it after a restart."""
        game = await self._repos.games.get(game_id)
        if game is None:
            raise NotFoundError(str(game_id))
        game.status = GameStatus.RUNNING
        game.started_at = game.started_at or self._clock()
        if owner is not None:
            game.lease_owner = owner
        await self._repos.games.save(game)
        started = time.perf_counter() - game.wall_ms / 1000
        try:
            with self._tracer.start_as_current_span("game", attributes={"game.id": str(game_id), "game.seed": engine.seed}):
                phase_span: Span | None = None
                current: tuple[str, int] | None = None
                while (request := engine.pending) is not None:
                    if (engine.phase.value, engine.day) != current:
                        if phase_span is not None:
                            phase_span.end()
                        current = (engine.phase.value, engine.day)
                        phase_span = self._tracer.start_span("phase", attributes={"phase": current[0], "day": current[1]})
                    with trace.use_span(phase_span, end_on_exit=False):  # type: ignore[arg-type]
                        await self._resolve(game_id, engine, players[request.player], request)
                    persisted = await self._flush(game_id, engine, persisted)
                    if heartbeat is not None:
                        await heartbeat()
                if phase_span is not None:
                    phase_span.end()
            persisted = await self._flush(game_id, engine, persisted)
        except LeaseLostError:
            log.warning("lease lost; another worker owns the game now", extra={"game_id": str(game_id)})
            raise
        except Exception as exc:
            await self._flush(game_id, engine, persisted)
            await self._finish(game_id, started, error=f"{type(exc).__name__}: {exc}")
            log.exception("game failed", extra={"game_id": str(game_id)})
            raise
        assert engine.result is not None
        await self._finish(game_id, started, result=engine.result)
        log.info("game finished", extra={"game_id": str(game_id), "winner": engine.result.winner,
                                         "days": engine.result.days})
        return engine.result

    async def _resolve(self, game_id: uuid.UUID, engine: GameEngine, player: Player, request: DecisionRequest) -> None:
        view = engine.view(request.player)
        error: str | None = None
        for attempt in range(1 + self._max_retries):
            decision = await player.decide(request, view, error)
            await self._log_calls(game_id, request.player, len(engine.events), decision)
            error = decision.error
            if decision.action is not None and error is None:
                error = engine.validate(decision.action)
                if error is None:
                    engine.submit(decision.action)
                    return
            log.warning("invalid action", extra={"game_id": str(game_id), "player": request.player,
                                                 "kind": request.kind.value, "attempt": attempt + 1, "error": error})
        engine.submit_default(reason=error or "no valid action")

    async def _log_calls(self, game_id: uuid.UUID, player: str, seq: int, decision: Decision) -> None:
        for call in decision.calls:
            await self._repos.calls.add(game_id, player, seq, call)

    async def _flush(self, game_id: uuid.UUID, engine: GameEngine, persisted: tuple[int, int]) -> tuple[int, int]:
        """Store new actions, then new events. Actions go first, so the stored events never run ahead of the action
        log a resume replays."""
        events, actions = persisted
        if len(engine.actions) > actions:
            await self._repos.actions.append(game_id, actions, engine.actions[actions:])
        new = [e.to_dict() for e in engine.events[events:]]
        if new:
            await self._repos.events.append(game_id, new)
            if self._sink is not None:
                await self._sink.publish(game_id, new)
        return len(engine.events), len(engine.actions)

    async def _finish(self, game_id: uuid.UUID, started: float, *, result: GameResult | None = None,
                      error: str | None = None) -> None:
        game = await self._repos.games.get(game_id)
        if game is None:
            raise NotFoundError(str(game_id))
        totals = await self._repos.calls.totals(game_id)
        game.finished_at = self._clock()
        game.lease_owner = game.lease_until = None
        game.wall_ms = (time.perf_counter() - started) * 1000
        game.model_calls = totals.calls
        game.prompt_tokens = totals.prompt_tokens
        game.completion_tokens = totals.completion_tokens
        game.cost_usd = totals.cost_usd
        if result is not None:
            game.status = GameStatus.FINISHED
            game.winner = result.winner.value if result.winner else None
            game.end_reason, game.days = result.reason, result.days
        else:
            game.status, game.error = GameStatus.FAILED, error
        await self._repos.games.save(game)

