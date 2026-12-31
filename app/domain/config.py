from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.domain.errors import ConfigError
from app.domain.roles import STANDARD_SEVEN, Role


class RevealOnDeath(StrEnum):
    """Which deaths reveal the dead player's role to everyone."""

    ALL = "all"  # classic rules: night kills and vote eliminations both reveal the role
    VOTES_ONLY = "votes_only"  # night victims stay unknown; only a vote elimination reveals the role


class PollMode(StrEnum):
    """When living village players answer the private "who do you suspect most?" poll."""

    EVERY_TURN = "every_turn"  # before the first speech and after every speech: per-speech persuasion swings
    DAY_START = "day_start"  # once at the start of each day: suspicion accuracy only, far fewer calls
    OFF = "off"


@dataclass(frozen=True, slots=True)
class GameConfig:
    roles: tuple[Role, ...] = STANDARD_SEVEN
    discussion_rounds: int = 2
    word_cap: int = 60
    wolf_chat_rounds: int = 1
    max_days: int = 10
    poll_mode: PollMode = PollMode.DAY_START
    reveal_on_death: RevealOnDeath = RevealOnDeath.ALL
    notes_kept: int = 8
    doctor_can_repeat: bool = False
    extra: dict[str, str] = field(default_factory=dict)

    def validate(self, player_count: int) -> None:
        if player_count != len(self.roles):
            raise ConfigError(f"{player_count} players for {len(self.roles)} roles")
        wolves = sum(r is Role.WEREWOLF for r in self.roles)
        if not 0 < wolves < player_count - wolves:
            raise ConfigError("wolves must be at least one and fewer than the village")
        if self.discussion_rounds < 1 or self.word_cap < 5 or self.max_days < 1:
            raise ConfigError("discussion_rounds >= 1, word_cap >= 5 and max_days >= 1 are required")

    def to_dict(self) -> dict[str, Any]:
        return {
            "roles": [r.value for r in self.roles],
            "discussion_rounds": self.discussion_rounds,
            "word_cap": self.word_cap,
            "wolf_chat_rounds": self.wolf_chat_rounds,
            "max_days": self.max_days,
            "poll_mode": self.poll_mode.value,
            "reveal_on_death": self.reveal_on_death.value,
            "notes_kept": self.notes_kept,
            "doctor_can_repeat": self.doctor_can_repeat,
            "extra": dict(self.extra),
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "GameConfig":
        known = {k: v for k, v in data.items() if k in GameConfig.__dataclass_fields__}
        if "roles" in known:
            known["roles"] = tuple(Role(r) for r in known["roles"])
        if "poll_mode" in known:
            known["poll_mode"] = PollMode(known["poll_mode"])
        if "reveal_on_death" in known:
            known["reveal_on_death"] = RevealOnDeath(known["reveal_on_death"])
        return GameConfig(**known)
