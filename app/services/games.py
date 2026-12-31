import secrets
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.config import GameConfig
from app.domain.engine import GameEngine
from app.domain.errors import ConfigError, InvalidActionError
from app.domain.roles import DEFAULT_NAMES, Role
from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import GameRecord, GameStatus, PlayerRecord
from app.services.game_runner import GameRunner
from app.services.human import HumanHub
from app.services.player import Player
from app.services.players import PlayerFactory, PlayerSpec
from app.services.worker import GameWorker


@dataclass(frozen=True, slots=True)
class GameSpec:
    players: Sequence[PlayerSpec]
    seed: int | None = None
    config: GameConfig = field(default_factory=GameConfig)
    roles: Sequence[Role] | None = None  # per seat; None lets the seeded engine shuffle the roles
    tournament_id: uuid.UUID | None = None
    tournament_index: int | None = None


class GameService:
    def __init__(self, repos: Repositories, runner: GameRunner, factory: PlayerFactory, worker: GameWorker,
                 clock: Callable[[], datetime], *, queue_mode: bool = False, humans: HumanHub | None = None,
                 owner: str = "api") -> None:
        """With queue_mode, created games stay 'queued' in the database for `werewolf worker` processes to claim;
        otherwise the in-process worker runs them."""
        self._repos = repos
        self._runner = runner
        self._factory = factory
        self._worker = worker
        self._clock = clock
        self._queue_mode = queue_mode
        self._humans = humans
        self._owner = owner  # marks the games this process runs in-process, for resume after a restart

    def human_seats(self, game_id: uuid.UUID) -> list[tuple[str, str]]:
        """(name, token) for each human seat of a game; the token authorises that seat's WebSocket."""
        return [(s.name, s.token) for s in self._humans.seats_for(game_id)] if self._humans else []

    def check_player(self, spec: PlayerSpec) -> None:
        self._factory.check(spec)

    async def create(self, spec: GameSpec) -> GameRecord:
        """Validate and persist a game, then hand it to the worker. Returns immediately with status 'queued'."""
        game_id, engine, players, record = await self.prepare(spec)
        if not self._queue_mode:
            self._worker.submit(game_id, lambda: self._runner.run(game_id, engine, players, owner=self._owner))
        return record

    async def restore(self, game_id: uuid.UUID) -> tuple[GameEngine, dict[str, Player], tuple[int, int]]:
        """Rebuild a stored game: a fresh engine from its seed, config and seat roles, replayed through the stored
        action log. Returns the engine, its players and the (events, actions) counts already persisted.

        The engine state is exact. Player-side randomness is not: a random player's RNG and an LLM player's
        per-call seed restart, so a resumed game is a valid game but not bit-identical to an uninterrupted one."""
        game = await self.get(game_id)
        roster = await self.players(game_id)
        config = GameConfig.from_dict(game.config)
        names = [p.name for p in roster]
        # Fixed seat roles skip the engine's seeded shuffle, so pass them only if the game was created with them.
        seat_roles = game.config.get("seat_roles")
        engine = GameEngine(names, config, game.seed, roles=[Role(r) for r in seat_roles] if seat_roles else None)
        if [engine.roles[p.name].value for p in roster] != [p.role for p in roster]:
            raise InvalidActionError("the rebuilt roles do not match the stored roster")
        actions = await self._repos.actions.for_game(game_id)
        stored = await self._repos.events.for_game(game_id)
        engine.replay(actions)
        if [e.to_dict() for e in engine.events[:len(stored)]] != stored:
            raise InvalidActionError("stored events do not match the replayed action log")
        # A human seat gets a fresh token after a restore (tokens live only in memory).
        players = {p.name: self._player(game_id, p.name, PlayerSpec(p.kind, p.model, p.variant), game.seed, p.seat)  # type: ignore[arg-type]
                   for p in roster}
        return engine, players, (len(stored), len(actions))

    async def run_existing(self, game_id: uuid.UUID, heartbeat: Callable[[], Awaitable[None]] | None = None,
                           *, leased: bool = False) -> None:
        """Run a stored game from wherever its log ends: from the start for a queued game, mid-game for a resume.
        `leased`: a queue worker holds the game's lease (it set the owner when it claimed the game)."""
        engine, players, persisted = await self.restore(game_id)
        await self._runner.run(game_id, engine, players, persisted=persisted, heartbeat=heartbeat,
                               owner=None if leased else self._owner)

    async def resume_interrupted(self) -> int:
        """At API startup (inline mode): games that were running in this process when it stopped are replayed from
        their action log and continue in the in-process worker."""
        ids = await self._repos.games.requeue_running(self._owner)
        if not self._queue_mode:
            for game_id in ids:
                self._worker.submit(game_id, lambda gid=game_id: self.run_existing(gid))  # type: ignore[misc]
        return len(ids)

    async def run_inline(self, spec: GameSpec,
                         guard: Callable[[uuid.UUID], Awaitable[None]] | None = None) -> GameRecord:
        """Run a game to completion in the caller's task (CLI, tournaments, tests). `guard` is awaited after every
        decision and may raise to stop the game (tournament cost caps)."""
        game_id, engine, players, _ = await self.prepare(spec)

        async def heartbeat() -> None:
            if guard is not None:
                await guard(game_id)

        await self._runner.run(game_id, engine, players, heartbeat=heartbeat if guard else None, owner=self._owner)
        return await self.get(game_id)

    async def prepare(self, spec: GameSpec) -> tuple[uuid.UUID, GameEngine, dict[str, Any], GameRecord]:
        for p in spec.players:
            self._factory.check(p)
        if any(p.kind == "human" for p in spec.players) and (self._humans is None or self._queue_mode):
            raise ConfigError("human players need the API process to run the game (run_mode=inline)")
        seed = spec.seed if spec.seed is not None else secrets.randbelow(2**31)
        names = DEFAULT_NAMES[: len(spec.players)]
        engine = GameEngine(names, spec.config, seed, roles=spec.roles)
        game_id = uuid.uuid4()
        players = {name: self._player(game_id, name, p, seed, seat)
                   for seat, (name, p) in enumerate(zip(names, spec.players, strict=True))}
        config = spec.config.to_dict()
        config["players"] = [{"kind": p.kind, "model": p.model, "variant": p.variant} for p in spec.players]
        if spec.roles is not None:
            config["seat_roles"] = [r.value for r in spec.roles]
        record = GameRecord(id=game_id, seed=seed, config=config, created_at=self._clock(),
                            tournament_id=spec.tournament_id, tournament_index=spec.tournament_index)
        roster = [PlayerRecord(game_id, seat, name, engine.roles[name].value, p.kind, p.model, p.variant)
                  for seat, (name, p) in enumerate(zip(names, spec.players, strict=True))]
        await self._repos.games.create(record, roster)
        return game_id, engine, players, record

    def _player(self, game_id: uuid.UUID, name: str, spec: PlayerSpec, seed: int, seat: int) -> Player:
        if spec.kind == "human":
            assert self._humans is not None
            return self._humans.seat(game_id, name)
        # A bot's own RNG/seed derives from the game seed and seat, so the whole game replays from one number.
        return self._factory.build(spec, seed * 100 + seat)

    async def get(self, game_id: uuid.UUID) -> GameRecord:
        game = await self._repos.games.get(game_id)
        if game is None:
            raise NotFoundError(str(game_id))
        return game

    async def players(self, game_id: uuid.UUID) -> list[PlayerRecord]:
        return await self._repos.games.players(game_id)

    async def list_page(self, limit: int, offset: int, status: GameStatus | None) -> list[GameRecord]:
        return await self._repos.games.list_page(limit, offset, status)

    async def events(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        await self.get(game_id)
        return await self._repos.events.for_game(game_id)

    async def model_calls(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        await self.get(game_id)
        return await self._repos.calls.for_game(game_id)

    async def export(self, game_id: uuid.UUID) -> dict[str, Any]:
        """A self-contained replay log (no prompts): the input of the static replay viewer."""
        game = await self.get(game_id)
        players = await self.players(game_id)
        events = await self._repos.events.for_game(game_id)
        return {
            "game": {"id": str(game.id), "seed": game.seed, "status": game.status.value, "winner": game.winner,
                     "end_reason": game.end_reason, "days": game.days, "model_calls": game.model_calls,
                     "prompt_tokens": game.prompt_tokens, "completion_tokens": game.completion_tokens,
                     "cost_usd": game.cost_usd, "wall_ms": round(game.wall_ms, 1), "config": game.config,
                     "tournament_index": game.tournament_index},
            "players": [{"seat": p.seat, "name": p.name, "role": p.role, "kind": p.kind, "model": p.model,
                         "variant": p.variant}
                        for p in players],
            "events": events,
        }
