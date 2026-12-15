"""Health, router status, PON optical telemetry, polling control, reboot, and backup endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.api import get_router_manager
from app.api.v1 import get_zte_actor
from app.schemas import (
    BackupRequest,
    HealthResponse,
    IdleRebootJob,
    IdleRebootRequest,
    NetworkHealthAuditResponse,
    NetworkTopologyResponse,
    PonMetrics,
    RebootRequest,
    RouterStatus,
    StoredBackupItem,
    WriteResult,
)
from app.services.config_backup import resolve_backup_path
from app.services.router_manager import RouterManager

router = APIRouter(tags=["routers"])


class PollingControlRequest(BaseModel):
    """Optional JSON body for pause/resume polling endpoints."""

    router_id: str | None = None


@router.get("/health", response_model=HealthResponse)
async def health(
    manager: RouterManager = Depends(get_router_manager),
) -> HealthResponse:
    """Return service health, mock mode, and safety flags."""
    return manager.get_health()


@router.get("/health/audit", response_model=NetworkHealthAuditResponse)
async def audit_network_health(
    manager: RouterManager = Depends(get_router_manager),
) -> NetworkHealthAuditResponse:
    """Audit both routers for channel overlap, unused SSIDs, Band Steering, DHCP/DNS, RSSI, and PON health."""
    return await manager.audit_network_health()


@router.get("/topology", response_model=NetworkTopologyResponse)
async def get_topology(
    manager: RouterManager = Depends(get_router_manager),
) -> NetworkTopologyResponse:
    """Return Fiber WAN -> Primary ONT -> Secondary AP -> Clients topology graph."""
    return await manager.get_network_topology()


@router.get("/routers", response_model=list[RouterStatus])
async def list_routers(
    manager: RouterManager = Depends(get_router_manager),
) -> list[RouterStatus]:
    """List latest status and rolling telemetry for all enabled routers."""
    return await manager.list_routers()


@router.get("/routers/{router_id}/status", response_model=RouterStatus)
async def get_router_status(
    router_id: str,
    fresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> RouterStatus:
    """Return cached or freshly polled status for a router."""
    return await manager.get_router_status(router_id, fresh=fresh)


@router.get("/routers/{router_id}/pon", response_model=PonMetrics)
async def get_router_pon(
    router_id: str,
    fresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> PonMetrics:
    """Return GPON optical metrics for a router."""
    return await manager.get_pon_metrics(router_id, fresh=fresh)


@router.post("/polling/pause")
async def pause_polling(
    router_id: str | None = Query(default=None),
    body: PollingControlRequest | None = Body(default=None),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> dict[str, Any]:
    """Pause background polling and cleanly log out active router sessions."""
    target = router_id or (body.router_id if body else None)
    return await manager.pause_polling(router_id=target, actor=actor)


@router.post("/polling/resume")
async def resume_polling(
    router_id: str | None = Query(default=None),
    body: PollingControlRequest | None = Body(default=None),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> dict[str, Any]:
    """Resume background polling and perform an immediate refresh."""
    target = router_id or (body.router_id if body else None)
    return await manager.resume_polling(router_id=target, actor=actor)


@router.post("/routers/reboot-all", response_model=WriteResult)
async def reboot_all_routers(
    payload: RebootRequest = Body(default_factory=RebootRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or execute a guarded reboot across all enabled routers."""
    return await manager.reboot_router("all", payload, actor=actor)


@router.post("/routers/{router_id}/reboot", response_model=WriteResult)
async def reboot_router(
    router_id: str,
    payload: RebootRequest = Body(default_factory=RebootRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or execute a guarded reboot for a specific router."""
    return await manager.reboot_router(router_id, payload, actor=actor)


@router.post("/routers/{router_id}/backup", response_model=WriteResult)
async def backup_router_config(
    router_id: str,
    payload: BackupRequest = Body(default_factory=BackupRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or download and store a router configuration backup."""
    return await manager.backup_config(router_id, payload, actor=actor)


@router.get("/routers/reboot/idle", response_model=list[IdleRebootJob])
async def list_idle_reboots(
    manager: RouterManager = Depends(get_router_manager),
) -> list[IdleRebootJob]:
    """List pending and recent Smart Idle Reboot jobs."""
    return manager.list_idle_reboots()


@router.post("/routers/{router_id}/reboot/idle", response_model=WriteResult)
async def schedule_idle_reboot(
    router_id: str,
    payload: IdleRebootRequest = Body(default_factory=IdleRebootRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or schedule a Smart Idle Reboot gated by traffic threshold."""
    return await manager.schedule_idle_reboot(router_id, payload, actor=actor)


@router.delete("/routers/{router_id}/reboot/idle", response_model=IdleRebootJob)
async def cancel_idle_reboot(
    router_id: str,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> IdleRebootJob:
    """Cancel a pending Smart Idle Reboot job."""
    return manager.cancel_idle_reboot(router_id, actor=actor)


@router.get("/backups", response_model=list[StoredBackupItem])
async def list_backups(
    router_id: str | None = Query(default=None),
    manager: RouterManager = Depends(get_router_manager),
) -> list[StoredBackupItem]:
    """List locally archived router configuration backups."""
    return manager.list_backups(router_id=router_id)


@router.get("/backups/{backup_id}/download")
async def download_backup_file(
    backup_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> FileResponse:
    """Stream a stored router configuration backup binary."""
    path = resolve_backup_path(backup_id, data_dir=manager.settings.data_dir)
    return FileResponse(
        path=path,
        media_type="application/octet-stream",
        filename=path.name,
    )
