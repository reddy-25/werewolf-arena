import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.controllers import games, health, play, tournaments
from app.core.config import Settings
from app.core.container import Container, build_container
from app.core.logs import configure_logging

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, settings.log_json)
        c = container or build_container(settings)
        resumed = await c.games.resume_interrupted()
        if resumed:
            log.warning("resuming games interrupted by a restart", extra={"count": resumed})
        app.state.container = c
        yield
        await c.aclose()

    app = FastAPI(title="Werewolf Arena", version="0.1.0", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(games.router)
    app.include_router(tournaments.router)
    app.include_router(play.router)
    return app

