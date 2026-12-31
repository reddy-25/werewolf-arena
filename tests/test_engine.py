import random

import pytest

from app.domain.actions import DecisionKind, Kill, Protect, Speak, Vote
from app.domain.config import PollMode, RevealOnDeath
from app.domain.engine import GameEngine
from app.domain.errors import ConfigError, GameOverError, InvalidActionError
from app.domain.events import EventType
from app.domain.roles import Role, Team
from app.services.scripted import random_action

from .helpers import NAMES, by_role, drive, kill_target_and_protect, new_engine

HIDDEN_FROM_VILLAGERS = {
    EventType.WOLF_PACK, EventType.WOLF_CHAT, EventType.WOLF_KILL_PROPOSED, EventType.WOLF_KILL_CHOSEN,
    EventType.SEER_RESULT, EventType.DOCTOR_PROTECTED, EventType.SUSPICION_POLL, EventType.ACTION_DEFAULTED,
}


def test_phases_follow_night_dawn_day_vote_until_the_end():
    engine = drive(new_engine(seed=3))
    phases = [e.payload["phase"] for e in engine.events if e.type is EventType.PHASE_STARTED and "round" not in e.payload]
    cycle = ["night", "dawn", "day", "vote"]
    assert phases == [cycle[i % 4] for i in range(len(phases))]
    assert engine.events[-1].type is EventType.GAME_ENDED
    assert engine.is_over and engine.result is not None


def test_first_decision_is_wolf_chat_and_the_day_has_two_rounds_of_every_living_player():
    engine = new_engine(seed=5)
    assert engine.pending is not None
    assert engine.pending.kind is DecisionKind.WOLF_CHAT
    assert engine.roles[engine.pending.player] is Role.WEREWOLF
    drive(engine)
    day1 = [e for e in engine.events if e.type is EventType.SPEECH and e.day == 1]
    alive_on_day1 = len(NAMES) - sum(e.type is EventType.NIGHT_DEATH and e.day == 1 for e in engine.events)
    assert len(day1) == 2 * alive_on_day1
    assert {e.payload["round"] for e in day1} == {1, 2}


@pytest.mark.parametrize("seed", range(25))
def test_villagers_never_see_wolf_chat_or_other_private_events(seed):
    engine = drive(new_engine(seed=seed), lambda req, view, eng: Speak(text="secret plan", notes=f"note by {req.player}")
                   if req.kind is DecisionKind.WOLF_CHAT else None, rng_seed=seed)
    for villager in by_role(engine, Role.VILLAGER):
        view = engine.view(villager)
        assert not [e for e in view.events if e.type in HIDDEN_FROM_VILLAGERS]
        assert all(e.actor == villager for e in view.events if e.type in (EventType.NOTE, EventType.VOTE_CAST))
        assert [e.payload["role"] for e in view.events if e.type is EventType.ROLE_ASSIGNED] == ["villager"]
        assert view.wolves == () and view.seer_results == {}
    wolf = by_role(engine, Role.WEREWOLF)[0]
    assert any(e.type is EventType.WOLF_CHAT for e in engine.view(wolf).events)
    assert set(engine.view(wolf).wolves) == set(by_role(engine, Role.WEREWOLF))


def test_seer_learns_the_truth_about_inspected_players():
    engine = drive(new_engine(seed=11))
    seer = by_role(engine, Role.SEER)[0]
    results = engine.view(seer).seer_results
    assert results
    assert all(is_wolf == (engine.roles[p] is Role.WEREWOLF) for p, is_wolf in results.items())


def test_doctor_protecting_the_wolves_target_saves_them():
    engine = new_engine(seed=2)
    victim = by_role(engine, Role.VILLAGER)[0]
    policy = kill_target_and_protect(lambda e: victim)
    while engine.pending is not None and engine.phase.value != "day":
        req = engine.pending
        engine.submit(policy(req, engine.view(req.player), engine) or _first_legal(req))
    assert any(e.type is EventType.NO_DEATH for e in engine.events)
    assert victim in engine.alive and len(engine.alive) == 7


@pytest.mark.parametrize("reveal", list(RevealOnDeath))
def test_unprotected_target_dies_and_role_is_revealed_only_under_reveal_all(reveal):
    engine = new_engine(seed=2, reveal_on_death=reveal)
    victim, doctor = by_role(engine, Role.VILLAGER)[0], by_role(engine, Role.DOCTOR)[0]
    while engine.pending is not None and engine.phase.value != "day":
        req = engine.pending
        if req.kind is DecisionKind.KILL:
            engine.submit(Kill(target=victim))
        elif req.kind is DecisionKind.PROTECT:
            engine.submit(Protect(target=doctor))
        else:
            engine.submit(_first_legal(req))
    death = next(e for e in engine.events if e.type is EventType.NIGHT_DEATH)
    assert victim not in engine.alive
    seen_by_doctor = engine.view(doctor).revealed_roles
    if reveal is RevealOnDeath.ALL:
        assert death.payload == {"player": victim, "role": "villager"} and seen_by_doctor == {victim: Role.VILLAGER}
    else:
        assert death.payload == {"player": victim} and seen_by_doctor == {}


@pytest.mark.parametrize(("mode", "per_day"), [(PollMode.OFF, 0), (PollMode.DAY_START, 1), (PollMode.EVERY_TURN, None)])
def test_poll_mode_sets_how_often_the_village_is_polled(mode, per_day):
    engine = drive(new_engine(seed=4, poll_mode=mode))
    for day in range(1, engine.day + 1):
        polls = [e for e in engine.events if e.type is EventType.SUSPICION_POLL and e.day == day]
        speeches = sum(e.type is EventType.SPEECH and e.day == day for e in engine.events)
        if speeches:
            assert len(polls) == (speeches + 1 if per_day is None else per_day)


def test_doctor_cannot_protect_the_same_player_two_nights_running():
    engine = new_engine(seed=4)
    doctor = by_role(engine, Role.DOCTOR)[0]
    protected: list[str] = []
    while engine.pending is not None and len(protected) < 2:
        req = engine.pending
        if req.kind is DecisionKind.PROTECT:
            if protected:
                assert protected[-1] not in req.options
            action = Protect(target=doctor if doctor in req.options else req.options[0])
            protected.append(action.target)
            engine.submit(action)
        elif req.kind is DecisionKind.VOTE:
            engine.submit(Vote(target=None))
        else:
            engine.submit(_first_legal(req))


def test_village_wins_when_the_last_wolf_is_voted_out():
    def vote_wolves(req, view, engine):
        if req.kind is DecisionKind.VOTE:
            wolves = [w for w in by_role(engine, Role.WEREWOLF) if w in req.options]
            return Vote(target=wolves[0] if wolves else None)
        return None

    engine = drive(new_engine(seed=8), vote_wolves)
    assert engine.result is not None and engine.result.winner is Team.VILLAGE
    assert not [n for n in engine.alive if engine.roles[n] is Role.WEREWOLF]
    assert engine.events[-1].payload["winner"] == "village"


def test_wolves_win_at_parity_and_the_game_stops_immediately():
    def village_abstains(req, view, engine):
        if req.kind is DecisionKind.VOTE:
            return Vote(target=None)
        if req.kind is DecisionKind.PROTECT:
            wolves = by_role(engine, Role.WEREWOLF)
            return Protect(target=next(o for o in req.options if o in wolves or o == req.player))
        return None

    engine = drive(new_engine(seed=9), village_abstains)
    assert engine.result is not None and engine.result.winner is Team.WOLVES
    wolves_alive = sum(engine.roles[n] is Role.WEREWOLF for n in engine.alive)
    assert wolves_alive == 2 and len(engine.alive) == 4  # 7 -> 6 -> 5 -> 4 over three nights
    with pytest.raises(GameOverError):
        engine.submit(Vote(target=None))


def test_tied_vote_eliminates_nobody():
    engine = new_engine(seed=6)
    a, b = NAMES[0], NAMES[1]
    ballots = {a: b, b: a, NAMES[2]: a, NAMES[3]: b, NAMES[4]: a, NAMES[5]: b, NAMES[6]: None}
    victim = by_role(engine, Role.VILLAGER)[0]
    save = kill_target_and_protect(lambda e: victim)
    while not any(e.type is EventType.VOTE_RESULT for e in engine.events):
        req = engine.pending
        assert req is not None
        action = Vote(target=ballots[req.player]) if req.kind is DecisionKind.VOTE else save(req, engine.view(req.player), engine)
        engine.submit(action or _first_legal(req))
    result = next(e for e in engine.events if e.type is EventType.VOTE_RESULT)
    assert result.payload["tally"] == {a: 3, b: 3}
    assert result.payload["tie"] is True and result.payload["eliminated"] is None
    assert len(engine.alive) == 7 and not any(e.type is EventType.ELIMINATED for e in engine.events)


def test_no_winner_after_max_days():
    engine = new_engine(seed=1, max_days=1)
    victim = by_role(engine, Role.VILLAGER)[0]
    save = kill_target_and_protect(lambda e: victim)
    drive(engine, lambda req, view, eng: Vote(target=None) if req.kind is DecisionKind.VOTE else save(req, view, eng))
    assert engine.result is not None and engine.result.winner is None and engine.result.days == 1


def test_illegal_actions_are_rejected_without_changing_state():
    engine = new_engine(seed=1)
    req = engine.pending
    assert req is not None
    before = len(engine.events)
    with pytest.raises(InvalidActionError, match="expected an action of type 'speak'"):
        engine.submit(Vote(target=None))
    with pytest.raises(InvalidActionError, match="must not be empty"):
        engine.submit(Speak(text="   "))
    while engine.pending is not None and engine.pending.kind is not DecisionKind.KILL:
        engine.submit(_first_legal(engine.pending))
    wolf = by_role(engine, Role.WEREWOLF)[0]
    with pytest.raises(InvalidActionError, match="not a valid target"):
        engine.submit(Kill(target=wolf))
    assert engine.pending is not None and engine.pending.kind is DecisionKind.KILL
    assert all(e.type is not EventType.WOLF_KILL_PROPOSED for e in engine.events[before:])


def test_speeches_are_capped_at_the_word_limit():
    engine = new_engine(seed=1, word_cap=10)
    drive(engine, lambda req, view, eng: Speak(text="word " * 50) if req.kind is DecisionKind.SPEAK else None)
    speech = next(e for e in engine.events if e.type is EventType.SPEECH)
    assert speech.payload["truncated"] is True and len(speech.payload["text"].split()) == 11  # 10 words + ellipsis


def test_same_seed_same_game_and_different_seed_different_game():
    def log(seed):
        return [e.to_dict() for e in drive(new_engine(seed=seed), rng_seed=seed).events]

    assert log(42) == log(42)
    assert log(42) != log(43)


def test_unplayable_config_is_rejected():
    with pytest.raises(ConfigError):
        new_engine(roles=(Role.WEREWOLF, Role.WEREWOLF, Role.VILLAGER, Role.VILLAGER, Role.SEER, Role.DOCTOR, Role.WEREWOLF, Role.WEREWOLF))


def _first_legal(req):
    return random_action(req, random.Random(0))


def test_replaying_the_action_log_rebuilds_the_same_game():
    original = new_engine(seed=8)
    rng = random.Random(1)
    while original.pending is not None:
        if original.pending.kind is DecisionKind.KILL and rng.random() < 0.5:
            original.submit_default("model gave up")  # defaults use the engine RNG and must replay identically
        else:
            original.submit(random_action(original.pending, rng))
    copy = GameEngine(NAMES, original.config, 8)
    copy.replay(original.actions)
    assert [e.to_dict() for e in copy.events] == [e.to_dict() for e in original.events]
    assert copy.result == original.result
