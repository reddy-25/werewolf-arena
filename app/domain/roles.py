from enum import StrEnum


class Role(StrEnum):
    WEREWOLF = "werewolf"
    SEER = "seer"
    DOCTOR = "doctor"
    VILLAGER = "villager"


class Team(StrEnum):
    WOLVES = "wolves"
    VILLAGE = "village"


def team_of(role: Role) -> Team:
    return Team.WOLVES if role is Role.WEREWOLF else Team.VILLAGE


STANDARD_SEVEN: tuple[Role, ...] = (
    Role.WEREWOLF,
    Role.WEREWOLF,
    Role.SEER,
    Role.DOCTOR,
    Role.VILLAGER,
    Role.VILLAGER,
    Role.VILLAGER,
)

DEFAULT_NAMES: tuple[str, ...] = ("Ada", "Ben", "Cleo", "Dev", "Eli", "Fay", "Gus", "Hana", "Ivo", "Jun")
