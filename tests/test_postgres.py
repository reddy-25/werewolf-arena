"""Runs against a real Postgres when WW_TEST_DATABASE_URL is set (CI does this); skipped otherwise."""

import asyncio
import os

import pytest
from alembic import command
from alembic.config import Config
from opentelemetry.trace import NoOpTracer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.domain.config import GameConfig
from app.llm.router import ModelRouter
from app.repositories.postgres import postgres_repositories
from app.repositories.records import GameStatus
from app.services.game_runner import GameRunner
from app.services.games import GameService, GameSpec
from app.services.players import PlayerFactory, PlayerSpec
from app.services.prompts import PromptBuilder
from app.services.tournaments import TournamentService, TournamentSpec
from app.services.worker import GameWorker

from .conftest import fixed_clock
from .test_llm_player import FakeLLM

URL = os.environ.get("WW_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="WW_TEST_DATABASE_URL not set")


@pytest.fixture
async def db():
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", URL)
    # Alembic's env.py runs its own event loop, so it has to run outside the test's loop.
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, "head")
    engine = create_async_engine(URL)
    yield engine
    await engine.dispose()


async def test_a_full_game_round_trips_through_postgres(db):
    repos = postgres_repositories(db)
    router = ModelRouter(NoOpTracer(), ollama=FakeLLM(), gateway=None)
    service = GameService(repos, GameRunner(repos, NoOpTracer(), fixed_clock), PlayerFactory(router, PromptBuilder(), 0.7),
                          GameWorker(1), fixed_clock)
    roster = [PlayerSpec("llm", "ollama/fake"), *[PlayerSpec("random")] * 6]
    game = await service.run_inline(GameSpec(roster, seed=5, config=GameConfig(discussion_rounds=1)))

    assert game.status is GameStatus.FINISHED and game.model_calls > 0 and game.prompt_tokens == 100 * game.model_calls
    events = await service.events(game.id)
    assert [e["seq"] for e in events] == list(range(len(events)))
    assert events[-1]["type"] == "game_ended" and events[-1]["payload"]["winner"] == game.winner
    players = await service.players(game.id)
    assert [p.seat for p in players] == list(range(7)) and players[0].model == "ollama/fake"
    calls = await service.model_calls(game.id)
    assert len(calls) == game.model_calls and all(c["player"] == "Ada" for c in calls)
    assert [g.id for g in await service.list_page(10, 0, GameStatus.FINISHED)] == [game.id]
    assert await repos.games.requeue_running("api") == []
    async with db.connect() as conn:
        assert (await conn.execute(text("select count(*) from events"))).scalar() == len(events)


async def test_a_tournament_resumes_and_reports_from_postgres(db):
    repos = postgres_repositories(db)
    router = ModelRouter(NoOpTracer(), ollama=FakeLLM(), gateway=None)
    games = GameService(repos, GameRunner(repos, NoOpTracer(), fixed_clock), PlayerFactory(router, PromptBuilder(), 0.7),
                        GameWorker(1), fixed_clock)
    service = TournamentService(repos, games, fixed_clock)
    t = await service.create(TournamentSpec("pg", ["ollama/fake", "random"], 2, 4, GameConfig(discussion_rounds=1)))
    assert (await service.run(t.id, max_games=1)).remaining == 1
    done = await service.run(t.id)
    assert done.remaining == 0 and (await repos.tournaments.get_by_name("pg")).status.value == "finished"
    report = (await service.report(t.id, bootstrap_samples=20)).to_dict()
    assert report["cost"]["model_calls"] == sum(g["model_calls"] for g in report["games"]) > 0
    assert report["cost"]["by_model"]["ollama/fake"]["prompt_tokens"] == 100 * report["cost"]["model_calls"]


async def test_workers_claim_with_skip_locked_leases_and_take_over_expired_ones(db):
    from datetime import timedelta

    from app.services.queue_worker import QueueWorker

    repos = postgres_repositories(db)
    router = ModelRouter(NoOpTracer(), ollama=FakeLLM(), gateway=None)
    games = GameService(repos, GameRunner(repos, NoOpTracer(), fixed_clock), PlayerFactory(router, PromptBuilder(), 0.7),
                        GameWorker(1), fixed_clock, queue_mode=True)
    spec = GameSpec([PlayerSpec("random")] * 7, seed=1, config=GameConfig(discussion_rounds=1))
    created = [await games.create(spec) for _ in range(3)]
    assert {g.status for g in created} == {GameStatus.QUEUED}

    now = fixed_clock()
    claims = await asyncio.gather(*(repos.games.claim(f"w{i}", now, now + timedelta(seconds=60)) for i in range(4)))
    claimed = [c for c in claims if c is not None]
    assert len(claimed) == 3 and len({c.id for c in claimed}) == 3  # nobody got the same game, one claim got none
    first = claimed[0]
    assert not await repos.games.heartbeat(first.id, "someone-else", now + timedelta(seconds=90))
    assert await repos.games.claim("w9", now + timedelta(seconds=30), now + timedelta(seconds=90)) is None
    taken = await repos.games.claim("w9", now + timedelta(seconds=61), now + timedelta(seconds=120))
    assert taken is not None and taken.lease_owner == "w9"  # an expired lease is taken over

    worker = QueueWorker(repos.games, games, lambda: now + timedelta(seconds=200), owner="drain", lease_seconds=60,
                         poll_seconds=0.01)
    assert await worker.drain() == 3  # every lease has expired by now, so the worker resumes all three
    assert {(await repos.games.get(g.id)).status for g in created} == {GameStatus.FINISHED}
