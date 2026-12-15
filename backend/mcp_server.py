"""FastMCP server for ZTE Router Hub (Streamable HTTP at /mcp and standalone stdio)."""

from __future__ import annotations

import argparse
import asyncio
import os
from typing import Any, Literal

from fastmcp import FastMCP
import httpx

from app.config import load_config
from app.schemas import (
    AutomationConfigUpdate,
    BackupRequest,
    BssidClassificationRequest,
    DhcpUpdateRequest,
    GuestWifiEnableRequest,
    IdleRebootRequest,
    MacFilterRequest,
    PortForwardRequest,
    RebootRequest,
    StaticLeaseRequest,
    WifiUpdateRequest,
    WriteGuard,
)
from app.services.router_manager import RouterManager

mcp = FastMCP("zte-router-hub")

_shared_manager: RouterManager | None = None
_fallback_manager: RouterManager | None = None
_fallback_loop: asyncio.AbstractEventLoop | None = None
_api_base_url: str = os.environ.get("ZTE_API_URL", "http://127.0.0.1:8000").rstrip("/")
_force_direct: bool = False


def set_shared_manager(manager: RouterManager | None) -> None:
    """Attach the live FastAPI RouterManager for in-process /mcp requests."""
    global _shared_manager
    _shared_manager = manager


async def _should_proxy_to_api() -> bool:
    """Check whether standalone stdio MCP should proxy to a running FastAPI server."""
    if _shared_manager is not None or _force_direct:
        return False
    try:
        async with httpx.AsyncClient(base_url=_api_base_url, timeout=1.5) as client:
            resp = await client.get("/api/v1/health")
            return resp.status_code == 200
    except Exception:
        return False


async def _get_direct_manager() -> RouterManager:
    """Return the shared RouterManager or lazily start a standalone fallback manager."""
    global _fallback_manager, _fallback_loop
    if _shared_manager is not None:
        return _shared_manager
    current_loop = asyncio.get_running_loop()
    if _fallback_manager is None or _fallback_loop is not current_loop or _fallback_loop.is_closed():
        _fallback_manager = RouterManager(load_config())
        _fallback_loop = current_loop
        await _fallback_manager.start()
    return _fallback_manager


async def _proxy_request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> Any:
    """Forward a tool call to the running FastAPI instance."""
    clean_params = {k: v for k, v in (params or {}).items() if v is not None}
    async with httpx.AsyncClient(base_url=_api_base_url, timeout=15.0) as client:
        resp = await client.request(
            method,
            path,
            params=clean_params,
            json=json_body,
            headers={"X-ZTE-Actor": "mcp"},
        )
        resp.raise_for_status()
        return resp.json()


@mcp.tool()
async def list_routers() -> list[dict[str, Any]]:
    """List all configured ZTE routers with health, session state, and telemetry."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/routers")
    manager = await _get_direct_manager()
    return [item.model_dump(mode="json") for item in await manager.list_routers()]


@mcp.tool()
async def get_router_status(router_id: str, fresh: bool = False) -> dict[str, Any]:
    """Get detailed status, optical state, and rolling throughput for a specific router."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            f"/api/v1/routers/{router_id}/status",
            params={"fresh": fresh},
        )
    manager = await _get_direct_manager()
    return (await manager.get_router_status(router_id, fresh=fresh)).model_dump(mode="json")


@mcp.tool()
async def list_connected_devices(
    search: str | None = None,
    router_id: str | None = None,
    band: str | None = None,
    status: str | None = None,
    include_uplinks: bool = False,
) -> dict[str, Any]:
    """List cross-router deduplicated clients enriched with primary DHCP leases and metadata."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            "/api/v1/devices",
            params={
                "search": search,
                "router_id": router_id,
                "band": band,
                "status": status,
                "include_uplinks": include_uplinks,
            },
        )
    manager = await _get_direct_manager()
    result = await manager.get_merged_devices(
        search=search,
        router_id=router_id,
        band=band,
        status=status,
        include_uplinks=include_uplinks,
    )
    return result.model_dump(mode="json")


@mcp.tool()
async def get_wifi_config(router_id: str, fresh: bool = False) -> dict[str, Any]:
    """Get Wi-Fi radio and SSID configuration (passwords masked) for a router."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            f"/api/v1/routers/{router_id}/wifi",
            params={"fresh": fresh},
        )
    manager = await _get_direct_manager()
    return (await manager.get_wifi_config(router_id, fresh=fresh)).model_dump(mode="json")


@mcp.tool()
async def scan_wifi_environment(
    band: Literal["all", "2.4GHz", "5GHz"] = "all",
    refresh: bool = True,
) -> dict[str, Any]:
    """Read-only Wi-Fi spectrum & neighbor BSSID scan across 2.4 GHz and 5 GHz."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            "/api/v1/wifi/scan",
            params={"band": band, "refresh": refresh},
        )
    manager = await _get_direct_manager()
    return (await manager.scan_wifi_environment(band=band, refresh=refresh)).model_dump(mode="json")


@mcp.tool()
async def recommend_best_wifi_channels(allow_dfs: bool = False) -> dict[str, Any]:
    """Read-only channel scorer and non-overlapping pair recommender with dry_run=True update_wifi_config payloads."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            "/api/v1/wifi/channel-recommendations",
            params={"allow_dfs": allow_dfs},
        )
    manager = await _get_direct_manager()
    return (await manager.recommend_best_wifi_channels(allow_dfs=allow_dfs)).model_dump(mode="json")


@mcp.tool()
async def classify_wifi_bssid(
    bssid: str,
    classification: Literal["owned_repeater", "neighbor"] = "owned_repeater",
    label: str | None = None,
) -> dict[str, Any]:
    """Classify a detected Wi-Fi BSSID as owned_repeater (excluded from neighbor interference) or neighbor."""
    req = BssidClassificationRequest(classification=classification, label=label)
    if await _should_proxy_to_api():
        return await _proxy_request(
            "PUT",
            f"/api/v1/wifi/bssid/{bssid}/classification",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return await manager.classify_wifi_bssid(bssid, req.classification, label=req.label, actor="mcp")


@mcp.tool()
async def get_dhcp_leases(router_id: str, fresh: bool = False) -> dict[str, Any]:
    """Get DHCP server state and active/static leases for a router."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            f"/api/v1/routers/{router_id}/dhcp",
            params={"fresh": fresh},
        )
    manager = await _get_direct_manager()
    return (await manager.get_dhcp_config(router_id, fresh=fresh)).model_dump(mode="json")


@mcp.tool()
async def get_pon_metrics(router_id: str, fresh: bool = False) -> dict[str, Any]:
    """Get GPON optical transceiver telemetry (RX/TX dBm, temperature, voltage) for a router."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            f"/api/v1/routers/{router_id}/pon",
            params={"fresh": fresh},
        )
    manager = await _get_direct_manager()
    return (await manager.get_pon_metrics(router_id, fresh=fresh)).model_dump(mode="json")


@mcp.tool()
async def get_audit_log(
    limit: int = 50,
    router_id: str | None = None,
    actor: str | None = None,
) -> list[dict[str, Any]]:
    """Read recent redacted entries from the append-only audit log."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "GET",
            "/api/v1/audit",
            params={"limit": limit, "router_id": router_id, "actor": actor},
        )
    manager = await _get_direct_manager()
    return [
        entry.model_dump(mode="json")
        for entry in manager.list_audit_entries(limit=limit, router_id=router_id, actor=actor)
    ]


@mcp.tool()
async def pause_polling(router_id: str | None = None) -> dict[str, Any]:
    """Pause background polling and cleanly log out active router sessions."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            "/api/v1/polling/pause",
            json_body={"router_id": router_id} if router_id else None,
        )
    manager = await _get_direct_manager()
    return await manager.pause_polling(router_id=router_id, actor="mcp")


@mcp.tool()
async def resume_polling(router_id: str | None = None) -> dict[str, Any]:
    """Resume background polling and perform an immediate refresh."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            "/api/v1/polling/resume",
            json_body={"router_id": router_id} if router_id else None,
        )
    manager = await _get_direct_manager()
    return await manager.resume_polling(router_id=router_id, actor="mcp")


@mcp.tool()
async def update_wifi_config(
    router_id: str,
    band: Literal["2.4GHz", "5GHz"] | None = None,
    radio_enabled: bool | None = None,
    channel: str | None = None,
    channel_width_mhz: Literal[20, 40, 80, 160] | None = None,
    tx_power_percent: int | None = None,
    band_steering_enabled: bool | None = None,
    ssid_index: int | None = None,
    ssid: str | None = None,
    password: str | None = None,
    ssid_enabled: bool | None = None,
    hidden: bool | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or apply Wi-Fi radio, band steering, and SSID updates (dry_run=True by default)."""
    req = WifiUpdateRequest(
        band=band,
        radio_enabled=radio_enabled,
        channel=channel,
        channel_width_mhz=channel_width_mhz,
        tx_power_percent=tx_power_percent,
        band_steering_enabled=band_steering_enabled,
        ssid_index=ssid_index,
        ssid=ssid,
        password=password,
        ssid_enabled=ssid_enabled,
        hidden=hidden,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "PATCH",
            f"/api/v1/routers/{router_id}/wifi",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return (await manager.update_wifi_config(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def block_device(
    mac: str,
    router_id: str | None = None,
    reason: str | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or block a device MAC across all enabled routers or a single router (dry_run=True by default)."""
    req = MacFilterRequest(
        router_id=router_id,
        reason=reason,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/devices/{mac}/block",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return (await manager.block_device(mac, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def unblock_device(
    mac: str,
    router_id: str | None = None,
    reason: str | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or unblock a device MAC across all enabled routers or a single router (dry_run=True by default)."""
    req = MacFilterRequest(
        router_id=router_id,
        reason=reason,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/devices/{mac}/unblock",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return (await manager.unblock_device(mac, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def set_static_lease(
    router_id: str,
    mac: str,
    ip: str,
    hostname: str = "",
    action: Literal["add", "delete"] = "add",
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or add/delete a static DHCP IP reservation on a router (dry_run=True by default)."""
    req = StaticLeaseRequest(
        mac=mac,
        ip=ip,
        hostname=hostname,
        action=action,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/routers/{router_id}/dhcp/static",
            json_body=req.model_dump(mode="json"),
        )
    manager = await _get_direct_manager()
    return (await manager.set_static_lease(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def update_dhcp_config(
    router_id: str,
    start_ip: str | None = None,
    end_ip: str | None = None,
    lease_time_seconds: int | None = None,
    dns_servers: list[str] | None = None,
    domain_name: str | None = None,
    enabled: bool | None = None,
    allow_peer_ip_overlap: bool = False,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or update DHCPv4 pool range, lease time, and LAN DNS with peer-IP overlap validation (dry_run=True by default)."""
    req = DhcpUpdateRequest(
        enabled=enabled,
        start_ip=start_ip,
        end_ip=end_ip,
        lease_time_seconds=lease_time_seconds,
        dns_servers=dns_servers,
        domain_name=domain_name,
        allow_peer_ip_overlap=allow_peer_ip_overlap,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "PATCH",
            f"/api/v1/routers/{router_id}/dhcp",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return (await manager.update_dhcp_config(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def set_port_forward(
    router_id: str,
    name: str,
    external_port: int,
    internal_ip: str,
    internal_port: int,
    protocol: Literal["TCP", "UDP", "TCP_UDP"] = "TCP",
    enabled: bool = True,
    action: Literal["add", "delete"] = "add",
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or add/delete a firewall port forwarding rule on a router (dry_run=True by default)."""
    req = PortForwardRequest(
        name=name,
        protocol=protocol,
        external_port=external_port,
        internal_ip=internal_ip,
        internal_port=internal_port,
        enabled=enabled,
        action=action,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/routers/{router_id}/port-forwards",
            json_body=req.model_dump(mode="json"),
        )
    manager = await _get_direct_manager()
    return (await manager.set_port_forward(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def reboot_router(
    router_id: str | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or reboot a specific router or all enabled routers (dry_run=True by default)."""
    req = RebootRequest(router_id=router_id, dry_run=dry_run, confirm=confirm)
    if await _should_proxy_to_api():
        path = (
            "/api/v1/routers/reboot-all"
            if router_id in (None, "", "all")
            else f"/api/v1/routers/{router_id}/reboot"
        )
        return await _proxy_request("POST", path, json_body=req.model_dump(mode="json", exclude_none=True))
    manager = await _get_direct_manager()
    return (await manager.reboot_router(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def backup_config(
    router_id: str,
    decrypt_xml: bool = False,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or download and archive a router configuration backup (dry_run=True by default)."""
    req = BackupRequest(decrypt_xml=decrypt_xml, dry_run=dry_run, confirm=confirm)
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/routers/{router_id}/backup",
            json_body=req.model_dump(mode="json"),
        )
    manager = await _get_direct_manager()
    return (await manager.backup_config(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def audit_network_health() -> dict[str, Any]:
    """Audit both routers for channel overlap, unused SSIDs, Band Steering mismatches, DHCP/DNS issues, weak RSSI, and PON health."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/health/audit")
    manager = await _get_direct_manager()
    return (await manager.audit_network_health()).model_dump(mode="json")


@mcp.tool()
async def list_unknown_devices() -> list[dict[str, Any]]:
    """List untrusted or newly seen devices tracked in the local registry."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/devices/unknown")
    manager = await _get_direct_manager()
    return [item.model_dump(mode="json") for item in manager.list_unknown_devices()]


@mcp.tool()
async def trust_device(mac: str, trusted: bool = True) -> dict[str, Any]:
    """Mark a device MAC address as trusted (or untrusted) in the local registry."""
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/devices/{mac}/trust",
            json_body={"trusted": trusted},
        )
    manager = await _get_direct_manager()
    return manager.trust_device(mac, trusted=trusted, actor="mcp").model_dump(mode="json")


@mcp.tool()
async def get_network_topology() -> dict[str, Any]:
    """Get Fiber WAN -> Primary ONT -> Secondary AP -> Connected Clients topology graph."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/topology")
    manager = await _get_direct_manager()
    return (await manager.get_network_topology()).model_dump(mode="json")


@mcp.tool()
async def enable_guest_wifi(
    router_id: str,
    ssid_index: int | None = None,
    duration: Literal["1h", "2h", "4h", "8h"] = "2h",
    duration_minutes: int | None = None,
    ssid: str | None = None,
    password: str | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or enable Guest Wi-Fi for a fixed duration with automatic expiry (dry_run=True by default)."""
    req = GuestWifiEnableRequest(
        ssid_index=ssid_index,
        duration=duration,
        duration_minutes=duration_minutes,
        ssid=ssid,
        password=password,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/routers/{router_id}/wifi/guest",
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return (await manager.enable_guest_wifi(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def list_guest_wifi_timers() -> list[dict[str, Any]]:
    """List active timed Guest Wi-Fi auto-disable timers."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/wifi/guest/timers")
    manager = await _get_direct_manager()
    return [t.model_dump(mode="json") for t in manager.list_guest_wifi_timers()]


@mcp.tool()
async def disable_guest_wifi(
    router_id: str,
    ssid_index: int,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or disable a Guest Wi-Fi SSID early and clear its timer (dry_run=True by default)."""
    req = WriteGuard(dry_run=dry_run, confirm=confirm)
    if await _should_proxy_to_api():
        return await _proxy_request(
            "DELETE",
            f"/api/v1/routers/{router_id}/wifi/guest/{ssid_index}",
            json_body=req.model_dump(mode="json"),
        )
    manager = await _get_direct_manager()
    return (await manager.disable_guest_wifi(router_id, ssid_index, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def schedule_idle_reboot(
    router_id: str,
    threshold_kbps: float = 100.0,
    sustain_seconds: int = 60,
    max_wait_minutes: int = 60,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict[str, Any]:
    """Preview or schedule a Smart Idle Reboot that waits until traffic stays below threshold (dry_run=True by default)."""
    req = IdleRebootRequest(
        threshold_kbps=threshold_kbps,
        sustain_seconds=sustain_seconds,
        max_wait_minutes=max_wait_minutes,
        dry_run=dry_run,
        confirm=confirm,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "POST",
            f"/api/v1/routers/{router_id}/reboot/idle",
            json_body=req.model_dump(mode="json"),
        )
    manager = await _get_direct_manager()
    return (await manager.schedule_idle_reboot(router_id, req, actor="mcp")).model_dump(mode="json")


@mcp.tool()
async def list_idle_reboots() -> list[dict[str, Any]]:
    """List pending and recent Smart Idle Reboot jobs."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/routers/reboot/idle")
    manager = await _get_direct_manager()
    return [job.model_dump(mode="json") for job in manager.list_idle_reboots()]


@mcp.tool()
async def cancel_idle_reboot(router_id: str) -> dict[str, Any]:
    """Cancel a pending Smart Idle Reboot job."""
    if await _should_proxy_to_api():
        return await _proxy_request("DELETE", f"/api/v1/routers/{router_id}/reboot/idle")
    manager = await _get_direct_manager()
    return manager.cancel_idle_reboot(router_id, actor="mcp").model_dump(mode="json")


@mcp.tool()
async def list_backups(router_id: str | None = None) -> list[dict[str, Any]]:
    """List locally stored config.bin backups."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/backups", params={"router_id": router_id})
    manager = await _get_direct_manager()
    return [b.model_dump(mode="json") for b in manager.list_backups(router_id=router_id)]


@mcp.tool()
async def get_automation_config() -> dict[str, Any]:
    """Get new-device webhook alert and weekly config backup schedule settings."""
    if await _should_proxy_to_api():
        return await _proxy_request("GET", "/api/v1/config/automation")
    manager = await _get_direct_manager()
    return manager.get_automation_config().model_dump(mode="json")


@mcp.tool()
async def update_automation_config(
    webhook_url: str | None = None,
    clear_webhook: bool = False,
    auto_weekly_backup_enabled: bool | None = None,
    backup_retention_per_router: int | None = None,
    backup_interval_days: int | None = None,
) -> dict[str, Any]:
    """Update new-device webhook alert URL and automatic weekly config backup schedule."""
    payload = AutomationConfigUpdate(
        webhook_url=webhook_url,
        clear_webhook=clear_webhook,
        auto_weekly_backup_enabled=auto_weekly_backup_enabled,
        backup_retention_per_router=backup_retention_per_router,
        backup_interval_days=backup_interval_days,
    )
    if await _should_proxy_to_api():
        return await _proxy_request(
            "PUT",
            "/api/v1/config/automation",
            json_body=payload.model_dump(mode="json", exclude_none=True),
        )
    manager = await _get_direct_manager()
    return manager.update_automation_config(payload, actor="mcp").model_dump(mode="json")


def main() -> None:
    """Run the ZTE Router Hub MCP server over stdio."""
    global _api_base_url, _force_direct
    parser = argparse.ArgumentParser(description="ZTE Router Hub MCP Server")
    parser.add_argument("--mock", action="store_true", help="Run fallback manager in mock mode")
    parser.add_argument("--direct", action="store_true", help="Do not proxy to FastAPI")
    parser.add_argument(
        "--api-url",
        default=os.environ.get("ZTE_API_URL", "http://127.0.0.1:8000"),
        help="FastAPI base URL to proxy to when reachable",
    )
    args = parser.parse_args()

    if args.mock:
        os.environ["ZTE_MOCK"] = "true"
        _force_direct = True
    if args.direct:
        _force_direct = True
    _api_base_url = args.api_url.rstrip("/")

    mcp.run()


if __name__ == "__main__":
    main()
