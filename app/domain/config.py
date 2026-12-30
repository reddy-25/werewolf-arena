from dataclasses import dataclass, field

from app.domain.errors import ConfigError
from app.domain.roles import STANDARD_SEVEN, Role


@dataclass(frozen=True, slots=True)
class GameConfig:
    roles: tuple[Role, ...] = STANDARD_SEVEN
    discussion_rounds: int = 2
    word_cap: int = 60
    wolf_chat_rounds: int = 1
    max_days: int = 10
    persuasion_polls: bool = True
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
