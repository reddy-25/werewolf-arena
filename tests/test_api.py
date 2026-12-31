import time

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.container import build_container
from app.main import create_app

SEVEN_RANDOM = [{"kind": "random"}] * 7


@pytest.fixture
def client():
    settings = Settings(ollama_base_url=None, litellm_base_url=None, log_json=False, _env_file=None)
    app = create_app(settings, build_container(settings, in_memory=True))
    with TestClient(app) as c:
        yield c


def _wait_finished(client, game_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        game = client.get(f"/games/{game_id}").json()
        if game["status"] in ("finished", "failed"):
            return game
        time.sleep(0.02)
    raise AssertionError("game did not finish")


def test_start_a_game_then_read_its_status_and_replay_log(client):
    resp = client.post("/games", json={"players": SEVEN_RANDOM, "seed": 7})
    assert resp.status_code == 202 and resp.json()["status"] == "queued"
    game = _wait_finished(client, resp.json()["id"])
    assert game["status"] == "finished" and game["winner"] in ("wolves", "village")
    assert sorted(p["role"] for p in game["players"]).count("werewolf") == 2

    log = client.get(f"/games/{game['id']}/events").json()
    assert log["events"][0]["type"] == "game_started" and log["events"][-1]["type"] == "game_ended"
    public = client.get(f"/games/{game['id']}/events", params={"public_only": True}).json()["events"]
    assert {e["visibility"]["audience"] for e in public} == {"public"} and len(public) < len(log["events"])

    listed = client.get("/games").json()["items"]
    assert [g["id"] for g in listed] == [game["id"]]
    assert client.get("/health").json()["status"] == "ok"


def test_bad_requests_are_rejected(client):
    assert client.post("/games", json={"players": SEVEN_RANDOM[:3]}).status_code == 422
    unknown = client.post("/games", json={"players": [{"kind": "llm", "model": "ollama/qwen3:4b"}] * 7})
    assert unknown.status_code == 422 and "no provider" in unknown.json()["detail"]
    assert client.get("/games/00000000-0000-0000-0000-000000000000").status_code == 404


def test_tournament_runs_in_the_background_and_reports(client):
    resp = client.post("/tournaments", json={"name": "api", "entrants": ["random"], "games": 2, "seed": 3})
    assert resp.status_code == 202
    tid = resp.json()["id"]
    deadline = time.monotonic() + 10
    while client.get(f"/tournaments/{tid}").json()["status"] != "finished":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    report = client.get(f"/tournaments/{tid}/report").json()
    assert report["leaderboard"]["games"] == 2 and report["leaderboard"]["rows"][0]["entrant"] == "random"
    assert client.post("/tournaments", json={"name": "api", "entrants": ["random"], "games": 2}).status_code == 422
