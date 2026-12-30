import uuid

from app.domain.actions import DecisionKind, Speak
from app.domain.events import EventType
from app.domain.roles import Role
from app.llm.base import Completion, LLMError
from app.repositories.records import GameRecord
from app.services.llm_player import LLMPlayer, parse_action
from app.services.prompts import PromptBuilder
from app.services.scripted import RandomPlayer

from .conftest import fixed_clock
from .helpers import NAMES, by_role, new_engine


class FakeLLM:
    """Replies from a queue; once empty, answers every request with its first legal option."""

    def __init__(self, replies: list[str | Exception] | None = None) -> None:
        self.replies = list(replies or [])
        self.requests: list[tuple[list, dict]] = []

    async def complete(self, model, messages, *, json_schema=None, temperature=0.7, seed=None, max_tokens=400):
        self.requests.append((messages, json_schema))
        reply = self.replies.pop(0) if self.replies else _legal(json_schema)
        if isinstance(reply, Exception):
            raise reply
        return Completion(reply, model, "fake", 100, 10, 5.0, 0.001)


def _legal(schema) -> str:
    kind = schema["properties"]["type"]["const"]
    if kind == "speak":
        return '{"type": "speak", "text": "I am watching everyone.", "notes": "stay calm"}'
    target = next((t for t in schema["properties"]["target"]["enum"] if t is not None), None)
    return f'{{"type": "{kind}", "target": "{target}"}}'


def test_parse_action_accepts_fenced_json_and_reports_schema_errors():
    engine = new_engine(seed=1)
    req = engine.pending
    assert parse_action('```json\n{"type": "speak", "text": "hi"}\n```', req) == (Speak(text="hi"), None)
    assert parse_action("no json here", req)[1] == "the reply contained no JSON object"
    action, error = parse_action('{"type": "speak"}', req)
    assert action is None and "text" in error


def test_request_schema_limits_targets_to_legal_options():
    engine = new_engine(seed=1)
    while engine.pending.kind is not DecisionKind.KILL:
        engine.submit(Speak(text="hm"))
    schema = engine.pending.json_schema()
    assert schema["properties"]["target"]["enum"] == list(engine.pending.options)
    assert not set(by_role(engine, Role.WEREWOLF)) & set(schema["properties"]["target"]["enum"])


async def test_invalid_reply_is_retried_with_the_error_in_context():
    engine = new_engine(seed=1)
    req = engine.pending
    llm = FakeLLM(["I refuse to answer in JSON", '{"type": "speak", "text": "Let us pick Ben."}'])
    player = LLMPlayer(llm, "fake/model", PromptBuilder(), seed=1)
    first = await player.decide(req, engine.view(req.player))
    assert first.action is None and first.error and len(first.calls) == 1
    second = await player.decide(req, engine.view(req.player), first.error)
    assert second.action == Speak(text="Let us pick Ben.") and second.calls[0].attempt == 2
    retry_messages = llm.requests[1][0]
    assert retry_messages[-2].content == "I refuse to answer in JSON" and first.error in retry_messages[-1].content


async def test_provider_failure_becomes_a_decision_error_not_a_crash():
    engine = new_engine(seed=1)
    req = engine.pending
    player = LLMPlayer(FakeLLM([LLMError("timeout")]), "fake/model", PromptBuilder(), seed=1)
    decision = await player.decide(req, engine.view(req.player))
    assert decision.action is None and "timeout" in decision.error and decision.calls[0].error == "timeout"


async def test_villager_prompts_never_contain_wolf_secrets(repos, runner):
    llm = FakeLLM()
    engine = new_engine(seed=4)
    wolves = by_role(engine, Role.WEREWOLF)
    players = {n: LLMPlayer(llm, "fake/model", PromptBuilder(), seed=i) for i, n in enumerate(NAMES)}
    game_id = uuid.uuid4()
    await repos.games.create(GameRecord(game_id, 4, {}, fixed_clock()), [])
    await runner.run(game_id, engine, players)
    villager_prompts = 0
    for msgs, _ in llm.requests:
        system = msgs[0].content
        speaker = next(n for n in NAMES if f"You are {n}." in system)
        if engine.roles[speaker] is Role.VILLAGER:
            villager_prompts += 1
            text = "\n".join(m.content for m in msgs)
            assert "[wolf chat]" not in text and "Your pack" not in text and "WEREWOLF" not in text
    assert villager_prompts
    notes = [e for e in engine.events if e.type is EventType.NOTE]
    assert notes and all(e.visibility.players == frozenset({e.actor}) for e in notes)
    assert any(f"Your pack: {', '.join(wolves)}" in msgs[0].content for msgs, _ in llm.requests)
    calls = await repos.calls.totals(game_id)
    assert calls.calls == len(llm.requests) and calls.prompt_tokens == 100 * calls.calls


async def test_random_and_llm_players_share_the_interface():
    engine = new_engine(seed=2)
    req = engine.pending
    for player in (RandomPlayer(1), LLMPlayer(FakeLLM(), "fake/model", PromptBuilder(), seed=1)):
        decision = await player.decide(req, engine.view(req.player))
        assert decision.action is not None and engine.validate(decision.action) is None
