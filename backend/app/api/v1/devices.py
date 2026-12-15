"""Connected devices, local metadata, and guarded MAC filter endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from app.api import get_router_manager
from app.api.v1 import get_zte_actor
from app.schemas import (
    ConnectedDevice,
    DeviceNicknameUpdate,
    DeviceTrustRequest,
    MacFilterRequest,
    MergedDeviceList,
    UnknownDeviceRecord,
    WriteResult,
)
from app.services.router_manager import RouterManager

router = APIRouter(tags=["devices"])


@router.get("/devices", response_model=MergedDeviceList)
async def list_devices(
    search: str | None = Query(default=None),
    router_id: str | None = Query(default=None),
    band: str | None = Query(default=None),
    status: str | None = Query(default=None),
    include_uplinks: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> MergedDeviceList:
    """List deduplicated devices merged across routers and enriched with primary DHCP."""
    return await manager.get_merged_devices(
        search=search,
        router_id=router_id,
        band=band,
        status=status,
        include_uplinks=include_uplinks,
    )


@router.get("/devices/unknown", response_model=list[UnknownDeviceRecord])
async def list_unknown_devices(
    manager: RouterManager = Depends(get_router_manager),
) -> list[UnknownDeviceRecord]:
    """List untrusted/newly observed devices tracked by the local registry."""
    return manager.list_unknown_devices()


@router.post("/devices/{mac}/trust", response_model=UnknownDeviceRecord)
async def trust_device(
    mac: str,
    payload: DeviceTrustRequest = Body(default_factory=DeviceTrustRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> UnknownDeviceRecord:
    """Mark a device MAC address as trusted or untrusted."""
    return manager.trust_device(mac=mac, trusted=payload.trusted, actor=actor)


@router.put("/devices/{mac}/metadata")
async def update_device_metadata(
    mac: str,
    payload: DeviceNicknameUpdate,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> ConnectedDevice | dict[str, Any]:
    """Update local nickname and tags for a device MAC address."""
    return await manager.update_device_metadata(mac=mac, payload=payload, actor=actor)


@router.post("/devices/{mac}/block", response_model=WriteResult)
async def block_device(
    mac: str,
    payload: MacFilterRequest = Body(default_factory=MacFilterRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply a MAC filter block across both routers (or a single router)."""
    return await manager.block_device(mac=mac, req=payload, actor=actor)


@router.post("/devices/{mac}/unblock", response_model=WriteResult)
async def unblock_device(
    mac: str,
    payload: MacFilterRequest = Body(default_factory=MacFilterRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or remove a MAC filter block across both routers (or a single router)."""
    return await manager.unblock_device(mac=mac, req=payload, actor=actor)
