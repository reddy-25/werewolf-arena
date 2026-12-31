import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.domain.config import GameConfig
from app.domain.errors import ConfigError
from app.models.games import (
    CreateGameIn,
    CreateGameOut,
    EventOut,
    GameDetailOut,
    GameListOut,
    GameLogOut,
    GameOut,
    HumanSeatOut,
    PlayerOut,
)
from app.repositories.base import NotFoundError
from app.repositories.records import GameRecord, GameStatus, PlayerRecord
from app.services.games import GameService, GameSpec
from app.services.players import PlayerSpec

from .deps import get_games

router = APIRouter(prefix="/games", tags=["games"])
Games = Annotated[GameService, Depends(get_games)]


def _game_out(game: GameRecord) -> GameOut:
    data = asdict(game)
    data["status"] = game.status.value
    return GameOut(**data)


def _detail(game: GameRecord, players: list[PlayerRecord]) -> GameDetailOut:
    reveal = game.status is GameStatus.FINISHED
    return GameDetailOut(
        **_game_out(game).model_dump(),
        players=[PlayerOut(seat=p.seat, name=p.name, kind=p.kind, model=p.model, variant=p.variant, role=p.role if reveal else None)
                 for p in players],
    )


async def _load(games: GameService, game_id: uuid.UUID) -> GameRecord:
    try:
        return await games.get(game_id)
    except NotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "game not found") from None


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=CreateGameOut)
async def start_game(body: CreateGameIn, games: Games) -> CreateGameOut:
    """Start a game. Each human seat comes back with a token for `WS /games/{id}/play?seat=<name>&token=<token>`."""
    config = GameConfig(discussion_rounds=body.discussion_rounds, word_cap=body.word_cap, max_days=body.max_days,
                        poll_mode=body.poll_mode, reveal_on_death=body.reveal_on_death)
    spec = GameSpec([PlayerSpec(p.kind, p.model, p.variant) for p in body.players], body.seed, config)
    try:
        game = await games.create(spec)
    except ConfigError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    seats = [HumanSeatOut(name=name, token=token, ws_path=f"/games/{game.id}/play?seat={name}&token={token}")
             for name, token in games.human_seats(game.id)]
    return CreateGameOut(**_game_out(game).model_dump(), human_seats=seats)


@router.get("", response_model=GameListOut)
async def list_games(games: Games, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                     offset: Annotated[int, Query(ge=0)] = 0,
                     status_: Annotated[GameStatus | None, Query(alias="status")] = None) -> GameListOut:
    items = await games.list_page(limit, offset, status_)
    return GameListOut(items=[_game_out(g) for g in items], limit=limit, offset=offset)


@router.get("/{game_id}", response_model=GameDetailOut)
async def get_game(game_id: uuid.UUID, games: Games) -> GameDetailOut:
    game = await _load(games, game_id)
    return _detail(game, await games.players(game_id))


@router.get("/{game_id}/events", response_model=GameLogOut)
async def get_game_log(game_id: uuid.UUID, games: Games,
                       public_only: Annotated[bool, Query(description="Only events every player could see.")] = False,
                       ) -> GameLogOut:
    """The full event log for a replay. Hidden events are included unless public_only; the viewer decides what to show."""
    game = await _load(games, game_id)
    events = await games.events(game_id)
    if public_only:
        events = [e for e in events if e["visibility"]["audience"] == "public"]
    return GameLogOut(game=_detail(game, await games.players(game_id)), events=[EventOut(**e) for e in events])
