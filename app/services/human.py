"""Human players. A HumanPlayer sits behind the same Player protocol as bots: the engine's request goes out over a
WebSocket, and the human's JSON action comes back the same way. The engine validates it like any other action, so a
human gets the same retry-then-default treatment as a model.

HumanHub is the in-process registry of human seats. It also receives every new event from the runner and forwards to
each human only the events that player is allowed to see, so the browser shows the game as it happens.
"""

import asyncio
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from app.domain.actions import Action, DecisionRequest
from app.domain.events import Visibility
from app.domain.view import PlayerView
from app.services.player import Decision


def request_to_dict(request: DecisionRequest) -> dict[str, Any]:
    data = asdict(request)
    data["kind"] = request.kind.value
    data["options"] = list(request.options)
    data["action_type"] = request.action_type
    return data


def view_to_dict(view: PlayerView) -> dict[str, Any]:
    return {
        "me": view.me, "role": view.role.value, "day": view.day, "phase": view.phase.value,
        "players": list(view.players), "alive": list(view.alive), "dead": list(view.dead),
        "revealed_roles": {p: r.value for p, r in view.revealed_roles.items()}, "wolves": list(view.wolves),
        "seer_results": view.seer_results, "last_protected": view.last_protected, "notes": list(view.notes),
        "events": [e.to_dict() for e in view.events],
    }


@dataclass
class HumanSeat:
    game_id: uuid.UUID
    name: str
    token: str
    outbox: asyncio.Queue[dict[str, Any]] = field(default_factory=asyncio.Queue)
    pending: dict[str, Any] | None = None  # the open request, re-sent when the browser reconnects
    requests: int = 0  # request ids, so a duplicated or stale request is never answered twice
    _answer: asyncio.Future[Action] | None = None

    def send(self, message: dict[str, Any]) -> None:
        self.outbox.put_nowait(message)

    def answer(self, action: Action, request_id: int) -> bool:
        """Deliver the human's action for request `request_id`. False if that request is not the one waiting."""
        if self._answer is None or self._answer.done() or request_id != self.requests:
            return False
        self._answer.set_result(action)
        return True

    async def wait_for_answer(self, timeout_s: float) -> Action:
        self._answer = asyncio.get_running_loop().create_future()
        try:
            return await asyncio.wait_for(self._answer, timeout_s)
        finally:
            self._answer = None


class HumanPlayer:
    kind = "human"
    model = None

    def __init__(self, seat: HumanSeat, timeout_s: float) -> None:
        self._seat = seat
        self._timeout_s = timeout_s

    async def decide(self, request: DecisionRequest, view: PlayerView, error: str | None = None) -> Decision:
        self._seat.requests += 1
        message = {"type": "request", "id": self._seat.requests, "request": request_to_dict(request), "error": error,
                   "view": view_to_dict(view)}
        self._seat.pending = message
        self._seat.send(message)
        try:
            action = await self._seat.wait_for_answer(self._timeout_s)
        except TimeoutError:
            return Decision(None, f"no answer within {self._timeout_s:.0f} s")
        finally:
            self._seat.pending = None
        return Decision(action)


class HumanHub:
    def __init__(self, timeout_s: float) -> None:
        self._timeout_s = timeout_s
        self._seats: dict[uuid.UUID, dict[str, HumanSeat]] = {}

    def seat(self, game_id: uuid.UUID, name: str) -> HumanPlayer:
        seat = HumanSeat(game_id, name, secrets.token_urlsafe(16))
        self._seats.setdefault(game_id, {})[name] = seat
        return HumanPlayer(seat, self._timeout_s)

    def seats_for(self, game_id: uuid.UUID) -> list[HumanSeat]:
        return list(self._seats.get(game_id, {}).values())

    def connect(self, game_id: uuid.UUID, name: str, token: str) -> HumanSeat | None:
        seat = self._seats.get(game_id, {}).get(name)
        return seat if seat is not None and secrets.compare_digest(seat.token, token) else None

    async def publish(self, game_id: uuid.UUID, events: Sequence[dict[str, Any]]) -> None:
        """Runner hook: forward each new event to the human seats allowed to see it."""
        for seat in self.seats_for(game_id):
            visible = [e for e in events if Visibility.from_dict(e["visibility"]).can_see(seat.name)]
            if visible:
                seat.send({"type": "events", "events": visible})
        ended = next((e for e in events if e["type"] == "game_ended"), None)
        if ended is not None:
            for seat in self.seats_for(game_id):
                seat.send({"type": "game_over", "result": ended["payload"]})
            self._seats.pop(game_id, None)  # open sockets keep their seat object and drain what is queued
