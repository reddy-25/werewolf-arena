import json
import re

from pydantic import ValidationError

from app.domain.actions import ACTION_ADAPTER, Action, DecisionKind, DecisionRequest
from app.domain.view import PlayerView
from app.llm.base import ChatMessage, Completion, LLMClient, LLMError
from app.services.player import Decision, ModelCall
from app.services.prompts import PromptBuilder

MAX_TOKENS: dict[DecisionKind, int] = {
    DecisionKind.SPEAK: 220,
    DecisionKind.WOLF_CHAT: 220,
    DecisionKind.SUSPECT: 40,
}
_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


class LLMPlayer:
    kind = "llm"

    def __init__(self, client: LLMClient, model: str, prompts: PromptBuilder, *, seed: int,
                 temperature: float = 0.7) -> None:
        self._client = client
        self._model = model
        self._prompts = prompts
        self._seed = seed
        self._temperature = temperature
        self._calls = 0
        self._last: tuple[list[ChatMessage], str] | None = None

    @property
    def model(self) -> str:
        return self._model

    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision:
        if error is not None and self._last is not None:
            previous, raw = self._last
            messages = [*previous, ChatMessage("assistant", raw), self._prompts.retry_message(error)]
        else:
            messages = self._prompts.build(request, view)
        attempt = 2 if error is not None else 1
        self._calls += 1
        try:
            completion = await self._client.complete(
                self._model, messages, json_schema=request.json_schema(), temperature=self._temperature,
                seed=self._seed + self._calls, max_tokens=MAX_TOKENS.get(request.kind, 120))
        except LLMError as exc:
            self._last = None
            call = ModelCall(self._model, "unknown", request.kind.value, attempt, [m.to_dict() for m in messages],
                             "", 0, 0, 0.0, 0.0, error=str(exc))
            return Decision(None, f"model call failed: {exc}", [call])
        self._last = (messages, completion.text)
        action, parse_error = parse_action(completion.text, request)
        return Decision(action, parse_error, [_record(self._model, completion, request, attempt, messages, parse_error)])


def parse_action(text: str, request: DecisionRequest) -> tuple[Action | None, str | None]:
    match = _JSON_OBJECT.search(text)
    if match is None:
        return None, "the reply contained no JSON object"
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON ({exc.msg})"
    if not isinstance(data, dict):
        return None, "the reply must be a JSON object"
    data.setdefault("type", request.action_type)
    if request.kind is DecisionKind.SUSPECT:
        data.pop("notes", None)
    try:
        return ACTION_ADAPTER.validate_python(data), None
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'action'}: {err['msg']}" for err in exc.errors())
        return None, f"schema mismatch: {problems}"


def _record(model: str, c: Completion, request: DecisionRequest, attempt: int, messages: list[ChatMessage],
            error: str | None) -> ModelCall:
    return ModelCall(model, c.provider, request.kind.value, attempt, [m.to_dict() for m in messages], c.text,
                     c.prompt_tokens, c.completion_tokens, c.latency_ms, c.cost_usd, error, c.upstream)
