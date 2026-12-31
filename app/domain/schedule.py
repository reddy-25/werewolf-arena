"""Balanced tournament schedules.

The configured roles are laid out as slots (for the standard game: wolf, wolf, seer, doctor, villager x3). In game g,
slot r is played by entrant (r + g) mod M. Over any M consecutive games every entrant plays every slot exactly once,
so each entrant gets the same number of wolf, seer, doctor and villager seats. With M >= 2 the two wolves are always
different entrants. The slots are then shuffled over the seats with a seed derived from the tournament seed and the
game index, so neither a seat name nor the voting order is tied to a role.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.errors import ConfigError
from app.domain.roles import Role


@dataclass(frozen=True, slots=True)
class SeatAssignment:
    entrant: str
    role: Role


def balanced_seats(entrants: Sequence[str], roles: Sequence[Role], index: int, seed: int) -> list[SeatAssignment]:
    if not entrants:
        raise ConfigError("a tournament needs at least one entrant")
    if len(set(entrants)) != len(entrants):
        raise ConfigError("entrants must be unique")
    m = len(entrants)
    slots = [SeatAssignment(entrants[(r + index) % m], role) for r, role in enumerate(roles)]
    random.Random(seed * 1_000_003 + index).shuffle(slots)
    return slots


def is_balanced(entrants: Sequence[str], games: int) -> bool:
    """Role counts per entrant are exactly equal when the game count is a multiple of the entrant count."""
    return games % len(entrants) == 0
