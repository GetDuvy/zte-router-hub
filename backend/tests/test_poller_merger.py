"""Tests for background poller, 60-sample ring buffer, cross-router MAC deduplication, and topology warnings."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import load_config
from app.schemas import DhcpConfig, DhcpLease
from app.services.router_manager import RouterManager


async def test_cross_router_mac_deduplication_prefers_wifi_with_primary_dhcp_ip(
    mock_env: Path,
) -> None:
    manager = RouterManager(load_config(mock_env))
    try:
        await manager.poller.poll_all()
        merged = await manager.get_merged_devices()

        assert merged.total > 0
        macs = [d.mac for d in merged.devices]
        assert len(macs) == len(set(macs)), "Duplicate MACs must be merged"

        # Router 2 (F670L) has 4 active Wi-Fi clients whose MACs also appear in Router 1's LAN/DHCP table.
        router2_devices = [d for d in merged.devices if d.router_id == "router-2" and d.active]
        assert len(router2_devices) == 4
        for dev in router2_devices:
            assert dev.connection_type in {"wifi_5", "wifi_24"}
            assert dev.ssid is not None
            assert dev.ip is not None and dev.ip.startswith("192.168.1.")
            assert set(dev.seen_on_routers) == {"router-1", "router-2"}
            assert dev.lease_expires_seconds is not None

        # Blocked MAC AA:BB:CC:DD:EE:99 from Router 2 MAC filter should be reflected.
        blocked = [d for d in merged.devices if d.blocked_on_routers]
        assert any(d.mac == "AA:BB:CC:DD:EE:99" and "router-2" in d.blocked_on_routers for d in blocked)
    finally:
        await manager.stop()


async def test_double_dhcp_on_secondary_ap_sets_topology_warning(
    mock_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = RouterManager(load_config(mock_env))
    try:
        client2 = manager.get_client("router-2")

        async def _double_dhcp() -> DhcpConfig:
            return DhcpConfig(
                router_id="router-2",
                enabled=True,
                start_ip="192.168.1.50",
                end_ip="192.168.1.100",
                lease_time_seconds=3600,
                dns_servers=["192.168.1.1"],
                leases=[DhcpLease(mac="AA:BB:CC:DD:EE:02", ip="192.168.1.55", hostname="demo-phone-02")],
            )

        monkeypatch.setattr(client2, "get_dhcp_config", _double_dhcp)
        status2 = await manager.get_router_status("router-2", fresh=True)
        assert status2.dhcp_server_enabled is True
        assert status2.topology_warning is not None
        assert "DHCP" in status2.topology_warning
    finally:
        await manager.stop()


async def test_rolling_60_sample_throughput_ring_buffer(mock_env: Path) -> None:
    manager = RouterManager(load_config(mock_env))
    try:
        cfg = manager.get_router_config("router-1")
        for _ in range(65):
            status = await manager.poller.poll_router(cfg, force=True)

        assert len(status.history) == 60
        # After >=2 polls in mock mode, counter deltas produce positive throughput rates.
        assert status.rx_bps > 0
        assert status.tx_bps > 0
        assert all(sample.rx_bps >= 0 and sample.tx_bps >= 0 for sample in status.history)
    finally:
        await manager.stop()
