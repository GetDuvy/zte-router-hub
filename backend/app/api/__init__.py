"""API package and shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Request

from app.services.router_manager import RouterManager


def get_router_manager(request: Request) -> RouterManager:
    """Retrieve the shared RouterManager from FastAPI application state."""
    return request.app.state.router_manager


def get_request_actor(request: Request) -> str:
    """Resolve the caller actor ('ui', 'mcp', 'cli', 'system') from request headers."""
    actor = request.headers.get("X-Actor", "ui").strip().lower()
    return actor if actor in ("ui", "mcp", "cli", "system") else "ui"
