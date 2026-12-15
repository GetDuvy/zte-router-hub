"""Tests for Feature 2: Offline MAC Vendor (OUI) Lookup, SQLite Registry, and Unknown Device Alerts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from app.config import HubConfig, RouterEntry, ServerConfig
from app.core.audit import read_audit_entries
from app.core.device_registry import list_unknown_devices, record_seen_devices, set_device_trust
from app.core.oui import lookup_oui_vendor
from app.main import create_app
from app.schemas import AutomationConfigUpdate, ConnectedDevice
from app.services.router_manager import RouterManager


def test_offline_oui_lookup_and_randomized_mac() -> None:
    assert lookup_oui_vendor("00:03:93:11:22:33") == "Apple"
    assert lookup_oui_vendor("08-3a-f2-aa-bb-cc") == "Espressif"
    assert lookup_oui_vendor("00:02:78:11:22:33") == "Samsung"
    # Locally-administered bit (0x02) -> Randomized / Private MAC
    assert lookup_oui_vendor("02:AA:BB:CC:DD:EE") == "Randomized / Private MAC"
    assert lookup_oui_vendor("invalid") is None


def test_registry_bootstrap_vs_new_device_detection_and_trust(mock_env: Path) -> None:
    # First call on empty registry bootstraps silently (newly_detected == [])
    recs1, newly1 = record_seen_devices(
        [{"mac": "00:03:93:11:22:33", "router_id": "router-1", "ip": "192.168.1.50", "hostname": "demo-mac", "vendor": "Apple"}],
        data_dir=mock_env,
    )
    assert newly1 == []
    assert recs1["00:03:93:11:22:33"]["trusted"] is False
    assert len(list_unknown_devices(mock_env)) == 1

    # Second call with an unseen MAC flags it as newly_detected
    recs2, newly2 = record_seen_devices(
        [
            {"mac": "00:03:93:11:22:33", "router_id": "router-1", "ip": "192.168.1.50", "hostname": "demo-mac", "vendor": "Apple"},
            {"mac": "08:3A:F2:44:55:66", "router_id": "router-2", "ip": "192.168.1.88", "hostname": "", "vendor": "Espressif"},
        ],
        data_dir=mock_env,
    )
    assert len(newly2) == 1
    assert newly2[0]["mac"] == "08:3A:F2:44:55:66"
    assert recs2["08:3A:F2:44:55:66"]["vendor"] == "Espressif"

    # Trusting removes from unknown list
    set_device_trust("00:03:93:11:22:33", trusted=True, data_dir=mock_env)
    remaining = list_unknown_devices(mock_env)
    assert [r["mac"] for r in remaining] == ["08:3A:F2:44:55:66"]


@respx.mock
async def test_unknown_device_emits_audit_and_webhook_and_rest_trust(
    mock_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    webhook_url = "https://webhook.example.invalid/zte-alert"
    webhook_route = respx.post(webhook_url).mock(return_value=httpx.Response(200, json={"ok": True}))

    cfg = HubConfig(
        server=ServerConfig(mock_mode=True),
        routers=[
            RouterEntry(
                id="router-1",
                name="Primary ONT",
                model="F6600P",
                role="primary_ont",
                base_url="http://192.168.1.1",
            )
        ],
        data_dir=mock_env,
    )
    manager = RouterManager(cfg)
    try:
        manager.update_automation_config(AutomationConfigUpdate(webhook_url=webhook_url), actor="ui")
        await manager.poller.poll_all(force=True)
        # First poll bootstraps silently
        await manager.get_merged_devices()
        assert webhook_route.call_count == 0

        # Inject a brand-new unseen MAC on router-1
        c1 = manager.get_client("router-1")
        orig_devices = await c1.get_connected_devices()

        async def _with_new_mac() -> list[ConnectedDevice]:
            return [
                *orig_devices,
                ConnectedDevice(
                    mac="08:3A:F2:77:88:99",
                    ip="192.168.1.199",
                    hostname="",
                    router_id="router-1",
                    router_name="Primary ONT",
                    connection_type="wifi_24",
                    ssid="ExampleNet_2G",
                    rssi_dbm=-61,
                    active=True,
                    seen_on_routers=["router-1"],
                ),
            ]

        monkeypatch.setattr(c1, "get_connected_devices", _with_new_mac)
        await manager.poller.poll_all(force=True)
        merged = await manager.get_merged_devices()
        new_dev = next(d for d in merged.devices if d.mac == "08:3A:F2:77:88:99")
        assert new_dev.vendor == "Espressif"
        assert new_dev.trusted is False

        # Allow webhook background task to finish
        for task in list(manager._webhook_tasks):
            await task
        assert webhook_route.call_count == 1

        entries = read_audit_entries(limit=20, data_dir=mock_env)
        assert any(e.action == "device.unknown_detected" and "08:3A:F2:77:88:99" in (e.message or "") for e in entries)

        # Trusting updates registry + audit
        trusted = manager.trust_device("08:3A:F2:77:88:99", trusted=True, actor="ui")
        assert trusted.trusted is True
    finally:
        await manager.stop()


def test_unknown_devices_and_trust_rest_endpoints(mock_env: Path) -> None:
    app = create_app()
    with TestClient(app) as client:
        unknown_res = client.get("/api/v1/devices/unknown")
        assert unknown_res.status_code == 200
        unknowns = unknown_res.json()
        assert len(unknowns) >= 1
        target_mac = unknowns[0]["mac"]

        trust_res = client.post(f"/api/v1/devices/{target_mac}/trust", json={"trusted": True})
        assert trust_res.status_code == 200
        assert trust_res.json()["trusted"] is True

        unknown_after = client.get("/api/v1/devices/unknown").json()
        assert all(d["mac"] != target_mac for d in unknown_after)
