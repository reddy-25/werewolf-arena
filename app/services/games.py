import secrets
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.config import GameConfig
from app.domain.engine import GameEngine
from app.domain.roles import DEFAULT_NAMES, Role
from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import GameRecord, GameStatus, PlayerRecord
from app.services.game_runner import GameRunner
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
                 clock: Callable[[], datetime]) -> None:
        self._repos = repos
        self._runner = runner
        self._factory = factory
        self._worker = worker
        self._clock = clock

    def check_player(self, spec: PlayerSpec) -> None:
        self._factory.check(spec)

    async def create(self, spec: GameSpec) -> GameRecord:
        """Validate and persist a game, then hand it to the worker. Returns immediately with status 'queued'."""
        game_id, engine, players, record = await self.prepare(spec)
        self._worker.submit(game_id, lambda: self._runner.run(game_id, engine, players))
        return record

    async def run_inline(self, spec: GameSpec) -> GameRecord:
        """Run a game to completion in the caller's task (CLI and tests)."""
        game_id, engine, players, _ = await self.prepare(spec)
        await self._runner.run(game_id, engine, players)
        return await self.get(game_id)

    async def prepare(self, spec: GameSpec) -> tuple[uuid.UUID, GameEngine, dict[str, Any], GameRecord]:
        for p in spec.players:
            self._factory.check(p)
        seed = spec.seed if spec.seed is not None else secrets.randbelow(2**31)
        names = DEFAULT_NAMES[: len(spec.players)]
        engine = GameEngine(names, spec.config, seed, roles=spec.roles)
        # Each player's own RNG/seed is derived from the game seed and seat, so the whole game replays from one number.
        players = {name: self._factory.build(p, seed * 100 + seat) for seat, (name, p) in enumerate(zip(names, spec.players, strict=True))}
        game_id = uuid.uuid4()
        config = spec.config.to_dict()
        config["players"] = [{"kind": p.kind, "model": p.model} for p in spec.players]
        record = GameRecord(id=game_id, seed=seed, config=config, created_at=self._clock(),
                            tournament_id=spec.tournament_id, tournament_index=spec.tournament_index)
        roster = [PlayerRecord(game_id, seat, name, engine.roles[name].value, p.kind, p.model)
                  for seat, (name, p) in enumerate(zip(names, spec.players, strict=True))]
        await self._repos.games.create(record, roster)
        return game_id, engine, players, record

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
            "players": [{"seat": p.seat, "name": p.name, "role": p.role, "kind": p.kind, "model": p.model}
                        for p in players],
            "events": events,
        }
