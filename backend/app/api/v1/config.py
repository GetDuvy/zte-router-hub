"""Router configuration and credential management endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from app.api import get_router_manager
from app.api.v1 import get_zte_actor
from app.schemas import (
    AutomationConfig,
    AutomationConfigUpdate,
    CredentialsUpdate,
    RouterConfigItem,
    RouterConfigUpdate,
)
from app.services.router_manager import RouterManager

router = APIRouter(tags=["config"])


@router.get("/config/routers", response_model=list[RouterConfigItem])
async def list_router_configs(
    manager: RouterManager = Depends(get_router_manager),
) -> list[RouterConfigItem]:
    """List configured routers without exposing secrets."""
    return manager.get_router_configs()


@router.put("/config/routers/{router_id}", response_model=RouterConfigItem)
async def update_router_config(
    router_id: str,
    payload: RouterConfigUpdate,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> RouterConfigItem:
    """Update non-secret router configuration while preserving safety flags."""
    return manager.update_router_config(router_id=router_id, update=payload, actor=actor)


@router.put("/config/routers/{router_id}/credentials")
async def update_router_credentials(
    router_id: str,
    payload: CredentialsUpdate,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> dict[str, Any]:
    """Store router password in OS keyring or encrypted fallback store."""
    return manager.update_router_credentials(
        router_id=router_id,
        username=payload.username,
        password=payload.password,
        actor=actor,
    )


@router.get("/config/automation", response_model=AutomationConfig)
async def get_automation_config(
    manager: RouterManager = Depends(get_router_manager),
) -> AutomationConfig:
    """Get new-device webhook alert and weekly config backup settings."""
    return manager.get_automation_config()


@router.put("/config/automation", response_model=AutomationConfig)
async def update_automation_config(
    payload: AutomationConfigUpdate,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> AutomationConfig:
    """Update new-device webhook alert and weekly config backup settings."""
    return manager.update_automation_config(payload, actor=actor)
