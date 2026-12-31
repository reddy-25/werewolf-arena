import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.config import PollMode, RevealOnDeath


class CreateTournamentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    entrants: list[str] = Field(min_length=1, max_length=7, examples=[["ollama/qwen3:4b", "ollama/gemma3:4b", "random"]])
    games: int = Field(ge=1, le=500)
    seed: int = Field(default=1, ge=0)
    discussion_rounds: int = Field(default=2, ge=1, le=4)
    word_cap: int = Field(default=60, ge=10, le=200)
    max_days: int = Field(default=10, ge=1, le=20)
    poll_mode: PollMode = PollMode.DAY_START
    reveal_on_death: RevealOnDeath = RevealOnDeath.ALL
    cost_cap_usd: float | None = Field(default=None, gt=0, description="Stop before the spend would cross this.")


class TournamentOut(BaseModel):
    id: uuid.UUID
    name: str
    seed: int
    games: int
    status: str
    entrants: list[str]
    config: dict[str, Any]
    created_at: datetime
    finished_at: datetime | None
    finished_games: int
    remaining_games: int
    failed_attempts: int
    cost_cap_usd: float | None
    spent_usd: float
