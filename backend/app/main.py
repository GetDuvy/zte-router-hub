"""FastAPI application entrypoint, lifespan, CORS, MCP mount, and SPA static serving."""

from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import api_v1_router
from app.config import load_config
from app.errors import ZteHubError
from app.services.router_manager import RouterManager
from mcp_server import mcp as mcp_server, set_shared_manager


def _resolve_mcp_http_app():
    """Build the FastMCP Streamable HTTP ASGI sub-app mounted at /mcp."""
    return mcp_server.http_app(path="/")


def create_app() -> FastAPI:
    """Create and configure the ZTE Router Hub FastAPI application."""
    mcp_app = _resolve_mcp_http_app()

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        settings = load_config()
        manager = RouterManager(settings)
        app_instance.state.router_manager = manager
        set_shared_manager(manager)

        async with AsyncExitStack() as stack:
            mcp_lifespan = getattr(mcp_app, "lifespan", None)
            if mcp_lifespan is not None:
                await stack.enter_async_context(mcp_lifespan(mcp_app))
            await manager.start()
            try:
                yield
            finally:
                set_shared_manager(None)
                await manager.stop()

    application = FastAPI(
        title="ZTE Router Hub",
        version="0.1.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(ZteHubError)
    async def zte_hub_error_handler(
        request: Request,
        exc: ZteHubError,
    ) -> JSONResponse:
        del request
        if hasattr(exc, "to_error_response"):
            payload = exc.to_error_response()
        else:
            payload = {
                "error": {
                    "code": exc.code.value if hasattr(exc.code, "value") else str(exc.code),
                    "message": exc.message,
                    "router_id": exc.router_id,
                    "retry_after_seconds": exc.retry_after_seconds,
                    "details": exc.details,
                }
            }
        return JSONResponse(status_code=exc.status_code, content=payload)

    application.include_router(api_v1_router)
    if getattr(mcp_app, "routes", None):
        application.add_route(
            "/mcp",
            mcp_app.routes[0].endpoint,
            methods=["GET", "POST", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )
    application.mount("/mcp", mcp_app)

    _mount_frontend_spa(application)
    return application


def _mount_frontend_spa(application: FastAPI) -> None:
    """Serve built React SPA from frontend/dist with fallback when index.html exists."""
    repo_root = Path(__file__).resolve().parents[2]
    dist_dir = (repo_root / "frontend" / "dist").resolve()
    index_html = dist_dir / "index.html"
    if not index_html.is_file():
        return

    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    reserved_prefixes = ("api", "docs", "redoc", "openapi.json", "mcp")

    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        normalized = full_path.lstrip("/")
        first_segment = normalized.split("/", 1)[0]
        if first_segment in reserved_prefixes:
            raise HTTPException(status_code=404, detail="Not Found")

        if normalized:
            candidate = (dist_dir / normalized).resolve()
            if candidate.is_relative_to(dist_dir) and candidate.is_file():
                return FileResponse(candidate)

        return FileResponse(index_html)


app = create_app()
