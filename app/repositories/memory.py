import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import CallTotals, GameRecord, GameStatus, PlayerRecord
from app.services.player import ModelCall


class InMemoryGameRepository:
    def __init__(self) -> None:
        self._games: dict[uuid.UUID, GameRecord] = {}
        self._players: dict[uuid.UUID, list[PlayerRecord]] = {}

    async def create(self, game: GameRecord, players: Sequence[PlayerRecord]) -> None:
        self._games[game.id] = replace(game)
        self._players[game.id] = list(players)

    async def get(self, game_id: uuid.UUID) -> GameRecord | None:
        game = self._games.get(game_id)
        return replace(game) if game else None

    async def save(self, game: GameRecord) -> None:
        if game.id not in self._games:
            raise NotFoundError(str(game.id))
        self._games[game.id] = replace(game)

    async def players(self, game_id: uuid.UUID) -> list[PlayerRecord]:
        return list(self._players.get(game_id, []))

    async def list_page(self, limit: int, offset: int, status: GameStatus | None = None) -> list[GameRecord]:
        games = sorted(self._games.values(), key=lambda g: g.created_at, reverse=True)
        games = [g for g in games if status is None or g.status is status]
        return [replace(g) for g in games[offset:offset + limit]]

    async def fail_running(self, reason: str) -> int:
        stuck = [g for g in self._games.values() if g.status is GameStatus.RUNNING]
        for g in stuck:
            g.status, g.error = GameStatus.FAILED, reason
        return len(stuck)


class InMemoryEventRepository:
    def __init__(self) -> None:
        self._events: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)

    async def append(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None:
        self._events[game_id].extend(events)

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        return list(self._events.get(game_id, []))


class InMemoryModelCallRepository:
    def __init__(self) -> None:
        self._calls: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)

    async def add(self, game_id: uuid.UUID, player: str, event_seq: int, call: ModelCall) -> None:
        self._calls[game_id].append({"player": player, "event_seq": event_seq, **call.to_dict()})

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        return list(self._calls.get(game_id, []))

    async def totals(self, game_id: uuid.UUID) -> CallTotals:
        return totals_of(self._calls.get(game_id, []))


def totals_of(calls: Sequence[dict[str, Any]]) -> CallTotals:
    by_model: dict[str, dict[str, float]] = {}
    for c in calls:
        m = by_model.setdefault(c["model"], {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0})
        m["calls"] += 1
        m["prompt_tokens"] += c["prompt_tokens"]
        m["completion_tokens"] += c["completion_tokens"]
        m["cost_usd"] += c["cost_usd"]
    return CallTotals(
        calls=len(calls),
        prompt_tokens=sum(c["prompt_tokens"] for c in calls),
        completion_tokens=sum(c["completion_tokens"] for c in calls),
        cost_usd=sum(c["cost_usd"] for c in calls),
        failed=sum(c["error"] is not None for c in calls),
        by_model=by_model,
    )


def in_memory_repositories() -> Repositories:
    return Repositories(InMemoryGameRepository(), InMemoryEventRepository(), InMemoryModelCallRepository())
