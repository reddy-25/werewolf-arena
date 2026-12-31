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
    tournament_id: uuid.UUID | None = None
    tournament_index: int | None = None
    lease_owner: str | None = None  # the worker process running the game (queue mode)
    lease_until: datetime | None = None  # another worker may take the game over after this


@dataclass(frozen=True, slots=True)
class PlayerRecord:
    game_id: uuid.UUID
    seat: int
    name: str
    role: str
    kind: str
    model: str | None = None
    variant: str = "baseline"


@dataclass(frozen=True, slots=True)
class CallTotals:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    failed: int = 0
    by_model: dict[str, dict[str, float]] = field(default_factory=dict)


class TournamentStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    FINISHED = "finished"
    CAPPED = "capped"  # stopped because the next game would cross the cost cap


@dataclass(slots=True)
class TournamentRecord:
    """A seeded series of games. `spec` holds the entrants, the game count and the game config, so a run can be
    resumed from the database alone."""

    id: uuid.UUID
    name: str
    seed: int
    games: int
    spec: dict[str, Any]
    created_at: datetime
    status: TournamentStatus = TournamentStatus.CREATED
    finished_at: datetime | None = None
    cost_cap_usd: float | None = None


@dataclass(frozen=True, slots=True)
class UsageRow:
    """Model calls aggregated by model, decision kind, and the provider and upstream model that served them."""

    model: str
    kind: str
    calls: int
    retries: int
    failed: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms_total: float
    provider: str = ""
    upstream: str = ""
