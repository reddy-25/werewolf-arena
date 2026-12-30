from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text

from app.core.container import Container

from .deps import get_container

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(container: Annotated[Container, Depends(get_container)], response: Response) -> dict[str, object]:
    checks: dict[str, str] = {}
    if container.db is not None:
        try:
            async with container.db.connect() as conn:
                await conn.execute(text("select 1"))
            checks["database"] = "ok"
        except Exception as exc:
            checks["database"] = f"error: {type(exc).__name__}"
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    ok = response.status_code != status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if ok else "degraded", "checks": checks, "active_games": container.worker.active}
