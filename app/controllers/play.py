"""Human play: one WebSocket per human seat, and a minimal browser UI at /play."""

import asyncio
import contextlib
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from app.core.container import Container
from app.domain.actions import ACTION_ADAPTER

router = APIRouter(tags=["play"])
PLAY_PAGE = Path(__file__).resolve().parent.parent / "web" / "play.html"
POLICY_VIOLATION = 4403  # application close code: unknown seat or wrong token


@router.get("/play", response_class=HTMLResponse, include_in_schema=False)
async def play_page() -> HTMLResponse:
    return HTMLResponse(PLAY_PAGE.read_text())


@router.websocket("/games/{game_id}/play")
async def play(websocket: WebSocket, game_id: uuid.UUID, seat: Annotated[str, Query()],
               token: Annotated[str, Query()]) -> None:
    """Server -> client: `request` (a decision is waiting: the request, the player's view, the last rejection),
    `events` (new events this player may see), `game_over`, `error`. Client -> server: `{"type": "action",
    "request_id": <id of the request>, "action": {...}}` with the same JSON actions bots send."""
    container: Container = websocket.app.state.container
    human = container.humans.connect(game_id, seat, token)
    if human is None:
        await websocket.close(code=POLICY_VIOLATION)
        return
    await websocket.accept()
    if human.pending is not None:  # reconnect: the open request is still waiting
        await websocket.send_json(human.pending)

    async def pump() -> None:
        while True:
            message = await human.outbox.get()
            await websocket.send_json(message)
            if message["type"] == "game_over":
                return

    sender = asyncio.create_task(pump())
    try:
        while not sender.done():
            receive = asyncio.create_task(websocket.receive_json())
            done, _ = await asyncio.wait({receive, sender}, return_when=asyncio.FIRST_COMPLETED)
            if receive not in done:
                receive.cancel()
                break
            message = receive.result()
            try:
                action = ACTION_ADAPTER.validate_python(message.get("action"))
            except ValidationError as exc:
                await websocket.send_json({"type": "error", "error": f"invalid action: {exc.errors()[0]['msg']}"})
                continue
            if not human.answer(action, int(message.get("request_id", 0))):
                await websocket.send_json({"type": "error", "error": "no open request with that id"})
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sender
    with contextlib.suppress(RuntimeError):
        await websocket.close()
