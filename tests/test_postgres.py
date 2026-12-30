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
    assert await repos.games.fail_running("restart") == 0
    async with db.connect() as conn:
        assert (await conn.execute(text("select count(*) from events"))).scalar() == len(events)
