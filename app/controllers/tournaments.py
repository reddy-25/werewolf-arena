import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.container import Container
from app.domain.config import GameConfig
from app.domain.errors import ConfigError
from app.models.tournaments import CreateTournamentIn, TournamentOut
from app.repositories.base import NotFoundError
from app.services.tournaments import TournamentProgress, TournamentService, TournamentSpec

from .deps import get_container

router = APIRouter(prefix="/tournaments", tags=["tournaments"])
C = Annotated[Container, Depends(get_container)]


def _out(p: TournamentProgress) -> TournamentOut:
    t = p.tournament
    return TournamentOut(id=t.id, name=t.name, seed=t.seed, games=t.games, status=t.status.value,
                         entrants=t.spec["entrants"], config=t.spec["config"], created_at=t.created_at,
                         finished_at=t.finished_at, finished_games=p.finished, remaining_games=p.remaining,
                         failed_attempts=p.failed, cost_cap_usd=t.cost_cap_usd, spent_usd=round(p.spent_usd, 6))


async def _progress(service: TournamentService, tournament_id: uuid.UUID) -> TournamentProgress:
    try:
        return await service.progress(tournament_id)
    except NotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tournament not found") from None


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=TournamentOut)
async def create_tournament(body: CreateTournamentIn, c: C) -> TournamentOut:
    """Create a tournament and play it in the background, one game at a time."""
    config = GameConfig(discussion_rounds=body.discussion_rounds, word_cap=body.word_cap, max_days=body.max_days,
                        poll_mode=body.poll_mode, reveal_on_death=body.reveal_on_death)
    try:
        t = await c.tournaments.create(TournamentSpec(body.name, body.entrants, body.games, body.seed, config,
                                                               body.cost_cap_usd))
    except ConfigError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    c.worker.submit(t.id, lambda: c.tournaments.run(t.id))
    return _out(await c.tournaments.progress(t.id))


@router.post("/{tournament_id}/resume", status_code=status.HTTP_202_ACCEPTED, response_model=TournamentOut)
async def resume_tournament(tournament_id: uuid.UUID, c: C) -> TournamentOut:
    progress = await _progress(c.tournaments, tournament_id)
    if progress.remaining:
        c.worker.submit(tournament_id, lambda: c.tournaments.run(tournament_id))
    return _out(progress)


@router.get("", response_model=list[TournamentOut])
async def list_tournaments(c: C) -> list[TournamentOut]:
    return [_out(await c.tournaments.progress(t.id)) for t in await c.tournaments.list_all()]


@router.get("/{tournament_id}", response_model=TournamentOut)
async def get_tournament(tournament_id: uuid.UUID, c: C) -> TournamentOut:
    return _out(await _progress(c.tournaments, tournament_id))


@router.get("/{tournament_id}/report")
async def get_report(tournament_id: uuid.UUID, c: C) -> dict[str, Any]:
    """Leaderboard with 95% bootstrap CIs and the cost report, over the finished games so far."""
    await _progress(c.tournaments, tournament_id)
    return (await c.tournaments.report(tournament_id, bootstrap_samples=500)).to_dict()
