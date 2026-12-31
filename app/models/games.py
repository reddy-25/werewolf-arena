import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.config import PollMode, RevealOnDeath
from app.domain.roles import STANDARD_SEVEN


class PlayerSpecIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["random", "llm", "human"] = "random"
    model: str | None = Field(default=None, examples=["ollama/qwen3:4b"])
    variant: str = Field(default="baseline", description="Prompt variant: baseline, strategist or evidence.")

    @model_validator(mode="after")
    def _model_for_llm(self) -> "PlayerSpecIn":
        if self.kind == "llm" and not self.model:
            raise ValueError("model is required for an llm player")
        return self


class CreateGameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    players: list[PlayerSpecIn] = Field(min_length=len(STANDARD_SEVEN), max_length=len(STANDARD_SEVEN))
    seed: int | None = Field(default=None, ge=0)
    discussion_rounds: int = Field(default=2, ge=1, le=4)
    word_cap: int = Field(default=60, ge=10, le=200)
    max_days: int = Field(default=10, ge=1, le=20)
    poll_mode: PollMode = PollMode.DAY_START
    reveal_on_death: RevealOnDeath = RevealOnDeath.ALL


class PlayerOut(BaseModel):
    seat: int
    name: str
    kind: str
    model: str | None
    variant: str
    role: str | None = Field(description="Hidden until the game has finished.")


class GameOut(BaseModel):
    id: uuid.UUID
    status: str
    seed: int
    winner: str | None
    end_reason: str | None
    days: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    model_calls: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    wall_ms: float
    config: dict[str, Any]


class HumanSeatOut(BaseModel):
    name: str
    token: str = Field(description="Secret for this seat's WebSocket; share it only with that player.")
    ws_path: str


class CreateGameOut(GameOut):
    human_seats: list[HumanSeatOut] = []


class GameDetailOut(GameOut):
    players: list[PlayerOut]


class GameListOut(BaseModel):
    items: list[GameOut]
    limit: int
    offset: int


class EventOut(BaseModel):
    seq: int
    day: int
    phase: str
    type: str
    actor: str | None
    visibility: dict[str, Any]
    payload: dict[str, Any]


class GameLogOut(BaseModel):
    game: GameDetailOut
    events: list[EventOut]
