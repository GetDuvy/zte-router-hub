"""Wi-Fi radio, SSID, QR payload, and guarded Wi-Fi write endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Body, Depends, Query

from app.api import get_router_manager
from app.api.v1 import get_zte_actor
from app.schemas import (
    BssidClassificationRequest,
    GuestWifiEnableRequest,
    GuestWifiTimer,
    WifiChannelRecommendationsResponse,
    WifiConfig,
    WifiQrResponse,
    WifiScanResponse,
    WifiUpdateRequest,
    WriteGuard,
    WriteResult,
)
from app.services.router_manager import RouterManager

router = APIRouter(tags=["wifi"])


@router.get("/routers/{router_id}/wifi", response_model=WifiConfig)
async def get_wifi_config(
    router_id: str,
    fresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> WifiConfig:
    """Return Wi-Fi radios and SSIDs for a router."""
    return await manager.get_wifi_config(router_id, fresh=fresh)


@router.get("/routers/{router_id}/wifi/{ssid_index}/qr", response_model=WifiQrResponse)
async def get_wifi_qr(
    router_id: str,
    ssid_index: int,
    manager: RouterManager = Depends(get_router_manager),
) -> WifiQrResponse:
    """Return Wi-Fi QR payload for local client-side SVG QR rendering."""
    return await manager.get_wifi_qr(router_id, ssid_index=ssid_index)


@router.patch("/routers/{router_id}/wifi", response_model=WriteResult)
async def update_wifi_config(
    router_id: str,
    payload: WifiUpdateRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or apply Wi-Fi radio, band steering, and SSID changes."""
    return await manager.update_wifi_config(router_id, payload, actor=actor)


@router.get("/wifi/guest/timers", response_model=list[GuestWifiTimer])
async def list_guest_wifi_timers(
    manager: RouterManager = Depends(get_router_manager),
) -> list[GuestWifiTimer]:
    """List active timed Guest Wi-Fi auto-disable timers."""
    return manager.list_guest_wifi_timers()


@router.post("/routers/{router_id}/wifi/guest", response_model=WriteResult)
async def enable_guest_wifi(
    router_id: str,
    payload: GuestWifiEnableRequest = Body(default_factory=GuestWifiEnableRequest),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or enable Guest Wi-Fi for a fixed duration with automatic expiry."""
    return await manager.enable_guest_wifi(router_id, payload, actor=actor)


@router.delete("/routers/{router_id}/wifi/guest/{ssid_index}", response_model=WriteResult)
async def disable_guest_wifi(
    router_id: str,
    ssid_index: int,
    payload: WriteGuard = Body(default_factory=WriteGuard),
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> WriteResult:
    """Preview or disable a Guest Wi-Fi SSID early and clear its timer."""
    return await manager.disable_guest_wifi(router_id, ssid_index, payload, actor=actor)


@router.get("/wifi/scan", response_model=WifiScanResponse)
async def scan_wifi_environment(
    band: Literal["all", "2.4GHz", "5GHz"] = Query(default="all"),
    refresh: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> WifiScanResponse:
    """Run a read-only Wi-Fi spectrum & neighbor BSSID scan (cached ~5s unless refresh=true)."""
    return await manager.scan_wifi_environment(band=band, refresh=refresh)


@router.get("/wifi/channel-recommendations", response_model=WifiChannelRecommendationsResponse)
async def recommend_wifi_channels(
    allow_dfs: bool = Query(default=False),
    manager: RouterManager = Depends(get_router_manager),
) -> WifiChannelRecommendationsResponse:
    """Score 2.4 GHz & 5 GHz channels and recommend non-overlapping pairs for both routers."""
    return await manager.recommend_best_wifi_channels(allow_dfs=allow_dfs)


@router.put("/wifi/bssid/{bssid}/classification")
async def classify_wifi_bssid(
    bssid: str,
    payload: BssidClassificationRequest,
    manager: RouterManager = Depends(get_router_manager),
    actor: str = Depends(get_zte_actor),
) -> dict[str, str]:
    """Manually classify a scanned Wi-Fi BSSID as owned_repeater or neighbor."""
    return await manager.classify_wifi_bssid(
        bssid,
        payload.classification,
        label=payload.label,
        actor=actor,
    )
