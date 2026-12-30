import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)


class GameWorker:
    """Runs games as background tasks with bounded concurrency inside the API process.

    Games are independent and their state is in the database, so the same contract scales out to separate worker
    processes claiming queued games from Postgres (see docs/DESIGN.md).
    """

    def __init__(self, max_concurrent: int) -> None:
        self._slots = asyncio.Semaphore(max_concurrent)
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}

    def submit(self, game_id: uuid.UUID, job: Callable[[], Awaitable[object]]) -> None:
        task = asyncio.create_task(self._run(game_id, job), name=f"game-{game_id}")
        self._tasks[game_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(game_id, None))

    @property
    def active(self) -> int:
        return len(self._tasks)

    async def _run(self, game_id: uuid.UUID, job: Callable[[], Awaitable[object]]) -> None:
        async with self._slots:
            try:
                await job()
            except Exception:
                # The runner has already marked the game failed and logged the traceback.
                log.warning("game task ended with an error", extra={"game_id": str(game_id)})

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def shutdown(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)
