import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class GameStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    FINISHED = "finished"
    FAILED = "failed"


@dataclass(slots=True)
class GameRecord:
    id: uuid.UUID
    seed: int
    config: dict[str, Any]
    created_at: datetime
    status: GameStatus = GameStatus.QUEUED
    winner: str | None = None
    end_reason: str | None = None
    days: int = 0
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    wall_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class PlayerRecord:
    game_id: uuid.UUID
    seat: int
    name: str
    role: str
    kind: str
    model: str | None = None


@dataclass(frozen=True, slots=True)
class CallTotals:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    failed: int = 0
    by_model: dict[str, dict[str, float]] = field(default_factory=dict)
