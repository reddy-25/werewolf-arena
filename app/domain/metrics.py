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
    polls: int = 0  # suspicion polls this player was asked
    every_turn_polls: int = 0  # polls it would have been asked with a poll after every speech
    polls_answered: int = 0
    polls_on_wolves: int = 0
    decisions: int = 0
    defaulted_actions: int = 0

    @property
    def detection(self) -> float | None:
        return self.votes_on_wolves / self.votes_cast if self.team is Team.VILLAGE and self.votes_cast else None


_DECISION_EVENTS = {"speech", "wolf_chat", "wolf_kill_proposed", "seer_result", "doctor_protected", "vote_cast"}


@dataclass(slots=True)
class GameMetrics:
    winner: Team | None
    days: int
    players: dict[str, PlayerMetrics] = field(default_factory=dict)
    poll_calls: int = 0
    every_turn_poll_calls: int = 0  # what polling after every speech would have cost in this same game

    @property
    def persuasion_measured(self) -> bool:
        """Per-speech swings exist only when every speech was followed by a poll (poll_mode=every_turn)."""
        return self.poll_calls > 0 and self.poll_calls == self.every_turn_poll_calls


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
    polled_today: list[str] = []
    for e in log:
        payload = e["payload"]
        if e["type"] in _DECISION_EVENTS and e["actor"] in metrics.players:
            metrics.players[e["actor"]].decisions += 1
        match e["type"]:
            case "speech":
                speaker_by_seq[e["seq"]] = e["actor"]
                metrics.players[e["actor"]].speeches += 1
                metrics.every_turn_poll_calls += len(polled_today)
                for poller in polled_today:
                    metrics.players[poller].every_turn_polls += 1
            case "phase_started" if payload.get("phase") == "night":
                previous = None
                polled_today = []
            case "suspicion_poll":
                answers: dict[str, str | None] = payload["answers"]
                metrics.poll_calls += len(answers)
                if payload["after_speech"] is None:
                    polled_today = list(answers)
                    metrics.every_turn_poll_calls += len(polled_today)
                for poller, target in answers.items():
                    pm = metrics.players[poller]
                    pm.decisions += 1
                    pm.polls += 1
                    pm.every_turn_polls += payload["after_speech"] is None
                    if target is not None:
                        pm.polls_answered += 1
                        pm.polls_on_wolves += roles[target] is Role.WEREWOLF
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
