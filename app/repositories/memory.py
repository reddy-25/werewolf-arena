import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import (
    CallTotals,
    GameRecord,
    GameStatus,
    PlayerRecord,
    TournamentRecord,
    UsageRow,
)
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

    async def for_tournament(self, tournament_id: uuid.UUID) -> list[GameRecord]:
        games = [g for g in self._games.values() if g.tournament_id == tournament_id]
        return [replace(g) for g in sorted(games, key=lambda g: (g.tournament_index or 0, g.created_at))]

    async def requeue_running(self, owner: str) -> list[uuid.UUID]:
        stuck = [g for g in self._games.values()
                 if g.status is GameStatus.RUNNING and g.lease_until is None and g.lease_owner == owner]
        for g in stuck:
            g.status = GameStatus.QUEUED
        return [g.id for g in stuck]

    async def claim(self, owner: str, now: datetime, lease_until: datetime) -> GameRecord | None:
        for g in sorted(self._games.values(), key=lambda g: g.created_at):
            expired = g.status is GameStatus.RUNNING and g.lease_until is not None and g.lease_until < now
            if g.status is GameStatus.QUEUED or expired:
                g.status, g.lease_owner, g.lease_until = GameStatus.RUNNING, owner, lease_until
                return replace(g)
        return None

    async def heartbeat(self, game_id: uuid.UUID, owner: str, lease_until: datetime) -> bool:
        g = self._games.get(game_id)
        if g is None or g.lease_owner != owner or g.status is not GameStatus.RUNNING:
            return False
        g.lease_until = lease_until
        return True


class InMemoryEventRepository:
    def __init__(self) -> None:
        self._events: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)

    async def append(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None:
        self._events[game_id].extend(events)

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        return list(self._events.get(game_id, []))


class InMemoryActionRepository:
    def __init__(self) -> None:
        self._actions: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)

    async def append(self, game_id: uuid.UUID, start: int, actions: Sequence[dict[str, Any]]) -> None:
        log = self._actions[game_id]
        del log[start:]
        log.extend(actions)

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        return list(self._actions.get(game_id, []))


class InMemoryModelCallRepository:
    def __init__(self) -> None:
        self._calls: dict[uuid.UUID, list[dict[str, Any]]] = defaultdict(list)

    async def add(self, game_id: uuid.UUID, player: str, event_seq: int, call: ModelCall) -> None:
        self._calls[game_id].append({"player": player, "event_seq": event_seq, **call.to_dict()})

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        return list(self._calls.get(game_id, []))

    async def totals(self, game_id: uuid.UUID) -> CallTotals:
        return totals_of(self._calls.get(game_id, []))

    async def usage(self, game_ids: Sequence[uuid.UUID]) -> list[UsageRow]:
        rows: dict[tuple[str, str, str, str], list[float]] = {}
        for gid in game_ids:
            for c in self._calls.get(gid, []):
                r = rows.setdefault((c["model"], c["kind"], c["provider"], c["upstream"]), [0, 0, 0, 0, 0, 0.0, 0.0])
                r[0] += 1
                r[1] += c["attempt"] > 1
                r[2] += c["error"] is not None
                r[3] += c["prompt_tokens"]
                r[4] += c["completion_tokens"]
                r[5] += c["cost_usd"]
                r[6] += c["latency_ms"]
        return [UsageRow(m, k, int(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4]), r[5], r[6], p, u)
                for (m, k, p, u), r in sorted(rows.items())]


class InMemoryTournamentRepository:
    def __init__(self) -> None:
        self._items: dict[uuid.UUID, TournamentRecord] = {}

    async def create(self, tournament: TournamentRecord) -> None:
        if any(t.name == tournament.name for t in self._items.values()):
            raise ValueError(f"tournament '{tournament.name}' exists")
        self._items[tournament.id] = replace(tournament)

    async def get(self, tournament_id: uuid.UUID) -> TournamentRecord | None:
        t = self._items.get(tournament_id)
        return replace(t) if t else None

    async def get_by_name(self, name: str) -> TournamentRecord | None:
        return next((replace(t) for t in self._items.values() if t.name == name), None)

    async def save(self, tournament: TournamentRecord) -> None:
        if tournament.id not in self._items:
            raise NotFoundError(str(tournament.id))
        self._items[tournament.id] = replace(tournament)

    async def list_all(self) -> list[TournamentRecord]:
        return [replace(t) for t in sorted(self._items.values(), key=lambda t: t.created_at, reverse=True)]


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
    return Repositories(InMemoryGameRepository(), InMemoryEventRepository(), InMemoryModelCallRepository(),
                        InMemoryTournamentRepository(), InMemoryActionRepository())
