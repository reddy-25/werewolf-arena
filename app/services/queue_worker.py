"""Out-of-process game workers: claim games from Postgres with leases, so the API stays stateless and capacity scales
by starting more `werewolf worker` processes.

A worker claims one game at a time per slot (SELECT ... FOR UPDATE SKIP LOCKED), runs it from its action log, and
extends its lease while it plays. If a worker dies, its lease expires and another worker claims the game and resumes
it by replay.
"""

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from app.repositories.base import GameRepository, LeaseLostError
from app.services.games import GameService

log = logging.getLogger(__name__)


class QueueWorker:
    def __init__(self, games_repo: GameRepository, games: GameService, clock: Callable[[], datetime], *,
                 owner: str, lease_seconds: float, poll_seconds: float) -> None:
        self._repo = games_repo
        self._games = games
        self._clock = clock
        self._owner = owner
        self._lease = timedelta(seconds=lease_seconds)
        self._poll = poll_seconds

    async def run_one(self) -> uuid.UUID | None:
        """Claim and play one game. Returns its id, or None when nothing was claimable."""
        now = self._clock()
        game = await self._repo.claim(self._owner, now, now + self._lease)
        if game is None:
            return None
        log.info("claimed game", extra={"game_id": str(game.id), "owner": self._owner})
        last_beat = time.monotonic()

        async def heartbeat() -> None:
            nonlocal last_beat
            if time.monotonic() - last_beat < self._lease.total_seconds() / 3:
                return
            last_beat = time.monotonic()
            if not await self._repo.heartbeat(game.id, self._owner, self._clock() + self._lease):
                raise LeaseLostError(str(game.id))

        try:
            await self._games.run_existing(game.id, heartbeat=heartbeat, leased=True)
        except LeaseLostError:
            pass
        except Exception:
            log.warning("claimed game ended with an error", extra={"game_id": str(game.id)})
        return game.id

    async def run_forever(self, slots: int = 1, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()

        async def loop() -> None:
            while not stop.is_set():
                if await self.run_one() is None:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), self._poll)

        await asyncio.gather(*(loop() for _ in range(slots)))

    async def drain(self) -> int:
        """Play claimable games until none is left (tests and `werewolf worker --drain`)."""
        played = 0
        while await self.run_one() is not None:
            played += 1
        return played
