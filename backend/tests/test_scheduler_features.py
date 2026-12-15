"""Tests for Feature 3 (Topology) & Feature 4 (Timed Guest Wi-Fi, Smart Idle Reboot, Weekly Backups)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import HubConfig, RouterEntry, ServerConfig, load_config
from app.core.audit import read_audit_entries
from app.core.device_registry import upsert_guest_timer
from app.main import create_app
from app.schemas import AutomationConfigUpdate, GuestWifiEnableRequest, IdleRebootRequest
from app.services.config_backup import prune_router_backups, save_backup_file
from app.services.router_manager import RouterManager


async def test_timed_guest_wifi_persistence_and_auto_expiry(mock_env: Path) -> None:
    """Verify Guest Wi-Fi enable -> persistence across restart -> auto-disable when expired."""
    cfg = load_config(mock_env)
    m1 = RouterManager(cfg)
    try:
        await m1.poller.poll_all(force=True)
        dry = await m1.enable_guest_wifi("router-1", GuestWifiEnableRequest(duration="2h", dry_run=True), actor="ui")
        assert dry.dry_run is True
        assert dry.applied is False

        applied = await m1.enable_guest_wifi(
            "router-1",
            GuestWifiEnableRequest(duration="1h", confirm=True),
            actor="ui",
        )
        assert applied.applied is True
        assert applied.after["ssid"] == "ExampleGuest"
        assert applied.after["wifi_qr_payload"].startswith("WIFI:T:")
    finally:
        await m1.stop()

    # Simulate server restart: new RouterManager instance loads active timer from SQLite
    m2 = RouterManager(load_config(mock_env))
    try:
        timers = m2.list_guest_wifi_timers()
        assert len(timers) == 1
        assert timers[0].router_id == "router-1"
        assert timers[0].ssid_index == 3

        # Simulate expired timer and run scheduler tick
        expired_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        upsert_guest_timer(
            router_id="router-1",
            ssid_index=3,
            ssid="ExampleGuest",
            enabled_at=expired_at - timedelta(hours=1),
            expires_at=expired_at,
            data_dir=mock_env,
        )
        await m2.scheduler.run_once()

        assert m2.list_guest_wifi_timers() == []
        wifi1 = await m2.get_wifi_config("router-1")
        guest_ssid = next(s for s in wifi1.ssids if s.index == 3)
        assert guest_ssid.enabled is False

        entries = read_audit_entries(limit=10, data_dir=mock_env)
        assert any(e.action == "guest_wifi.auto_disabled" and e.actor == "system" for e in entries)
    finally:
        await m2.stop()


async def test_smart_idle_reboot_waits_and_triggers_when_idle(mock_env: Path) -> None:
    """Verify Smart Idle Reboot waits for sustained low traffic and reboots when idle."""
    cfg = load_config(mock_env)
    manager = RouterManager(cfg)
    try:
        await manager.poller.poll_all(force=True)

        # Dry-run preview
        dry = await manager.schedule_idle_reboot(
            "router-1",
            IdleRebootRequest(threshold_kbps=100000.0, sustain_seconds=10, max_wait_minutes=15, dry_run=True),
            actor="ui",
        )
        assert dry.dry_run is True
        assert dry.applied is False

        # Schedule with high threshold so mock traffic qualifies as idle
        sched = await manager.schedule_idle_reboot(
            "router-1",
            IdleRebootRequest(threshold_kbps=100000.0, sustain_seconds=10, max_wait_minutes=15, confirm=True),
            actor="ui",
        )
        assert sched.applied is True

        t0 = datetime.now(timezone.utc)
        await manager.scheduler.run_once(now=t0)
        jobs = manager.list_idle_reboots()
        assert jobs[0].status == "waiting"

        # Advance 15 seconds (>= sustain_seconds=10): should trigger reboot
        await manager.scheduler.run_once(now=t0 + timedelta(seconds=15))
        jobs_after = manager.list_idle_reboots()
        assert jobs_after[0].status == "completed"
        assert manager.get_client("router-1").reboot_count == 1  # type: ignore[attr-defined]
    finally:
        await manager.stop()


async def test_weekly_backup_scheduler_and_retention_pruning(mock_env: Path) -> None:
    """Verify automatic weekly backup download and per-router retention pruning."""
    manager = RouterManager(load_config(mock_env))
    try:
        # Pre-seed 6 older backups for router-1
        for i in range(6):
            save_backup_file("router-1", f"seed_{i}.bin", b"seed-data", data_dir=mock_env)
        pruned = prune_router_backups("router-1", keep=5, data_dir=mock_env)
        assert len(pruned) == 1
        assert len(manager.list_backups("router-1")) == 5

        manager.update_automation_config(
            AutomationConfigUpdate(auto_weekly_backup_enabled=True, backup_retention_per_router=5),
            actor="ui",
        )
        await manager.scheduler.run_once()
        # Should still have at most 5 backups for router-1 after scheduled run + pruning
        assert len(manager.list_backups("router-1")) == 5
        assert len(manager.list_backups("router-2")) == 1
        auto_cfg = manager.get_automation_config()
        assert auto_cfg.last_backup_by_router["router-1"] is not None
    finally:
        await manager.stop()


def test_topology_and_automation_rest_endpoints(mock_env: Path) -> None:
    app = create_app()
    with TestClient(app) as client:
        topo = client.get("/api/v1/topology")
        assert topo.status_code == 200
        body = topo.json()
        kinds = {n["kind"] for n in body["nodes"]}
        assert {"fiber_wan", "primary_ont", "secondary_ap", "client"} <= kinds
        assert len(body["edges"]) >= 3

        auto_get = client.get("/api/v1/config/automation")
        assert auto_get.status_code == 200
        assert auto_get.json()["backup_retention_per_router"] == 5

        auto_put = client.put(
            "/api/v1/config/automation",
            json={"auto_weekly_backup_enabled": True, "backup_retention_per_router": 3},
        )
        assert auto_put.status_code == 200
        assert auto_put.json()["auto_weekly_backup_enabled"] is True
        assert auto_put.json()["backup_retention_per_router"] == 3
