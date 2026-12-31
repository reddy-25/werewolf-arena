"""A player's view of the game, derived only from the events that player is allowed to see.

Because the view is a pure function of the filtered event log, information hiding holds by construction: nothing
reaches a player (or its prompt) unless an event's visibility includes it.
"""

from dataclasses import dataclass, field

from app.domain.events import Event, EventType, Phase
from app.domain.roles import Role


@dataclass(frozen=True, slots=True)
class PlayerView:
    me: str
    role: Role
    day: int
    phase: Phase
    players: tuple[str, ...]
    alive: tuple[str, ...]
    revealed_roles: dict[str, Role]
    events: tuple[Event, ...]
    wolves: tuple[str, ...] = ()
    seer_results: dict[str, bool] = field(default_factory=dict)
    last_protected: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def dead(self) -> tuple[str, ...]:
        return tuple(p for p in self.players if p not in self.alive)


def build_view(player: str, events: list[Event], day: int, phase: Phase, notes_kept: int) -> PlayerView:
    visible = tuple(e for e in events if e.visibility.can_see(player))
    players: tuple[str, ...] = ()
    role: Role | None = None
    dead: set[str] = set()
    revealed: dict[str, Role] = {}
    wolves: tuple[str, ...] = ()
    seer_results: dict[str, bool] = {}
    last_protected: str | None = None
    notes: list[str] = []
    for e in visible:
        match e.type:
            case EventType.GAME_STARTED:
                players = tuple(e.payload["players"])
            case EventType.ROLE_ASSIGNED:
                role = Role(e.payload["role"])
            case EventType.WOLF_PACK:
                wolves = tuple(e.payload["wolves"])
            case EventType.NIGHT_DEATH:
                dead.add(e.payload["player"])
                if "role" in e.payload:
                    revealed[e.payload["player"]] = Role(e.payload["role"])
            case EventType.ELIMINATED:
                dead.add(e.payload["player"])
                revealed[e.payload["player"]] = Role(e.payload["role"])
            case EventType.SEER_RESULT:
                seer_results[e.payload["target"]] = bool(e.payload["is_wolf"])
            case EventType.DOCTOR_PROTECTED:
                last_protected = e.payload["target"]
            case EventType.NOTE:
                notes.append(e.payload["text"])
            case _:
                pass
    if role is None:
        raise ValueError(f"{player} is not in this game")
    return PlayerView(
        me=player,
        role=role,
        day=day,
        phase=phase,
        players=players,
        alive=tuple(p for p in players if p not in dead),
        revealed_roles=revealed,
        events=visible,
        wolves=wolves,
        seer_results=seer_results,
        last_protected=last_protected,
        notes=tuple(notes[-notes_kept:]) if notes_kept else (),
    )
