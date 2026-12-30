import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.repositories.records import CallTotals, GameRecord, GameStatus, PlayerRecord
from app.services.player import ModelCall


class NotFoundError(Exception):
    pass


class GameRepository(Protocol):
    async def create(self, game: GameRecord, players: Sequence[PlayerRecord]) -> None: ...
    async def get(self, game_id: uuid.UUID) -> GameRecord | None: ...
    async def save(self, game: GameRecord) -> None: ...
    async def players(self, game_id: uuid.UUID) -> list[PlayerRecord]: ...
    async def list_page(self, limit: int, offset: int, status: GameStatus | None = None) -> list[GameRecord]: ...
    async def fail_running(self, reason: str) -> int: ...


class EventRepository(Protocol):
    async def append(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None: ...
    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]: ...


class ModelCallRepository(Protocol):
    async def add(self, game_id: uuid.UUID, player: str, event_seq: int, call: ModelCall) -> None: ...
    async def for_game(self, game_id: uuid.UUID) -> list[dict[str, Any]]: ...
    async def totals(self, game_id: uuid.UUID) -> CallTotals: ...


@dataclass(frozen=True, slots=True)
class Repositories:
    games: GameRepository
    events: EventRepository
    calls: ModelCallRepository
