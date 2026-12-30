from typing import cast

from fastapi import Request

from app.core.container import Container
from app.services.games import GameService


def get_container(request: Request) -> Container:
    return cast(Container, request.app.state.container)


def get_games(request: Request) -> GameService:
    return get_container(request).games
