"""Deterministic Werewolf rules engine.

The game script is a generator: it yields a DecisionRequest, receives the validated action, and emits events. That keeps
the rules readable top to bottom while the engine itself stays pure (no I/O, no clock) and fully reproducible from a
seed plus the sequence of submitted actions.
"""

import random
from collections import Counter
from collections.abc import Generator, Sequence
from dataclasses import dataclass
from typing import Any

from app.domain.actions import (
    ACTION_ADAPTER,
    Action,
    DecisionKind,
    DecisionRequest,
    Inspect,
    Kill,
    Protect,
    Speak,
    Suspect,
    Vote,
)
from app.domain.config import GameConfig, PollMode, RevealOnDeath
from app.domain.errors import ConfigError, GameOverError, InvalidActionError
from app.domain.events import Event, EventType, Phase, Visibility
from app.domain.roles import Role, Team, team_of
from app.domain.view import PlayerView, build_view

Script = Generator[DecisionRequest, Action, None]


@dataclass(frozen=True, slots=True)
class GameResult:
    winner: Team | None
    reason: str
    days: int


class GameEngine:
    def __init__(self, names: Sequence[str], config: GameConfig, seed: int,
                 roles: Sequence[Role] | None = None) -> None:
        """`roles` fixes the role of each seat (tournaments balance roles across models); by default the seeded RNG
        shuffles config.roles over the seats."""
        if len(set(names)) != len(names):
            raise ConfigError("player names must be unique")
        config.validate(len(names))
        self.config = config
        self.seed = seed
        self._rng = random.Random(seed)
        if roles is None:
            roles = list(config.roles)
            self._rng.shuffle(roles)
        elif sorted(roles) != sorted(config.roles):
            raise ConfigError("the seat roles must be a permutation of the configured roles")
        self.names: tuple[str, ...] = tuple(names)
        self.roles: dict[str, Role] = dict(zip(names, roles, strict=True))
        self.alive: list[str] = list(names)
        self.events: list[Event] = []
        # Every applied action in order. Seed + roles + this log replay the game exactly (see replay()).
        self.actions: list[dict[str, Any]] = []
        self.phase = Phase.SETUP
        self.day = 0
        self.result: GameResult | None = None
        self._doctor_last: str | None = None
        self._inspected: set[str] = set()
        self._script: Script = self._run()
        self._pending: DecisionRequest | None = next(self._script)

    # ---- public API -------------------------------------------------------------------------------------------------

    @property
    def pending(self) -> DecisionRequest | None:
        return self._pending

    @property
    def is_over(self) -> bool:
        return self._pending is None

    def view(self, player: str) -> PlayerView:
        return build_view(player, self.events, self.day, self.phase, self.config.notes_kept)

    def validate(self, action: Action) -> str | None:
        """Return a player-facing error message, or None if the action is legal for the pending request."""
        req = self._pending
        if req is None:
            return "the game is over"
        if action.type != req.action_type:
            return f"expected an action of type '{req.action_type}', got '{action.type}'"
        if isinstance(action, Speak):
            return None if action.text.strip() else "text must not be empty"
        target: str | None = getattr(action, "target", None)
        if target is None:
            return None if req.allow_none else f"target is required; choose one of {list(req.options)}"
        if target not in req.options:
            return f"'{target}' is not a valid target; choose one of {list(req.options)}"
        return None

    def submit(self, action: Action) -> list[Event]:
        if self._pending is None:
            raise GameOverError("the game is over")
        error = self.validate(action)
        if error is not None:
            raise InvalidActionError(error)
        start = len(self.events)
        self._apply(action, defaulted=None)
        return self.events[start:]

    def _apply(self, action: Action, defaulted: str | None) -> None:
        assert self._pending is not None
        self.actions.append({"player": self._pending.player, "action": action.model_dump(), "defaulted": defaulted})
        if action.notes and action.notes.strip():
            self._emit(EventType.NOTE, Visibility.only(self._pending.player), self._pending.player,
                       {"text": _cap_words(action.notes.strip(), 40)[0]})
        try:
            self._pending = self._script.send(action)
        except StopIteration:
            self._pending = None

    def default_action(self) -> Action:
        """The safe fallback when a player cannot produce a valid action. Random choices use the seeded RNG."""
        req = self._pending
        if req is None:
            raise GameOverError("the game is over")
        match req.kind:
            case DecisionKind.SPEAK | DecisionKind.WOLF_CHAT:
                return Speak(text="I pass.")
            case DecisionKind.VOTE:
                return Vote(target=None)
            case DecisionKind.SUSPECT:
                return Suspect(target=None)
            case DecisionKind.KILL:
                return Kill(target=self._rng.choice(req.options))
            case DecisionKind.INSPECT:
                return Inspect(target=self._rng.choice(req.options))
            case DecisionKind.PROTECT:
                return Protect(target=self._rng.choice(req.options))

    def submit_default(self, reason: str) -> list[Event]:
        req = self._pending
        if req is None:
            raise GameOverError("the game is over")
        start = len(self.events)
        action = self.default_action()
        self._emit(EventType.ACTION_DEFAULTED, Visibility.nobody(), req.player,
                   {"kind": req.kind.value, "reason": reason, "action": action.model_dump()})
        self._apply(action, defaulted=reason)
        return self.events[start:]

    def replay(self, actions: Sequence[dict[str, Any]]) -> None:
        """Re-apply a stored action log to a fresh engine with the same seed and roles. Defaults are recomputed from
        the seeded RNG, so they come out the same as in the original game."""
        for entry in actions:
            if self._pending is None or entry["player"] != self._pending.player:
                raise InvalidActionError(f"replay diverged at action {len(self.actions)}")
            if entry["defaulted"] is not None:
                self.submit_default(entry["defaulted"])
            else:
                self.submit(ACTION_ADAPTER.validate_python(entry["action"]))

    # ---- the rules --------------------------------------------------------------------------------------------------

    def _run(self) -> Script:
        self._emit(EventType.GAME_STARTED, Visibility.public(), None, {
            "players": list(self.names),
            "roles_in_play": dict(Counter(r.value for r in self.config.roles)),
            "discussion_rounds": self.config.discussion_rounds,
            "word_cap": self.config.word_cap,
            "reveal_on_death": self.config.reveal_on_death.value,
        })
        for name in self.names:
            self._emit(EventType.ROLE_ASSIGNED, Visibility.only(name), name, {"role": self.roles[name].value})
        wolves = [n for n in self.names if self.roles[n] is Role.WEREWOLF]
        self._emit(EventType.WOLF_PACK, Visibility.only(*wolves), None, {"wolves": wolves})

        while True:
            self.day += 1
            yield from self._night()
            if self._finished():
                return
            yield from self._discussion()
            yield from self._vote()
            if self._finished():
                return
            if self.day >= self.config.max_days:
                self._end(None, f"no winner after {self.config.max_days} days")
                return

    def _night(self) -> Script:
        self._set_phase(Phase.NIGHT)
        wolves = self._living(Role.WEREWOLF)
        pack = Visibility.only(*wolves)
        if len(wolves) > 1:
            for rnd in range(1, self.config.wolf_chat_rounds + 1):
                for wolf in wolves:
                    action = yield self._request(wolf, DecisionKind.WOLF_CHAT, round=rnd, word_cap=self.config.word_cap)
                    assert isinstance(action, Speak)
                    text, truncated = _cap_words(action.text, self.config.word_cap)
                    self._emit(EventType.WOLF_CHAT, pack, wolf, {"text": text, "round": rnd, "truncated": truncated})

        prey = tuple(n for n in self.alive if self.roles[n] is not Role.WEREWOLF)
        proposals: dict[str, str] = {}
        for wolf in wolves:
            action = yield self._request(wolf, DecisionKind.KILL, options=prey)
            proposals[wolf] = _target(action)
            self._emit(EventType.WOLF_KILL_PROPOSED, pack, wolf, {"target": proposals[wolf]})
        victim = self._plurality(list(proposals.values()))
        self._emit(EventType.WOLF_KILL_CHOSEN, pack, None, {"target": victim, "proposals": proposals})

        for seer in self._living(Role.SEER):
            options = tuple(n for n in self.alive if n != seer and n not in self._inspected)
            if options:
                action = yield self._request(seer, DecisionKind.INSPECT, options=options)
                target = _target(action)
                self._inspected.add(target)
                self._emit(EventType.SEER_RESULT, Visibility.only(seer), seer,
                           {"target": target, "is_wolf": self.roles[target] is Role.WEREWOLF})

        protected: str | None = None
        doctors = self._living(Role.DOCTOR)
        for doctor in doctors:
            options = tuple(n for n in self.alive if self.config.doctor_can_repeat or n != self._doctor_last)
            action = yield self._request(doctor, DecisionKind.PROTECT, options=options)
            protected = _target(action)
            self._emit(EventType.DOCTOR_PROTECTED, Visibility.only(doctor), doctor, {"target": protected})
        self._doctor_last = protected if doctors else None

        self._set_phase(Phase.DAWN)
        if victim == protected:
            self._emit(EventType.NO_DEATH, Visibility.public(), None, {})
        else:
            self.alive.remove(victim)
            death: dict[str, Any] = {"player": victim}
            if self.config.reveal_on_death is RevealOnDeath.ALL:
                death["role"] = self.roles[victim].value
            self._emit(EventType.NIGHT_DEATH, Visibility.public(), None, death)

    def _discussion(self) -> Script:
        self._set_phase(Phase.DAY)
        if self.config.poll_mode is not PollMode.OFF:
            yield from self._poll(after_speech=None)
        for rnd in range(1, self.config.discussion_rounds + 1):
            order = list(self.alive)
            self._rng.shuffle(order)
            self._emit(EventType.PHASE_STARTED, Visibility.public(), None,
                       {"phase": Phase.DAY.value, "round": rnd, "order": order})
            for speaker in order:
                action = yield self._request(speaker, DecisionKind.SPEAK, round=rnd, word_cap=self.config.word_cap)
                assert isinstance(action, Speak)
                text, truncated = _cap_words(action.text, self.config.word_cap)
                speech = self._emit(EventType.SPEECH, Visibility.public(), speaker,
                                    {"text": text, "round": rnd, "truncated": truncated})
                if self.config.poll_mode is PollMode.EVERY_TURN:
                    yield from self._poll(after_speech=speech.seq)

    def _poll(self, after_speech: int | None) -> Script:
        # Only the village is polled: wolves know the answer, so their "suspicion" carries no signal.
        answers: dict[str, str | None] = {}
        for poller in [n for n in self.alive if team_of(self.roles[n]) is Team.VILLAGE]:
            options = tuple(n for n in self.alive if n != poller)
            action = yield self._request(poller, DecisionKind.SUSPECT, options=options, allow_none=True)
            answers[poller] = getattr(action, "target", None)
        self._emit(EventType.SUSPICION_POLL, Visibility.nobody(), None, {"after_speech": after_speech, "answers": answers})

    def _vote(self) -> Script:
        self._set_phase(Phase.VOTE)
        votes: dict[str, str | None] = {}
        for voter in list(self.alive):
            options = tuple(n for n in self.alive if n != voter)
            action = yield self._request(voter, DecisionKind.VOTE, options=options, allow_none=True)
            votes[voter] = getattr(action, "target", None)
            # Votes stay private until everyone has voted, so voting in seat order is still a simultaneous vote.
            self._emit(EventType.VOTE_CAST, Visibility.only(voter), voter, {"target": votes[voter]})
        tally = Counter(t for t in votes.values() if t is not None)
        ranked = tally.most_common()
        tie = len(ranked) > 1 and ranked[0][1] == ranked[1][1]
        eliminated = ranked[0][0] if ranked and not tie else None
        self._emit(EventType.VOTE_RESULT, Visibility.public(), None,
                   {"votes": votes, "tally": dict(tally), "eliminated": eliminated, "tie": tie})
        if eliminated is not None:
            self.alive.remove(eliminated)
            self._emit(EventType.ELIMINATED, Visibility.public(), eliminated,
                       {"player": eliminated, "role": self.roles[eliminated].value})

    # ---- helpers ----------------------------------------------------------------------------------------------------

    def _finished(self) -> bool:
        wolves = sum(team_of(self.roles[n]) is Team.WOLVES for n in self.alive)
        village = len(self.alive) - wolves
        if wolves == 0:
            self._end(Team.VILLAGE, "all werewolves are dead")
        elif wolves >= village:
            self._end(Team.WOLVES, "werewolves equal or outnumber the village")
        return self.result is not None

    def _end(self, winner: Team | None, reason: str) -> None:
        self.result = GameResult(winner, reason, self.day)
        self._set_phase(Phase.GAME_OVER, announce=False)
        self._emit(EventType.GAME_ENDED, Visibility.public(), None, {
            "winner": winner.value if winner else None,
            "reason": reason,
            "days": self.day,
            "roles": {n: r.value for n, r in self.roles.items()},
            "survivors": list(self.alive),
        })

    def _plurality(self, choices: list[str]) -> str:
        tally = Counter(choices).most_common()
        best = [name for name, count in tally if count == tally[0][1]]
        return best[0] if len(best) == 1 else self._rng.choice(sorted(best))

    def _living(self, role: Role) -> list[str]:
        return [n for n in self.alive if self.roles[n] is role]

    def _request(self, player: str, kind: DecisionKind, **kwargs: Any) -> DecisionRequest:
        return DecisionRequest(player=player, kind=kind, day=self.day, **kwargs)

    def _set_phase(self, phase: Phase, announce: bool = True) -> None:
        self.phase = phase
        if announce:
            self._emit(EventType.PHASE_STARTED, Visibility.public(), None, {"phase": phase.value})

    def _emit(self, type_: EventType, visibility: Visibility, actor: str | None, payload: dict[str, Any]) -> Event:
        event = Event(len(self.events), self.day, self.phase, type_, visibility, actor, payload)
        self.events.append(event)
        return event


def _target(action: Action) -> str:
    target = getattr(action, "target", None)
    if not isinstance(target, str):
        raise InvalidActionError("target is required")
    return target


def _cap_words(text: str, cap: int) -> tuple[str, bool]:
    words = text.split()
    if len(words) <= cap:
        return " ".join(words), False
    return " ".join(words[:cap]) + " …", True
