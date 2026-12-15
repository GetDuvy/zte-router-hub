"""API v1 dependencies and router aggregation."""

from __future__ import annotations

from fastapi import APIRouter, Header

_VALID_ACTORS = frozenset({"ui", "mcp", "cli"})


def get_zte_actor(
    x_zte_actor: str | None = Header(default=None, alias="X-ZTE-Actor"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> str:
    """Resolve and validate the caller actor ('ui', 'mcp', 'cli') from request headers."""
    raw = x_zte_actor if x_zte_actor is not None else x_actor
    if not raw:
        return "ui"
    normalized = raw.strip().lower()
    return normalized if normalized in _VALID_ACTORS else "ui"


from app.api.v1.audit import router as audit_router  # noqa: E402
from app.api.v1.config import router as config_router  # noqa: E402
from app.api.v1.devices import router as devices_router  # noqa: E402
from app.api.v1.network import router as network_router  # noqa: E402
from app.api.v1.routers import router as routers_router  # noqa: E402
from app.api.v1.wifi import router as wifi_router  # noqa: E402

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(routers_router)
api_v1_router.include_router(devices_router)
api_v1_router.include_router(wifi_router)
api_v1_router.include_router(network_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(config_router)

__all__ = ["api_v1_router", "get_zte_actor"]
