import uuid
from collections.abc import Sequence
from dataclasses import asdict, fields
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.repositories import tables as t
from app.repositories.base import NotFoundError, Repositories
from app.repositories.records import (
    CallTotals,
    GameRecord,
    GameStatus,
    PlayerRecord,
    TournamentRecord,
    TournamentStatus,
    UsageRow,
)
from app.services.player import ModelCall

_GAME_FIELDS = [f.name for f in fields(GameRecord)]


def _game_from_row(row: Any) -> GameRecord:
    data = {name: getattr(row, name) for name in _GAME_FIELDS}
    data["status"] = GameStatus(data["status"])
    return GameRecord(**data)


def _game_values(game: GameRecord) -> dict[str, Any]:
    values = asdict(game)
    values["status"] = game.status.value
    return values


class PostgresGameRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create(self, game: GameRecord, players: Sequence[PlayerRecord]) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(t.games.insert().values(**_game_values(game)))
            if players:
                await conn.execute(t.players.insert(), [asdict(p) for p in players])

    async def get(self, game_id: uuid.UUID) -> GameRecord | None:
        async with self._engine.connect() as conn:
            row = (await conn.execute(select(t.games).where(t.games.c.id == game_id))).first()
        return _game_from_row(row) if row else None

    async def save(self, game: GameRecord) -> None:
        values = _game_values(game)
        values.pop("id")
        async with self._engine.begin() as conn:
            result = await conn.execute(update(t.games).where(t.games.c.id == game.id).values(**values))
        if result.rowcount == 0:
            raise NotFoundError(str(game.id))

    async def players(self, game_id: uuid.UUID) -> list[PlayerRecord]:
        query = select(t.players).where(t.players.c.game_id == game_id).order_by(t.players.c.seat)
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [PlayerRecord(r.game_id, r.seat, r.name, r.role, r.kind, r.model) for r in rows]

    async def list_page(self, limit: int, offset: int, status: GameStatus | None = None) -> list[GameRecord]:
        query = select(t.games).order_by(t.games.c.created_at.desc()).limit(limit).offset(offset)
        if status is not None:
            query = query.where(t.games.c.status == status.value)
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_game_from_row(r) for r in rows]

    async def fail_running(self, reason: str) -> int:
        query = (update(t.games).where(t.games.c.status == GameStatus.RUNNING.value)
                 .values(status=GameStatus.FAILED.value, error=reason))
        async with self._engine.begin() as conn:
            result = await conn.execute(query)
        return int(result.rowcount)

    async def for_tournament(self, tournament_id: uuid.UUID) -> list[GameRecord]:
        query = (select(t.games).where(t.games.c.tournament_id == tournament_id)
                 .order_by(t.games.c.tournament_index, t.games.c.created_at))
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [_game_from_row(r) for r in rows]


class PostgresEventRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def append(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None:
        if not events:
            return
        rows = [{"game_id": game_id, **{k: e[k] for k in ("seq", "day", "phase", "type", "actor", "visibility", "payload")}}
                for e in events]
        async with self._engine.begin() as conn:
            await conn.execute(t.events.insert(), rows)

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        query = select(t.events).where(t.events.c.game_id == game_id).order_by(t.events.c.seq)
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [{"seq": r.seq, "day": r.day, "phase": r.phase, "type": r.type, "actor": r.actor,
                 "visibility": r.visibility, "payload": r.payload} for r in rows]


class PostgresModelCallRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def add(self, game_id: uuid.UUID, player: str, event_seq: int, call: ModelCall) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(t.model_calls.insert().values(
                game_id=game_id, player=player, event_seq=event_seq, **call.to_dict()))

    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]:
        query = select(t.model_calls).where(t.model_calls.c.game_id == game_id).order_by(t.model_calls.c.id)
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).mappings().all()
        return [{k: v for k, v in r.items() if k not in ("game_id", "id", "created_at")} for r in rows]

    async def totals(self, game_id: uuid.UUID) -> CallTotals:
        c = t.model_calls.c
        query = (select(c.model, func.count(), func.sum(c.prompt_tokens), func.sum(c.completion_tokens),
                        func.sum(c.cost_usd), func.count(c.error))
                 .where(c.game_id == game_id).group_by(c.model))
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        by_model = {r[0]: {"calls": r[1], "prompt_tokens": int(r[2] or 0), "completion_tokens": int(r[3] or 0),
                           "cost_usd": float(r[4] or 0)} for r in rows}
        return CallTotals(
            calls=sum(int(r[1]) for r in rows),
            prompt_tokens=sum(int(r[2] or 0) for r in rows),
            completion_tokens=sum(int(r[3] or 0) for r in rows),
            cost_usd=sum(float(r[4] or 0) for r in rows),
            failed=sum(int(r[5]) for r in rows),
            by_model=by_model,
        )


    async def usage(self, game_ids: Sequence[uuid.UUID]) -> list[UsageRow]:
        if not game_ids:
            return []
        c = t.model_calls.c
        query = (select(c.model, c.kind, func.count(), func.sum(case((c.attempt > 1, 1), else_=0)), func.count(c.error),
                        func.sum(c.prompt_tokens), func.sum(c.completion_tokens), func.sum(c.cost_usd),
                        func.sum(c.latency_ms))
                 .where(c.game_id.in_(list(game_ids))).group_by(c.model, c.kind).order_by(c.model, c.kind))
        async with self._engine.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [UsageRow(r[0], r[1], int(r[2]), int(r[3] or 0), int(r[4]), int(r[5] or 0), int(r[6] or 0),
                         float(r[7] or 0), float(r[8] or 0)) for r in rows]


_TOURNAMENT_FIELDS = ("id", "name", "seed", "games", "spec", "created_at", "status", "finished_at")


def _tournament_from_row(row: Any) -> TournamentRecord:
    data = {name: getattr(row, name) for name in _TOURNAMENT_FIELDS}
    data["status"] = TournamentStatus(data["status"])
    return TournamentRecord(**data)


class PostgresTournamentRepository:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def create(self, tournament: TournamentRecord) -> None:
        values = asdict(tournament)
        values["status"] = tournament.status.value
        async with self._engine.begin() as conn:
            await conn.execute(t.tournaments.insert().values(**values))

    async def get(self, tournament_id: uuid.UUID) -> TournamentRecord | None:
        return await self._one(t.tournaments.c.id == tournament_id)

    async def get_by_name(self, name: str) -> TournamentRecord | None:
        return await self._one(t.tournaments.c.name == name)

    async def save(self, tournament: TournamentRecord) -> None:
        values = asdict(tournament)
        values["status"] = tournament.status.value
        values.pop("id")
        async with self._engine.begin() as conn:
            result = await conn.execute(update(t.tournaments).where(t.tournaments.c.id == tournament.id).values(**values))
        if result.rowcount == 0:
            raise NotFoundError(str(tournament.id))

    async def list_all(self) -> list[TournamentRecord]:
        async with self._engine.connect() as conn:
            rows = (await conn.execute(select(t.tournaments).order_by(t.tournaments.c.created_at.desc()))).all()
        return [_tournament_from_row(r) for r in rows]

    async def _one(self, where: Any) -> TournamentRecord | None:
        async with self._engine.connect() as conn:
            row = (await conn.execute(select(t.tournaments).where(where))).first()
        return _tournament_from_row(row) if row else None


def postgres_repositories(engine: AsyncEngine) -> Repositories:
    return Repositories(PostgresGameRepository(engine), PostgresEventRepository(engine),
                        PostgresModelCallRepository(engine), PostgresTournamentRepository(engine))
