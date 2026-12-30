from datetime import UTC, datetime

import pytest
from opentelemetry.trace import NoOpTracer

from app.repositories.memory import in_memory_repositories
from app.services.game_runner import GameRunner


def fixed_clock() -> datetime:
    return datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def repos():
    return in_memory_repositories()


@pytest.fixture
def runner(repos):
    return GameRunner(repos, NoOpTracer(), fixed_clock, max_retries=1)
