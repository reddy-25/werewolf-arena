import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.core.container import build_container
from app.main import create_app
from app.services.human import HumanHub

from .helpers import new_engine


@pytest.fixture
def client():
    settings = Settings(ollama_base_url=None, litellm_base_url=None, log_json=False, _env_file=None)
    app = create_app(settings, build_container(settings, in_memory=True))
    with TestClient(app) as c:
        yield c


def _answer(request: dict) -> dict:
    if request["action_type"] == "speak":
        return {"type": "speak", "text": "I am a simple villager.", "notes": "watch Ben"}
    return {"type": request["action_type"], "target": request["options"][0]}


def test_a_human_plays_a_full_game_over_the_websocket(client):
    players = [{"kind": "human"}] + [{"kind": "random"}] * 6
    created = client.post("/games", json={"players": players, "seed": 4})
    assert created.status_code == 202
    seat = created.json()["human_seats"][0]
    game_id = created.json()["id"]

    wrong = f"/games/{game_id}/play?seat={seat['name']}&token=wrong"
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(wrong) as ws:
        ws.receive_json()
    assert refused.value.code == 4403

    last_id = 0
    errors: list[str | None] = []
    seen_types: set[str] = set()
    with client.websocket_connect(seat["ws_path"]) as ws:
        while True:
            msg = ws.receive_json()
            if msg["type"] == "events":
                seen_types |= {e["type"] for e in msg["events"]}
                assert all(e["type"] not in ("suspicion_poll", "action_defaulted") for e in msg["events"])
            elif msg["type"] == "request" and msg["id"] > last_id:  # the open request may arrive twice on connect
                last_id, req = msg["id"], msg["request"]
                assert msg["view"]["me"] == seat["name"]
                errors.append(msg["error"])
                if req["options"] and not any(errors[:-1]) and msg["error"] is None:
                    action = {"type": req["action_type"], "target": "Nobody"}  # illegal: rejected, then retried
                else:
                    action = _answer(req)
                ws.send_json({"type": "action", "request_id": msg["id"], "action": action})
            elif msg["type"] == "game_over":
                break

    game = client.get(f"/games/{game_id}").json()
    assert game["status"] == "finished" and "game_ended" in seen_types
    rejections = [e for e in errors if e]
    assert len(rejections) == 1 and "not a valid target" in rejections[0]
    log = client.get(f"/games/{game_id}/events").json()["events"]
    assert not [e for e in log if e["type"] == "action_defaulted" and e["actor"] == seat["name"]]


async def test_a_silent_human_times_out_so_the_runner_can_default():
    hub = HumanHub(timeout_s=0.01)
    engine = new_engine(seed=1)
    player = hub.seat(uuid.uuid4(), engine.pending.player)
    decision = await player.decide(engine.pending, engine.view(engine.pending.player))
    assert decision.action is None and "no answer" in decision.error
