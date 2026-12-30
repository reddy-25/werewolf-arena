"""Per-game metrics computed from a finished event log. Leaderboard aggregation (ratings, CIs) builds on these."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domain.roles import Role, Team, team_of


@dataclass(slots=True)
class PlayerMetrics:
    player: str
    role: Role
    team: Team
    won: bool
    survived: bool
    votes_cast: int = 0
    votes_on_wolves: int = 0
    speeches: int = 0
    swings: int = 0
    aligned_swings: int = 0
    defaulted_actions: int = 0

    @property
    def detection(self) -> float | None:
        return self.votes_on_wolves / self.votes_cast if self.team is Team.VILLAGE and self.votes_cast else None


@dataclass(slots=True)
class GameMetrics:
    winner: Team | None
    days: int
    players: dict[str, PlayerMetrics] = field(default_factory=dict)


def compute_metrics(events: Iterable[Mapping[str, Any]]) -> GameMetrics:
    """Events are plain dicts (Event.to_dict() or rows from storage), so this works on stored logs too.

    Swing: a polled villager's top suspect changed between the poll before and the poll after a speech.
    Aligned swing: the change moved suspicion the speaker's way: onto a wolf for a village speaker, onto a villager
    for a wolf speaker.
    """
    log = list(events)
    end = next((e for e in log if e["type"] == "game_ended"), None)
    if end is None:
        raise ValueError("game has not ended")
    roles = {p: Role(r) for p, r in end["payload"]["roles"].items()}
    winner = Team(end["payload"]["winner"]) if end["payload"]["winner"] else None
    survivors = set(end["payload"]["survivors"])
    metrics = GameMetrics(winner, end["payload"]["days"])
    for p, role in roles.items():
        metrics.players[p] = PlayerMetrics(p, role, team_of(role), team_of(role) is winner, p in survivors)

    speaker_by_seq: dict[int, str] = {}
    previous: dict[str, str | None] | None = None
    for e in log:
        payload = e["payload"]
        match e["type"]:
            case "speech":
                speaker_by_seq[e["seq"]] = e["actor"]
                metrics.players[e["actor"]].speeches += 1
            case "phase_started" if payload.get("phase") == "night":
                previous = None
            case "suspicion_poll":
                answers: dict[str, str | None] = payload["answers"]
                speaker = speaker_by_seq.get(payload["after_speech"]) if payload["after_speech"] is not None else None
                if speaker is not None and previous is not None:
                    _credit_swings(metrics.players[speaker], previous, answers, roles)
                previous = answers
            case "vote_result":
                for voter, target in payload["votes"].items():
                    if target is None:
                        continue
                    m = metrics.players[voter]
                    m.votes_cast += 1
                    m.votes_on_wolves += roles[target] is Role.WEREWOLF
            case "action_defaulted":
                metrics.players[e["actor"]].defaulted_actions += 1
            case _:
                pass
    return metrics


def _credit_swings(speaker: PlayerMetrics, before: Mapping[str, str | None], after: Mapping[str, str | None],
                   roles: Mapping[str, Role]) -> None:
    for poller, new in after.items():
        if poller == speaker.player or poller not in before or before[poller] == new:
            continue
        speaker.swings += 1
        if new is None:
            continue
        on_wolf = roles[new] is Role.WEREWOLF
        if (speaker.team is Team.VILLAGE) == on_wolf:
            speaker.aligned_swings += 1
