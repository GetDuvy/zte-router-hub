"""Typer CLI (`ztectl` / `python -m app.cli`) for ZTE Router Hub."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from typing import Any, Literal

import httpx
from rich.console import Console
from rich.table import Table
import typer
import uvicorn

from app.config import load_config
from app.errors import ZteHubError
from app.schemas import (
    BackupRequest,
    BssidClassificationRequest,
    DhcpUpdateRequest,
    DmzUpdateRequest,
    DnsUpdateRequest,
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

app = typer.Typer(help="ZTE Router Hub CLI (ztectl)", no_args_is_help=True)
polling_app = typer.Typer(help="Control background router polling and session logout", no_args_is_help=True)
auth_app = typer.Typer(help="Manage router credentials", no_args_is_help=True)
app.add_typer(polling_app, name="polling")
app.add_typer(auth_app, name="auth")

console = Console()


@dataclass
class CliOptions:
    json_output: bool = False
    mock: bool = False
    dry_run: bool = False
    confirm: bool = False
    api_url: str = "http://127.0.0.1:8000"
    direct: bool = False


def _get_opts(ctx: typer.Context) -> CliOptions:
    return ctx.ensure_object(CliOptions)


def _should_use_api(opts: CliOptions) -> bool:
    if opts.direct or opts.mock:
        return False
    try:
        resp = httpx.get(f"{opts.api_url.rstrip('/')}/api/v1/health", timeout=1.5)
        return resp.status_code == 200
    except Exception:
        return False


def _api_request(
    opts: CliOptions,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> Any:
    clean_params = {k: v for k, v in (params or {}).items() if v is not None}
    url = f"{opts.api_url.rstrip('/')}{path}"
    resp = httpx.request(
        method,
        url,
        params=clean_params,
        json=json_body,
        headers={"X-ZTE-Actor": "cli"},
        timeout=15.0,
    )
    if resp.status_code >= 400:
        try:
            detail = resp.json()
        except Exception:
            detail = resp.text
        typer.echo(json.dumps(detail, indent=2) if opts.json_output else f"Error ({resp.status_code}): {detail}", err=True)
        raise typer.Exit(code=1)
    return resp.json()


async def _run_direct(opts: CliOptions, coro_fn: Any) -> Any:
    if opts.mock:
        os.environ["ZTE_MOCK"] = "true"
    manager = RouterManager(load_config())
    try:
        return await coro_fn(manager)
    finally:
        await manager.stop()


def _execute(opts: CliOptions, method: str, path: str, direct_fn: Any, *, params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> Any:
    try:
        if _should_use_api(opts):
            return _api_request(opts, method, path, params=params, json_body=json_body)
        return asyncio.run(_run_direct(opts, direct_fn))
    except ZteHubError as exc:
        payload = exc.to_error_response() if hasattr(exc, "to_error_response") else {"error": {"code": str(exc.code), "message": exc.message}}
        if opts.json_output:
            typer.echo(json.dumps(payload, indent=2), err=True)
        else:
            typer.echo(f"[{exc.code.value}] {exc.message}", err=True)
        raise typer.Exit(code=1)


def _emit_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


@app.callback()
def main_callback(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output"),
    mock: bool = typer.Option(False, "--mock", help="Run directly in mock mode using XML fixtures"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview mutating operations without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply mutating operations"),
    api_url: str = typer.Option("http://127.0.0.1:8000", "--api-url", help="FastAPI server base URL"),
    direct: bool = typer.Option(False, "--direct", help="Bypass running FastAPI server and use in-process manager"),
) -> None:
    """Configure global CLI options."""
    ctx.obj = CliOptions(
        json_output=json_output,
        mock=mock,
        dry_run=dry_run,
        confirm=confirm,
        api_url=api_url,
        direct=direct,
    )


@app.command("status")
def cmd_status(ctx: typer.Context) -> None:
    """Show overall hub health and router statuses."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        routers = await manager.list_routers()
        return {
            "health": manager.get_health().model_dump(mode="json"),
            "routers": [r.model_dump(mode="json") for r in routers],
        }

    if _should_use_api(opts):
        data = {
            "health": _api_request(opts, "GET", "/api/v1/health"),
            "routers": _api_request(opts, "GET", "/api/v1/routers"),
        }
    else:
        try:
            data = asyncio.run(_run_direct(opts, _direct))
        except ZteHubError as exc:
            typer.echo(f"[{exc.code.value}] {exc.message}", err=True)
            raise typer.Exit(code=1)

    if opts.json_output:
        _emit_json(data)
        return

    health = data["health"]
    console.print(
        f"Status: [bold green]{health['status']}[/] | "
        f"Mock: {health['mock_mode']} | Paused: {health['polling_paused']} | "
        f"Poll: {health['poll_interval_seconds']}s"
    )
    _print_routers_table(data["routers"])


@app.command("routers")
def cmd_routers(ctx: typer.Context) -> None:
    """List configured routers and telemetry."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> list[dict[str, Any]]:
        return [r.model_dump(mode="json") for r in await manager.list_routers()]

    data = _execute(opts, "GET", "/api/v1/routers", _direct)
    if opts.json_output:
        _emit_json(data)
        return
    _print_routers_table(data)


@app.command("devices")
def cmd_devices(
    ctx: typer.Context,
    search: str | None = typer.Option(None, "--search", help="Filter by MAC, IP, hostname, nickname, or tag"),
    router_id: str | None = typer.Option(None, "--router-id", help="Filter by router ID"),
    band: str | None = typer.Option(None, "--band", help="Filter by band (5GHz, 2.4GHz, lan)"),
    status: str | None = typer.Option(None, "--status", help="Filter by status (online, offline, blocked)"),
    include_uplinks: bool = typer.Option(False, "--include-uplinks", help="Include peer router infrastructure uplinks"),
) -> None:
    """List cross-router deduplicated connected devices."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        result = await manager.get_merged_devices(
            search=search,
            router_id=router_id,
            band=band,
            status=status,
            include_uplinks=include_uplinks,
        )
        return result.model_dump(mode="json")

    data = _execute(
        opts,
        "GET",
        "/api/v1/devices",
        _direct,
        params={
            "search": search,
            "router_id": router_id,
            "band": band,
            "status": status,
            "include_uplinks": include_uplinks,
        },
    )
    if opts.json_output:
        _emit_json(data)
        return

    table = Table(title=f"Connected Devices (total={data['total']}, online={data['online_count']}, blocked={data['blocked_count']})")
    table.add_column("MAC")
    table.add_column("IP")
    table.add_column("Name")
    table.add_column("Router")
    table.add_column("Attachment")
    table.add_column("RSSI")
    for dev in data.get("devices", []):
        name = dev.get("nickname") or dev.get("hostname") or "-"
        attach = f"{dev['connection_type']} ({dev['ssid']})" if dev.get("ssid") else dev["connection_type"]
        rssi = f"{dev['rssi_dbm']} dBm" if dev.get("rssi_dbm") is not None else "-"
        table.add_row(dev["mac"], dev.get("ip") or "-", name, dev["router_id"], attach, rssi)
    console.print(table)


@app.command("wifi")
def cmd_wifi(ctx: typer.Context, router_id: str = typer.Argument(..., help="Router ID")) -> None:
    """Show Wi-Fi radios and SSIDs for a router."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.get_wifi_config(router_id)).model_dump(mode="json")

    data = _execute(opts, "GET", f"/api/v1/routers/{router_id}/wifi", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    console.print(f"[bold]{data['router_name']}[/] ({data['model']}) | Band Steering: {data['band_steering_enabled']}")
    table = Table(title="SSIDs")
    table.add_column("Index")
    table.add_column("Band")
    table.add_column("SSID")
    table.add_column("Security")
    table.add_column("Clients")
    for s in data.get("ssids", []):
        table.add_row(str(s["index"]), s["band"], s["ssid"], s["security_mode"], str(s["associated_clients"]))
    console.print(table)


@app.command("wifi-scan")
def cmd_wifi_scan(
    ctx: typer.Context,
    band: str = typer.Option("all", "--band", help="Band filter: all, 2.4GHz, or 5GHz"),
    refresh: bool = typer.Option(False, "--refresh", help="Trigger an active Wi-Fi hardware scan"),
) -> None:
    """Scan surrounding Wi-Fi BSSIDs and channel utilization (read-only)."""
    opts = _get_opts(ctx)
    if band not in ("all", "2.4GHz", "5GHz"):
        typer.echo("Error: --band must be one of: all, 2.4GHz, 5GHz", err=True)
        raise typer.Exit(code=2)
    typed_band: Literal["all", "2.4GHz", "5GHz"] = band  # type: ignore[assignment]

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.scan_wifi_environment(band=typed_band, refresh=refresh)).model_dump(mode="json")

    data = _execute(
        opts,
        "GET",
        "/api/v1/wifi/scan",
        _direct,
        params={"band": typed_band, "refresh": refresh},
    )
    if opts.json_output:
        _emit_json(data)
        return

    console.print(
        f"Wi-Fi Scan ({data['scanner_backend']}) | Total: {data['total_aps']} "
        f"(Owned: {data['owned_aps']}, Neighbor: {data['neighbor_aps']}) | Cached: {data['cached']}"
    )
    table = Table(title=f"Scanned Access Points (band={data['band_filter']})")
    table.add_column("Owner")
    table.add_column("SSID")
    table.add_column("BSSID")
    table.add_column("Vendor")
    table.add_column("Band")
    table.add_column("Ch (Width)")
    table.add_column("RSSI")
    table.add_column("Gen")
    table.add_column("Security")
    for ap in data.get("access_points", []):
        owner_label = ap["ownership"] if ap["ownership"] == "neighbor" else f"{ap['ownership']} (Owned)"
        ch_label = f"{ap['channel']} ({ap['channel_width_mhz']} MHz)"
        if ap.get("is_dfs"):
            ch_label += " DFS"
        table.add_row(
            owner_label,
            ap["ssid"],
            ap["bssid"],
            ap.get("vendor") or "-",
            ap["band"],
            ch_label,
            f"{ap['rssi_dbm']} dBm",
            ap["standard"],
            ap["security"],
        )
    console.print(table)


@app.command("wifi-recommend")
def cmd_wifi_recommend(
    ctx: typer.Context,
    allow_dfs: bool = typer.Option(False, "--allow-dfs", help="Include 5 GHz DFS channels (52-144)"),
) -> None:
    """Score Wi-Fi channels and recommend optimal non-overlapping router pairs."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.recommend_best_wifi_channels(allow_dfs=allow_dfs)).model_dump(mode="json")

    data = _execute(
        opts,
        "GET",
        "/api/v1/wifi/channel-recommendations",
        _direct,
        params={"allow_dfs": allow_dfs},
    )
    if opts.json_output:
        _emit_json(data)
        return

    console.print(
        f"Wi-Fi Channel Recommendations ({data['scanner_backend']}) | "
        f"allow_dfs={data['allow_dfs']} | APs scanned={data['scan_total_aps']}"
    )
    for key, label in (("band_24ghz", "2.4 GHz"), ("band_5ghz", "5 GHz")):
        band_data = data[key]
        console.print(f"[bold]{label}:[/] {band_data['summary']}")
        table = Table(title=f"{label} Best Pair")
        table.add_column("Router")
        table.add_column("Current")
        table.add_column("Recommended")
        table.add_column("Score")
        table.add_column("Stars")
        table.add_column("Reason")
        for item in band_data.get("best_pair", []):
            table.add_row(
                f"{item['router_name']} ({item['router_id']})",
                str(item.get("current_channel") or "-"),
                f"Ch {item['recommended_channel']} ({item['recommended_width_mhz']} MHz)" + (" DFS" if item.get("is_dfs") else ""),
                f"{item['score']}/100",
                "*" * int(item["stars"]),
                item["reason"],
            )
        console.print(table)


@app.command("wifi-classify")
def cmd_wifi_classify(
    ctx: typer.Context,
    bssid: str = typer.Argument(..., help="BSSID MAC address to classify"),
    classification: Literal["owned_repeater", "neighbor"] = typer.Option(
        "owned_repeater", "--classification", help="owned_repeater or neighbor"
    ),
    label: str | None = typer.Option(None, "--label", help="Optional custom repeater label"),
) -> None:
    """Manually classify a Wi-Fi BSSID as an owned repeater or neighbor AP."""
    opts = _get_opts(ctx)
    req = BssidClassificationRequest(classification=classification, label=label)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return await manager.classify_wifi_bssid(bssid, req.classification, label=req.label, actor="cli")

    data = _execute(
        opts,
        "PUT",
        f"/api/v1/wifi/bssid/{bssid}/classification",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    console.print(f"Classified [bold]{data['bssid']}[/] as [green]{data['classification']}[/]")


@app.command("dhcp")
def cmd_dhcp(ctx: typer.Context, router_id: str = typer.Argument(..., help="Router ID")) -> None:
    """Show DHCP settings and leases for a router."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.get_dhcp_config(router_id)).model_dump(mode="json")

    data = _execute(opts, "GET", f"/api/v1/routers/{router_id}/dhcp", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    console.print(f"DHCP ({data['router_id']}): enabled={data['enabled']} range={data.get('start_ip')}-{data.get('end_ip')}")
    table = Table(title="DHCP Leases")
    table.add_column("MAC")
    table.add_column("IP")
    table.add_column("Hostname")
    table.add_column("Static")
    for lease in data.get("leases", []):
        table.add_row(lease["mac"], lease["ip"], lease.get("hostname") or "-", str(lease.get("is_static", False)))
    console.print(table)


@app.command("pon")
def cmd_pon(ctx: typer.Context, router_id: str = typer.Argument(..., help="Router ID")) -> None:
    """Show GPON optical metrics for a router."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.get_pon_metrics(router_id)).model_dump(mode="json")

    data = _execute(opts, "GET", f"/api/v1/routers/{router_id}/pon", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    if not data.get("supported"):
        console.print(f"{router_id}: GPON optical telemetry not supported on this device.")
        return
    console.print(
        f"GPON ({router_id}) [{data.get('signal_health')}]: "
        f"RX={data.get('rx_power_dbm')} dBm | TX={data.get('tx_power_dbm')} dBm | "
        f"Temp={data.get('temperature_c')} C | Voltage={data.get('voltage_v')} V"
    )


@app.command("audit")
def cmd_audit(
    ctx: typer.Context,
    log: bool = typer.Option(False, "--log", help="Read audit.jsonl history instead of running network health audit"),
    limit: int = typer.Option(50, "--limit", help="Max entries to display when --log is set"),
    router_id: str | None = typer.Option(None, "--router-id", help="Filter audit log by router ID"),
    actor: str | None = typer.Option(None, "--actor", help="Filter audit log by actor"),
) -> None:
    """Run the Network Health & Conflict Auditor (or pass --log for audit.jsonl)."""
    if log:
        cmd_audit_log(ctx, limit=limit, router_id=router_id, actor=actor)
        return

    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.audit_network_health()).model_dump(mode="json")

    data = _execute(opts, "GET", "/api/v1/health/audit", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    console.print(f"Network Health Overall: [bold]{data.get('overall_status', 'ok').upper()}[/] | Counts: {data.get('counts')}")
    table = Table(title="Network Health Audit Findings")
    table.add_column("Severity")
    table.add_column("Category")
    table.add_column("Title")
    table.add_column("Recommendation")
    for f in data.get("findings", []):
        table.add_row(f["severity"].upper(), f["category"], f["title"], f["recommendation"])
    console.print(table)


@app.command("audit-log")
def cmd_audit_log(
    ctx: typer.Context,
    limit: int = typer.Option(50, "--limit", help="Max entries to display"),
    router_id: str | None = typer.Option(None, "--router-id", help="Filter by router ID"),
    actor: str | None = typer.Option(None, "--actor", help="Filter by actor"),
) -> None:
    """Inspect recent audit.jsonl log entries."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> list[dict[str, Any]]:
        return [
            e.model_dump(mode="json")
            for e in manager.list_audit_entries(limit=limit, router_id=router_id, actor=actor)
        ]

    data = _execute(
        opts,
        "GET",
        "/api/v1/audit",
        _direct,
        params={"limit": limit, "router_id": router_id, "actor": actor},
    )
    if opts.json_output:
        _emit_json(data)
        return

    table = Table(title="Audit Log")
    table.add_column("Timestamp")
    table.add_column("Actor")
    table.add_column("Router")
    table.add_column("Action")
    table.add_column("Status")
    for entry in data:
        table.add_row(
            str(entry["timestamp"]),
            entry["actor"],
            entry.get("router_id") or "-",
            entry["action"],
            entry["status"],
        )
    console.print(table)


@app.command("unknown-devices")
def cmd_unknown_devices(ctx: typer.Context) -> None:
    """List untrusted/newly seen MAC addresses from the local device registry."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> list[dict[str, Any]]:
        return [item.model_dump(mode="json") for item in manager.list_unknown_devices()]

    data = _execute(opts, "GET", "/api/v1/devices/unknown", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    table = Table(title="Unknown / Untrusted Devices")
    table.add_column("MAC")
    table.add_column("Vendor")
    table.add_column("Hostname")
    table.add_column("Last IP")
    table.add_column("Router")
    for dev in data:
        table.add_row(
            dev["mac"],
            dev.get("vendor") or "-",
            dev.get("last_hostname") or "-",
            dev.get("last_ip") or "-",
            dev.get("last_router_id") or "-",
        )
    console.print(table)


@app.command("trust")
def cmd_trust(
    ctx: typer.Context,
    mac: str = typer.Argument(..., help="Target device MAC address"),
    untrust: bool = typer.Option(False, "--untrust", help="Mark device untrusted instead of trusted"),
) -> None:
    """Mark a device MAC address as trusted or untrusted."""
    opts = _get_opts(ctx)
    trusted = not untrust

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return manager.trust_device(mac, trusted=trusted, actor="cli").model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/devices/{mac}/trust",
        _direct,
        json_body={"trusted": trusted},
    )
    if opts.json_output:
        _emit_json(data)
        return
    console.print(f"Device {data['mac']} trusted={data['trusted']} (vendor={data.get('vendor') or '-'})")


@app.command("topology")
def cmd_topology(ctx: typer.Context) -> None:
    """Show Fiber WAN -> Primary ONT -> Secondary AP -> Clients topology summary."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.get_network_topology()).model_dump(mode="json")

    data = _execute(opts, "GET", "/api/v1/topology", _direct)
    if opts.json_output:
        _emit_json(data)
        return

    console.print(f"Topology summary: {data.get('summary')}")
    for edge in data.get("edges", []):
        console.print(f"  {edge['source']} --[{edge['label']}]--> {edge['target']}")


@polling_app.command("pause")
def cmd_polling_pause(
    ctx: typer.Context,
    router_id: str | None = typer.Option(None, "--router-id", help="Optional single router ID"),
) -> None:
    """Pause background polling and cleanly log out active router sessions."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return await manager.pause_polling(router_id=router_id, actor="cli")

    body = {"router_id": router_id} if router_id else None
    data = _execute(opts, "POST", "/api/v1/polling/pause", _direct, json_body=body)
    if opts.json_output:
        _emit_json(data)
        return
    console.print(f"Polling paused for: {', '.join(data.get('routers', []))}")


@polling_app.command("resume")
def cmd_polling_resume(
    ctx: typer.Context,
    router_id: str | None = typer.Option(None, "--router-id", help="Optional single router ID"),
) -> None:
    """Resume background polling."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return await manager.resume_polling(router_id=router_id, actor="cli")

    body = {"router_id": router_id} if router_id else None
    data = _execute(opts, "POST", "/api/v1/polling/resume", _direct, json_body=body)
    if opts.json_output:
        _emit_json(data)
        return
    console.print(f"Polling resumed for: {', '.join(data.get('routers', []))}")


@auth_app.command("set")
def cmd_auth_set(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    username: str | None = typer.Option(None, "--username", help="Optional router username"),
) -> None:
    """Prompt without echoing and store router credentials securely."""
    opts = _get_opts(ctx)
    password = typer.prompt(f"Password for {router_id}", hide_input=True)

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return manager.update_router_credentials(
            router_id=router_id,
            username=username,
            password=password,
            actor="cli",
        )

    payload: dict[str, Any] = {"password": password}
    if username is not None:
        payload["username"] = username
    data = _execute(
        opts,
        "PUT",
        f"/api/v1/config/routers/{router_id}/credentials",
        _direct,
        json_body=payload,
    )
    if opts.json_output:
        _emit_json(data)
        return
    console.print(f"Stored credentials for {router_id} using backend '{data['backend']}'.")


@app.command("wifi-set")
def cmd_wifi_set(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    band: str | None = typer.Option(None, "--band", help="Target radio band (2.4GHz or 5GHz)"),
    radio_enabled: bool | None = typer.Option(None, "--radio-enabled/--radio-disabled", help="Enable or disable target radio"),
    channel: str | None = typer.Option(None, "--channel", help="Channel number or Auto"),
    channel_width_mhz: int | None = typer.Option(None, "--channel-width", "--channel-width-mhz", help="Channel width (20, 40, 80, 160)"),
    tx_power_percent: int | None = typer.Option(None, "--tx-power", "--tx-power-percent", help="TX power percent"),
    band_steering_enabled: bool | None = typer.Option(None, "--band-steering/--no-band-steering", help="Enable or disable band steering"),
    ssid_index: int | None = typer.Option(None, "--ssid-index", help="Target SSID index"),
    ssid: str | None = typer.Option(None, "--ssid", help="New SSID name"),
    password: str | None = typer.Option(None, "--password", help="New Wi-Fi passphrase"),
    ssid_enabled: bool | None = typer.Option(None, "--ssid-enabled/--ssid-disabled", help="Enable or disable SSID"),
    hidden: bool | None = typer.Option(None, "--hidden/--visible", help="Hide or broadcast SSID"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or apply Wi-Fi radio, band steering, and SSID changes."""
    opts = _get_opts(ctx)
    req = WifiUpdateRequest.model_validate(
        {
            "band": band,
            "radio_enabled": radio_enabled,
            "channel": channel,
            "channel_width_mhz": channel_width_mhz,
            "tx_power_percent": tx_power_percent,
            "band_steering_enabled": band_steering_enabled,
            "ssid_index": ssid_index,
            "ssid": ssid,
            "password": password,
            "ssid_enabled": ssid_enabled,
            "hidden": hidden,
            "dry_run": dry_run or opts.dry_run,
            "confirm": confirm or opts.confirm,
        }
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.update_wifi_config(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "PATCH",
        f"/api/v1/routers/{router_id}/wifi",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("block")
def cmd_block(
    ctx: typer.Context,
    mac: str = typer.Argument(..., help="Target device MAC address"),
    router_id: str | None = typer.Option(None, "--router-id", help="Optional single router ID (default: all enabled routers)"),
    reason: str | None = typer.Option(None, "--reason", help="Optional reason recorded in audit log"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or block a device MAC address via router MAC filter."""
    opts = _get_opts(ctx)
    req = MacFilterRequest(
        router_id=router_id,
        reason=reason,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.block_device(mac, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/devices/{mac}/block",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("unblock")
def cmd_unblock(
    ctx: typer.Context,
    mac: str = typer.Argument(..., help="Target device MAC address"),
    router_id: str | None = typer.Option(None, "--router-id", help="Optional single router ID (default: all enabled routers)"),
    reason: str | None = typer.Option(None, "--reason", help="Optional reason recorded in audit log"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or unblock a device MAC address via router MAC filter."""
    opts = _get_opts(ctx)
    req = MacFilterRequest(
        router_id=router_id,
        reason=reason,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.unblock_device(mac, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/devices/{mac}/unblock",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("static-lease")
def cmd_static_lease(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    mac: str = typer.Option(..., "--mac", help="Device MAC address"),
    ip: str = typer.Option(..., "--ip", help="Static IPv4 address"),
    hostname: str = typer.Option("", "--hostname", help="Optional hostname"),
    action: str = typer.Option("add", "--action", help="add or delete"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or add/delete a static DHCP reservation on a router."""
    opts = _get_opts(ctx)
    req = StaticLeaseRequest.model_validate(
        {
            "mac": mac,
            "ip": ip,
            "hostname": hostname,
            "action": action,
            "dry_run": dry_run or opts.dry_run,
            "confirm": confirm or opts.confirm,
        }
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.set_static_lease(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/routers/{router_id}/dhcp/static",
        _direct,
        json_body=req.model_dump(mode="json"),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("dhcp-set")
def cmd_dhcp_set(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    start_ip: str | None = typer.Option(None, "--start-ip", help="DHCP pool start IPv4"),
    end_ip: str | None = typer.Option(None, "--end-ip", help="DHCP pool end IPv4"),
    lease_time: int | None = typer.Option(None, "--lease-time", help="Lease time in seconds"),
    dns: list[str] | None = typer.Option(None, "--dns", help="LAN DNS IPv4 server (repeatable)"),
    domain: str | None = typer.Option(None, "--domain", help="LAN domain name"),
    allow_peer_overlap: bool = typer.Option(False, "--allow-peer-overlap", help="Allow pool overlap with peer router IP"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", "--apply", help="Confirm and apply changes"),
) -> None:
    """Preview or update DHCP pool range, lease time, and LAN DNS servers."""
    opts = _get_opts(ctx)
    req = DhcpUpdateRequest(
        start_ip=start_ip,
        end_ip=end_ip,
        lease_time_seconds=lease_time,
        dns_servers=dns,
        domain_name=domain,
        allow_peer_ip_overlap=allow_peer_overlap,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.update_dhcp_config(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "PATCH",
        f"/api/v1/routers/{router_id}/dhcp",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)
def cmd_port_forward(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    name: str = typer.Option(..., "--name", help="Port forwarding rule name"),
    external_port: int = typer.Option(..., "--external-port", help="External WAN port"),
    internal_ip: str = typer.Option(..., "--internal-ip", help="Internal LAN IP"),
    internal_port: int = typer.Option(..., "--internal-port", help="Internal LAN port"),
    protocol: str = typer.Option("TCP", "--protocol", help="TCP, UDP, or TCP_UDP"),
    enabled: bool = typer.Option(True, "--enabled/--disabled", help="Rule enabled state"),
    action: str = typer.Option("add", "--action", help="add or delete"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or add/delete a port forwarding rule on a router."""
    opts = _get_opts(ctx)
    req = PortForwardRequest.model_validate(
        {
            "name": name,
            "protocol": protocol,
            "external_port": external_port,
            "internal_ip": internal_ip,
            "internal_port": internal_port,
            "enabled": enabled,
            "action": action,
            "dry_run": dry_run or opts.dry_run,
            "confirm": confirm or opts.confirm,
        }
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.set_port_forward(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/routers/{router_id}/port-forwards",
        _direct,
        json_body=req.model_dump(mode="json"),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("dmz")
def cmd_dmz(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    enabled: bool = typer.Option(..., "--enabled/--disabled", help="Enable or disable DMZ host"),
    internal_ip: str | None = typer.Option(None, "--internal-ip", help="Internal DMZ host IP"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or update DMZ host configuration on a router."""
    opts = _get_opts(ctx)
    req = DmzUpdateRequest(
        enabled=enabled,
        internal_ip=internal_ip,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.set_dmz(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "PUT",
        f"/api/v1/routers/{router_id}/dmz",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("dns")
def cmd_dns(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    servers: list[str] = typer.Option(..., "--server", help="DNS server IP (repeat for multiple)"),
    domain_name: str | None = typer.Option(None, "--domain", "--domain-name", help="Optional local domain name"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or update local DNS servers and domain name on a router."""
    opts = _get_opts(ctx)
    req = DnsUpdateRequest(
        dns_servers=servers,
        domain_name=domain_name,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.set_dns(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "PUT",
        f"/api/v1/routers/{router_id}/dns",
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("reboot")
def cmd_reboot(
    ctx: typer.Context,
    router_id: str | None = typer.Argument(None, help="Router ID or 'all' (omit to reboot all enabled routers)"),
    all_routers: bool = typer.Option(False, "--all", help="Reboot all enabled routers"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or reboot a single router or all enabled routers."""
    opts = _get_opts(ctx)
    target = "all" if all_routers or router_id in (None, "", "all") else router_id
    req = RebootRequest(
        router_id=None if target == "all" else target,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.reboot_router(target, req, actor="cli")).model_dump(mode="json")

    path = "/api/v1/routers/reboot-all" if target == "all" else f"/api/v1/routers/{target}/reboot"
    data = _execute(
        opts,
        "POST",
        path,
        _direct,
        json_body=req.model_dump(mode="json", exclude_none=True),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("backup")
def cmd_backup(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    decrypt_xml: bool = typer.Option(False, "--decrypt-xml", help="Include XML preview if readable or zcu is installed"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview or download and store a router configuration backup."""
    opts = _get_opts(ctx)
    req = BackupRequest(
        decrypt_xml=decrypt_xml,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct(manager: RouterManager) -> dict[str, Any]:
        return (await manager.backup_config(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/routers/{router_id}/backup",
        _direct,
        json_body=req.model_dump(mode="json"),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("guest-wifi")
def cmd_guest_wifi(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    duration: str = typer.Option("2h", "--duration", help="Preset duration (1h, 2h, 4h, 8h)"),
    duration_minutes: int | None = typer.Option(None, "--minutes", help="Custom duration in minutes"),
    ssid_index: int | None = typer.Option(None, "--ssid-index", help="Target SSID index"),
    ssid: str | None = typer.Option(None, "--ssid", help="Optional SSID override"),
    password: str | None = typer.Option(None, "--password", help="Optional passphrase override"),
    disable: bool = typer.Option(False, "--disable", help="Disable Guest Wi-Fi early (requires --ssid-index)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Preview, enable, or disable timed Guest Wi-Fi with automatic expiry."""
    opts = _get_opts(ctx)
    if disable:
        idx = ssid_index or 3
        guard = WriteGuard(dry_run=dry_run or opts.dry_run, confirm=confirm or opts.confirm)

        async def _direct_dis(manager: RouterManager) -> dict[str, Any]:
            return (await manager.disable_guest_wifi(router_id, idx, guard, actor="cli")).model_dump(mode="json")

        data = _execute(
            opts,
            "DELETE",
            f"/api/v1/routers/{router_id}/wifi/guest/{idx}",
            _direct_dis,
            json_body=guard.model_dump(mode="json"),
        )
    else:
        req = GuestWifiEnableRequest.model_validate(
            {
                "ssid_index": ssid_index,
                "duration": duration,
                "duration_minutes": duration_minutes,
                "ssid": ssid,
                "password": password,
                "dry_run": dry_run or opts.dry_run,
                "confirm": confirm or opts.confirm,
            }
        )

        async def _direct_en(manager: RouterManager) -> dict[str, Any]:
            return (await manager.enable_guest_wifi(router_id, req, actor="cli")).model_dump(mode="json")

        data = _execute(
            opts,
            "POST",
            f"/api/v1/routers/{router_id}/wifi/guest",
            _direct_en,
            json_body=req.model_dump(mode="json", exclude_none=True),
        )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("reboot-idle")
def cmd_reboot_idle(
    ctx: typer.Context,
    router_id: str = typer.Argument(..., help="Router ID"),
    threshold_kbps: float = typer.Option(100.0, "--threshold-kbps", help="Traffic threshold in KB/s"),
    sustain_seconds: int = typer.Option(60, "--sustain-seconds", help="Consecutive idle seconds required"),
    max_wait_minutes: int = typer.Option(60, "--max-wait-minutes", help="Max minutes to wait before timing out"),
    cancel: bool = typer.Option(False, "--cancel", help="Cancel a pending idle reboot job"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without applying"),
    confirm: bool = typer.Option(False, "--confirm", help="Confirm and apply changes"),
) -> None:
    """Schedule or cancel a Smart Idle Reboot gated by live router traffic."""
    opts = _get_opts(ctx)
    if cancel:
        async def _direct_cancel(manager: RouterManager) -> dict[str, Any]:
            return manager.cancel_idle_reboot(router_id, actor="cli").model_dump(mode="json")

        data = _execute(opts, "DELETE", f"/api/v1/routers/{router_id}/reboot/idle", _direct_cancel)
        if opts.json_output:
            _emit_json(data)
            return
        console.print(f"Idle reboot cancelled for {router_id} (status={data['status']})")
        return

    req = IdleRebootRequest(
        threshold_kbps=threshold_kbps,
        sustain_seconds=sustain_seconds,
        max_wait_minutes=max_wait_minutes,
        dry_run=dry_run or opts.dry_run,
        confirm=confirm or opts.confirm,
    )

    async def _direct_sched(manager: RouterManager) -> dict[str, Any]:
        return (await manager.schedule_idle_reboot(router_id, req, actor="cli")).model_dump(mode="json")

    data = _execute(
        opts,
        "POST",
        f"/api/v1/routers/{router_id}/reboot/idle",
        _direct_sched,
        json_body=req.model_dump(mode="json"),
    )
    if opts.json_output:
        _emit_json(data)
        return
    _print_write_result(data)


@app.command("backups")
def cmd_backups(
    ctx: typer.Context,
    router_id: str | None = typer.Option(None, "--router-id", help="Filter by router ID"),
) -> None:
    """List locally stored router configuration backups."""
    opts = _get_opts(ctx)

    async def _direct(manager: RouterManager) -> list[dict[str, Any]]:
        return [b.model_dump(mode="json") for b in manager.list_backups(router_id=router_id)]

    data = _execute(opts, "GET", "/api/v1/backups", _direct, params={"router_id": router_id})
    if opts.json_output:
        _emit_json(data)
        return

    table = Table(title="Stored Config Backups")
    table.add_column("Backup ID")
    table.add_column("Router")
    table.add_column("Filename")
    table.add_column("Size (bytes)")
    table.add_column("Created")
    for item in data:
        table.add_row(
            item["backup_id"],
            item["router_id"],
            item["filename"],
            str(item["size_bytes"]),
            str(item["created_at"]),
        )
    console.print(table)


@app.command("serve")
def cmd_serve(
    ctx: typer.Context,
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host"),
    port: int = typer.Option(8000, "--port", help="Bind port"),
) -> None:
    """Start the FastAPI + MCP server via uvicorn."""
    opts = _get_opts(ctx)
    if opts.mock:
        os.environ["ZTE_MOCK"] = "true"
    uvicorn.run("app.main:app", host=host, port=port, reload=False)


def _print_write_result(result: dict[str, Any]) -> None:
    mode = "[yellow]DRY-RUN[/]" if result.get("dry_run") else "[green]APPLIED[/]"
    router_label = result.get("router_id") or "all-routers"
    console.print(
        f"{mode} module=[bold]{result.get('module')}[/] action=[bold]{result.get('action')}[/] "
        f"router={router_label} applied={result.get('applied')} snapshot={result.get('snapshot_id') or '-'}"
    )
    for warning in result.get("warnings") or []:
        console.print(f"[yellow]Warning:[/] {warning}")


def _print_routers_table(routers: list[dict[str, Any]]) -> None:
    table = Table(title="ZTE Routers")
    table.add_column("ID")
    table.add_column("Name")
    table.add_column("Model")
    table.add_column("Role")
    table.add_column("Online")
    table.add_column("WAN IP")
    table.add_column("Clients")
    table.add_column("Session")
    for r in routers:
        session_state = r.get("session", {}).get("state", "unknown")
        table.add_row(
            r["router_id"],
            r["name"],
            r["model"],
            r["role"],
            "yes" if r.get("online") else "no",
            r.get("wan_ip") or "-",
            str(r.get("connected_clients_count", 0)),
            session_state,
        )
    console.print(table)


def main() -> None:
    """Console script entrypoint for ztectl."""
    app()


if __name__ == "__main__":
    main()
