"""DHCP, port forwarding, DMZ, DNS, parental controls, WAN Danger Zone, and backup capability endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query

from app.api import get_router_manager
from app.api.v1 import get_zte_actor
from app.schemas import (
    DhcpConfig,
    DhcpUpdateRequest,
    DmzConfig,
    DmzUpdateRequest,
    DnsConfig,
    DnsUpdateRequest,
    ParentalControlRequest,
    ParentalControlRule,
    PortForwardRequest,
    PortForwardRule,
    StaticLeaseRequest,
    WanSummary,
    WriteGuard,
    WriteResult,
)
from app.services.router_manager import RouterManager

router = APIRouter(tags=["network"])


@router.get("/routers/{router_id}/dhcp", response_model=DhcpConfig)
async def get_dhcp_config(
    router_id: str,
    fresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> DhcpConfig:
    """Return DHCP server settings and active leases for a router."""
    return await manager.get_dhcp_config(router_id, fresh=fresh)


@router.patch("/routers/{router_id}/dhcp", response_model=WriteResult)
async def update_dhcp_config(
    router_id: str,
    payload: DhcpUpdateRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or update DHCPv4 pool range, lease time, and LAN DNS servers."""
    return await manager.update_dhcp_config(router_id, payload, actor=actor)


@router.post("/routers/{router_id}/dhcp/static", response_model=WriteResult)
async def set_static_lease(
    router_id: str,
    payload: StaticLeaseRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply a static DHCP reservation add/delete operation."""
    return await manager.set_static_lease(router_id, payload, actor=actor)


@router.get("/routers/{router_id}/port-forwards", response_model=list[PortForwardRule])
async def get_port_forwards(
    router_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> list[PortForwardRule]:
    """List port forwarding rules configured on a router."""
    return await manager.get_port_forwards(router_id)


@router.post("/routers/{router_id}/port-forwards", response_model=WriteResult)
async def set_port_forward(
    router_id: str,
    payload: PortForwardRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply a port forwarding rule add/delete operation."""
    return await manager.set_port_forward(router_id, payload, actor=actor)


@router.get("/routers/{router_id}/dmz", response_model=DmzConfig)
async def get_dmz(
    router_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> DmzConfig:
    """Return DMZ host configuration for a router."""
    return await manager.get_dmz(router_id)


@router.put("/routers/{router_id}/dmz", response_model=WriteResult)
async def set_dmz(
    router_id: str,
    payload: DmzUpdateRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply DMZ host configuration for a router."""
    return await manager.set_dmz(router_id, payload, actor=actor)


@router.get("/routers/{router_id}/dns", response_model=DnsConfig)
async def get_dns(
    router_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> DnsConfig:
    """Return local DNS configuration for a router."""
    return await manager.get_dns(router_id)


@router.put("/routers/{router_id}/dns", response_model=WriteResult)
async def set_dns(
    router_id: str,
    payload: DnsUpdateRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply local DNS configuration for a router."""
    return await manager.set_dns(router_id, payload, actor=actor)


@router.get("/routers/{router_id}/parental-controls", response_model=list[ParentalControlRule])
async def get_parental_controls(
    router_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> list[ParentalControlRule]:
    """List parental control schedule rules configured on a router."""
    return await manager.get_parental_controls(router_id)


@router.post("/routers/{router_id}/parental-controls", response_model=WriteResult)
async def set_parental_control(
    router_id: str,
    payload: ParentalControlRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply a parental control MAC schedule add/delete operation."""
    return await manager.set_parental_control(router_id, payload, actor=actor)


@router.get("/routers/{router_id}/wan", response_model=WanSummary)
async def get_wan_summary(
    router_id: str,
    fresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> WanSummary:
    """Return read-only WAN Danger Zone summary for a router."""
    return await manager.get_wan_summary(router_id, fresh=fresh)


@router.post("/routers/{router_id}/danger-zone/{module}", response_model=WriteResult)
async def guard_danger_zone_write(
    router_id: str,
    module: str,
    payload: WriteGuard = Body(default_factory=WriteGuard),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Enforce Danger Zone protection (returns 403 DANGER_ZONE_BLOCKED by default)."""
    return await manager.guard_danger_zone_write(router_id, module, payload, actor=actor)


@router.get("/backup/capabilities")
async def get_backup_capabilities(
    manager: RouterManager = Depends(get_router_manager),
) -> dict[str, bool]:
    """Return configuration backup capabilities including optional zcu availability."""
    return manager.get_backup_capabilities()
