from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Phase(StrEnum):
    SETUP = "setup"
    NIGHT = "night"
    DAWN = "dawn"
    DAY = "day"
    VOTE = "vote"
    GAME_OVER = "game_over"


class EventType(StrEnum):
    GAME_STARTED = "game_started"
    ROLE_ASSIGNED = "role_assigned"
    WOLF_PACK = "wolf_pack"
    PHASE_STARTED = "phase_started"
    WOLF_CHAT = "wolf_chat"
    WOLF_KILL_PROPOSED = "wolf_kill_proposed"
    WOLF_KILL_CHOSEN = "wolf_kill_chosen"
    SEER_RESULT = "seer_result"
    DOCTOR_PROTECTED = "doctor_protected"
    NIGHT_DEATH = "night_death"
    NO_DEATH = "no_death"
    SPEECH = "speech"
    SUSPICION_POLL = "suspicion_poll"
    VOTE_CAST = "vote_cast"
    VOTE_RESULT = "vote_result"
    ELIMINATED = "eliminated"
    NOTE = "note"
    ACTION_DEFAULTED = "action_defaulted"
    GAME_ENDED = "game_ended"


class Audience(StrEnum):
    PUBLIC = "public"
    PLAYERS = "players"  # only the players named in Visibility.players
    NOBODY = "nobody"  # measurement and audit events: replay and metrics only


@dataclass(frozen=True, slots=True)
class Visibility:
    audience: Audience
    players: frozenset[str] = frozenset()

    @staticmethod
    def public() -> "Visibility":
        return Visibility(Audience.PUBLIC)

    @staticmethod
    def only(*players: str) -> "Visibility":
        return Visibility(Audience.PLAYERS, frozenset(players))

    @staticmethod
    def nobody() -> "Visibility":
        return Visibility(Audience.NOBODY)

    def can_see(self, player: str) -> bool:
        if self.audience is Audience.PUBLIC:
            return True
        return self.audience is Audience.PLAYERS and player in self.players

    def to_dict(self) -> dict[str, Any]:
        return {"audience": self.audience.value, "players": sorted(self.players)}

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Visibility":
        return Visibility(Audience(data["audience"]), frozenset(data.get("players", [])))


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    day: int
    phase: Phase
    type: EventType
    visibility: Visibility
    actor: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "day": self.day,
            "phase": self.phase.value,
            "type": self.type.value,
            "actor": self.actor,
            "visibility": self.visibility.to_dict(),
            "payload": self.payload,
        }
