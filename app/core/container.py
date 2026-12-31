"""Composition root: the one place that turns Settings into wired objects. Everything else takes its dependencies
through constructors."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings
from app.core.telemetry import build_tracer_provider, tracer_from
from app.llm.catalog import ModelInfo, load_catalog
from app.llm.fake import FakeClient
from app.llm.ollama import OllamaClient
from app.llm.openai_compat import OpenAICompatClient
from app.llm.pricing import DEFAULT_PRICES
from app.llm.router import ModelRouter
from app.repositories.base import Repositories
from app.repositories.memory import in_memory_repositories
from app.repositories.postgres import postgres_repositories
from app.services.game_runner import GameRunner
from app.services.games import GameService
from app.services.human import HumanHub
from app.services.players import PlayerFactory
from app.services.prompts import PromptBuilder
from app.services.queue_worker import QueueWorker
from app.services.tournaments import TournamentService
from app.services.worker import GameWorker


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Container:
    settings: Settings
    http: httpx.AsyncClient
    tracer_provider: TracerProvider
    db: AsyncEngine | None
    repos: Repositories
    router: ModelRouter
    worker: GameWorker
    games: GameService
    tournaments: TournamentService
    clock: Callable[[], datetime]
    humans: HumanHub

    def queue_worker(self, owner: str) -> QueueWorker:
        return QueueWorker(self.repos.games, self.games, self.clock, owner=owner,
                           lease_seconds=self.settings.lease_seconds, poll_seconds=self.settings.worker_poll_seconds)

    async def aclose(self) -> None:
        await self.worker.shutdown()
        await self.http.aclose()
        if self.db is not None:
            await self.db.dispose()
        self.tracer_provider.shutdown()


def build_container(settings: Settings, *, in_memory: bool = False, clock: Callable[[], datetime] = utc_now) -> Container:
    http = httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_s, connect=10.0))
    provider = build_tracer_provider(settings.service_name, settings.otel_endpoint)
    tracer = tracer_from(provider)
    db = None if in_memory else create_async_engine(settings.database_url, pool_size=10, pool_pre_ping=True)
    repos = in_memory_repositories() if db is None else postgres_repositories(db)
    ollama = OllamaClient(http, settings.ollama_base_url, settings.ollama_num_ctx) if settings.ollama_base_url else None
    catalog: dict[str, ModelInfo] = {}
    if settings.litellm_base_url and settings.litellm_config and Path(settings.litellm_config).exists():
        catalog = load_catalog(settings.litellm_config)
    prices = {**DEFAULT_PRICES, **{name: info.price for name, info in catalog.items() if info.price}}
    gateway = (OpenAICompatClient(http, settings.litellm_base_url, settings.litellm_api_key, prices,
                                  max_retries=settings.gateway_max_retries)
               if settings.litellm_base_url else None)
    router = ModelRouter(tracer, ollama, gateway, fake=FakeClient() if settings.fake_provider else None,
                         catalog=catalog)
    factory = PlayerFactory(router, PromptBuilder(), settings.llm_temperature)
    worker = GameWorker(settings.max_concurrent_games)
    humans = HumanHub(settings.human_turn_timeout_s)
    runner = GameRunner(repos, tracer, clock, settings.max_action_retries, sink=humans)
    games = GameService(repos, runner, factory, worker, clock, queue_mode=settings.run_mode == "queue", humans=humans,
                        owner=settings.instance_id)
    tournaments = TournamentService(repos, games, clock)
    return Container(settings, http, provider, db, repos, router, worker, games, tournaments, clock, humans)
