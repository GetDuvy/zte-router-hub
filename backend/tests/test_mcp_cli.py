"""Tests for FastMCP tools, /mcp Streamable HTTP mount, and ztectl CLI execution."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

import mcp_server
from app.cli import app as cli_app
from app.main import create_app


async def test_fastmcp_tool_listing_and_direct_calls(mock_env: Path) -> None:
    tools = await mcp_server.mcp.list_tools()
    names = {t.name for t in tools}
    expected = {
        "list_routers",
        "get_router_status",
        "list_connected_devices",
        "get_wifi_config",
        "get_dhcp_leases",
        "get_pon_metrics",
        "get_audit_log",
        "pause_polling",
        "resume_polling",
        "scan_wifi_environment",
        "recommend_best_wifi_channels",
        "update_dhcp_config",
        "classify_wifi_bssid",
    }
    assert expected.issubset(names)

    # Ensure standalone fallback manager uses isolated mock_env and does not proxy to port 8000.
    mcp_server._shared_manager = None
    mcp_server._fallback_manager = None
    mcp_server._force_direct = True
    try:
        routers = await mcp_server.list_routers()
        assert [r["router_id"] for r in routers] == ["router-1", "router-2"]

        devices = await mcp_server.list_connected_devices()
        assert devices["total"] >= 8

        pon = await mcp_server.get_pon_metrics("router-1")
        assert pon["supported"] is True

        paused = await mcp_server.pause_polling()
        assert paused["paused"] is True

        resumed = await mcp_server.resume_polling()
        assert resumed["paused"] is False

        # Part 2 MCP tools parity checks
        audit = await mcp_server.audit_network_health()
        assert audit["overall_status"] in {"high", "medium", "low", "ok"}

        topo = await mcp_server.get_network_topology()
        assert len(topo["nodes"]) >= 3

        unknowns = await mcp_server.list_unknown_devices()
        assert isinstance(unknowns, list) and len(unknowns) >= 1
        trusted = await mcp_server.trust_device(unknowns[0]["mac"], trusted=True)
        assert trusted["trusted"] is True

        guest_dry = await mcp_server.enable_guest_wifi("router-1", duration="2h", dry_run=True)
        assert guest_dry["dry_run"] is True and guest_dry["applied"] is False

        idle_dry = await mcp_server.schedule_idle_reboot("router-1", dry_run=True)
        assert idle_dry["dry_run"] is True and idle_dry["applied"] is False

        auto_cfg = await mcp_server.get_automation_config()
        assert "auto_weekly_backup_enabled" in auto_cfg
        assert isinstance(await mcp_server.list_backups(), list)

        wifi_scan = await mcp_server.scan_wifi_environment(band="all", refresh=True)
        assert wifi_scan["scanner_backend"] == "mock"
        assert wifi_scan["total_aps"] >= 7

        wifi_rec = await mcp_server.recommend_best_wifi_channels(allow_dfs=False)
        assert len(wifi_rec["band_24ghz"]["best_pair"]) == 2
        assert len(wifi_rec["band_5ghz"]["best_pair"]) == 2

        dhcp_dry = await mcp_server.update_dhcp_config("router-1", start_ip="192.168.1.20", end_ip="192.168.1.200", dry_run=True)
        assert dhcp_dry["dry_run"] is True and dhcp_dry["applied"] is False

        classified = await mcp_server.classify_wifi_bssid("AA:BB:CC:DD:EE:99", classification="owned_repeater", label="Demo Repeater")
        assert classified["classification"] == "owned_repeater"
    finally:
        if mcp_server._fallback_manager is not None:
            await mcp_server._fallback_manager.stop()
            mcp_server._fallback_manager = None
        mcp_server._force_direct = False


def test_mcp_streamable_http_endpoint_available(mock_env: Path) -> None:
    app = create_app()
    with TestClient(app) as client:
        resp = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-verifier", "version": "0.1.0"},
                },
            },
        )
        assert resp.status_code == 200
        assert "zte-router-hub" in resp.text


def test_ztectl_cli_mock_json_routers_and_devices(mock_env: Path) -> None:
    runner = CliRunner()

    res_routers = runner.invoke(cli_app, ["--mock", "--json", "routers"])
    assert res_routers.exit_code == 0, res_routers.output
    routers_data = json.loads(res_routers.output)
    assert isinstance(routers_data, list)
    assert [r["router_id"] for r in routers_data] == ["router-1", "router-2"]

    res_devices = runner.invoke(cli_app, ["--mock", "--json", "devices"])
    assert res_devices.exit_code == 0, res_devices.output
    devices_data = json.loads(res_devices.output)
    assert devices_data["total"] >= 8
    assert len(devices_data["devices"]) == devices_data["total"]

    res_audit = runner.invoke(cli_app, ["--mock", "--json", "audit"])
    assert res_audit.exit_code == 0, res_audit.output
    audit_data = json.loads(res_audit.output)
    assert audit_data["overall_status"] in {"high", "medium", "low", "ok"}

    res_topo = runner.invoke(cli_app, ["--mock", "--json", "topology"])
    assert res_topo.exit_code == 0, res_topo.output
    topo_data = json.loads(res_topo.output)
    assert len(topo_data["nodes"]) >= 3

    res_unknown = runner.invoke(cli_app, ["--mock", "--json", "unknown-devices"])
    assert res_unknown.exit_code == 0, res_unknown.output
    assert isinstance(json.loads(res_unknown.output), list)

    res_guest = runner.invoke(cli_app, ["--mock", "--json", "--dry-run", "guest-wifi", "router-1", "--duration", "2h"])
    assert res_guest.exit_code == 0, res_guest.output
    assert json.loads(res_guest.output)["dry_run"] is True

    res_idle = runner.invoke(cli_app, ["--mock", "--json", "--dry-run", "reboot-idle", "router-1"])
    assert res_idle.exit_code == 0, res_idle.output
    assert json.loads(res_idle.output)["dry_run"] is True

    res_backups = runner.invoke(cli_app, ["--mock", "--json", "backups"])
    assert res_backups.exit_code == 0, res_backups.output
    assert isinstance(json.loads(res_backups.output), list)

    res_wifi_scan = runner.invoke(cli_app, ["--mock", "--json", "wifi-scan", "--band", "2.4GHz", "--refresh"])
    assert res_wifi_scan.exit_code == 0, res_wifi_scan.output
    wifi_scan_data = json.loads(res_wifi_scan.output)
    assert wifi_scan_data["scanner_backend"] == "mock"
    assert wifi_scan_data["band_filter"] == "2.4GHz"
    assert all(ap["band"] == "2.4GHz" for ap in wifi_scan_data["access_points"])

    res_wifi_rec = runner.invoke(cli_app, ["--mock", "--json", "wifi-recommend", "--allow-dfs"])
    assert res_wifi_rec.exit_code == 0, res_wifi_rec.output
    wifi_rec_data = json.loads(res_wifi_rec.output)
    assert wifi_rec_data["allow_dfs"] is True
    assert len(wifi_rec_data["band_24ghz"]["best_pair"]) == 2
    assert len(wifi_rec_data["band_5ghz"]["best_pair"]) == 2

    res_dhcp_set = runner.invoke(
        cli_app,
        ["--mock", "--json", "--dry-run", "dhcp-set", "router-1", "--start-ip", "192.168.1.10", "--end-ip", "192.168.1.200"],
    )
    assert res_dhcp_set.exit_code == 0, res_dhcp_set.output
    assert json.loads(res_dhcp_set.output)["dry_run"] is True

    res_classify = runner.invoke(
        cli_app,
        ["--mock", "--json", "wifi-classify", "AA:BB:CC:DD:EE:88", "--classification", "owned_repeater"],
    )
    assert res_classify.exit_code == 0, res_classify.output
    assert json.loads(res_classify.output)["classification"] == "owned_repeater"
