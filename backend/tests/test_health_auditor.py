"""Tests for Feature 1: Network Health & Conflict Auditor (`audit_network_health`)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
    DnsConfig,
    PonMetrics,
    RouterStatus,
    SessionState,
    WifiConfig,
    WifiRadio,
    WifiSsid,
)
from app.services.health_auditor import audit_network_health


def _make_router(
    router_id: str,
    role: str,
    *,
    dhcp_enabled: bool,
    pon: PonMetrics | None = None,
) -> RouterStatus:
    return RouterStatus(
        router_id=router_id,
        name="Primary ONT" if role == "primary_ont" else "Secondary AP",
        model="F6600P" if role == "primary_ont" else "F670L",
        role=role,  # type: ignore[arg-type]
        base_url="http://192.168.1.1" if role == "primary_ont" else "http://192.168.1.2",
        online=True,
        dhcp_server_enabled=dhcp_enabled,
        pon=pon or PonMetrics(supported=(role == "primary_ont"), rx_power_dbm=-18.5, temperature_c=42.0, signal_health="optimal"),
        session=SessionState(state="active", paused=False),
    )


def test_auditor_flags_all_six_conflict_categories() -> None:
    """Verify co-channel overlap, unused SSIDs, Band Steering mismatch, DHCP/DNS, weak RSSI, and PON checks."""
    r1 = _make_router(
        "router-1",
        "primary_ont",
        dhcp_enabled=True,
        pon=PonMetrics(supported=True, rx_power_dbm=-27.2, temperature_c=68.5, signal_health="warning"),
    )
    r2 = _make_router("router-2", "secondary_ap", dhcp_enabled=False)

    wifi_1 = WifiConfig(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        band_steering_enabled=True,
        radios=[
            WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="Auto (Ch 1)", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100),
            WifiRadio(band="5GHz", enabled=True, standard="802.11ax", channel="161", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80, 160], tx_power_percent=100),
        ],
        ssids=[
            WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet_2G", enabled=True, associated_clients=3),
            WifiSsid(index=5, band="5GHz", ssid="ExampleNet_5G", enabled=True, associated_clients=2),
            WifiSsid(index=6, band="5GHz", ssid="SSID6", enabled=True, associated_clients=0),
        ],
    )
    wifi_2 = WifiConfig(
        router_id="router-2",
        router_name="Secondary AP",
        model="F670L",
        band_steering_enabled=False,
        radios=[
            WifiRadio(band="2.4GHz", enabled=True, standard="802.11n", channel="1", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100),
            WifiRadio(band="5GHz", enabled=True, standard="802.11ac", channel="157", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80], tx_power_percent=100),
        ],
        ssids=[
            WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet_AP2_2G", enabled=True, associated_clients=1),
            WifiSsid(index=5, band="5GHz", ssid="ExampleNet_AP2_5G", enabled=True, associated_clients=1),
        ],
    )

    dhcp_1 = DhcpConfig(router_id="router-1", enabled=True, start_ip="192.168.1.2", end_ip="192.168.1.250", dns_servers=[])
    dhcp_2 = DhcpConfig(router_id="router-2", enabled=False, start_ip="192.168.1.2", end_ip="192.168.1.250", dns_servers=["192.168.1.1"])
    dns_1 = DnsConfig(router_id="router-1", dns_servers=[])
    dns_2 = DnsConfig(router_id="router-2", dns_servers=["1.1.1.1", "1.0.0.1"])

    devices = [
        ConnectedDevice(
            mac="AA:BB:CC:DD:EE:44",
            ip="192.168.1.44",
            hostname="demo-sensor",
            router_id="router-1",
            router_name="Primary ONT",
            connection_type="wifi_24",
            ssid="ExampleNet_2G",
            rssi_dbm=-78,
            active=True,
        )
    ]

    report = audit_network_health(
        routers=[r1, r2],
        wifi_by_router={"router-1": wifi_1, "router-2": wifi_2},
        dhcp_by_router={"router-1": dhcp_1, "router-2": dhcp_2},
        dns_by_router={"router-1": dns_1, "router-2": dns_2},
        devices=devices,
    )
    categories = {f.category for f in report.findings}
    assert {"co_channel", "unused_ssid", "band_steering", "dhcp_dns", "weak_signal", "pon_optical"} <= categories
    assert report.overall_status == "medium"

    # Verify suggested_fix actions exist for safe remediations
    fixes = [f.suggested_fix for f in report.findings if f.suggested_fix is not None]
    assert len(fixes) >= 4
    assert any(fx.payload.get("channel") == "6" for fx in fixes)
    assert any(fx.payload.get("channel") == "36" for fx in fixes)
    assert any(fx.payload.get("ssid_enabled") is False for fx in fixes)
    assert any(fx.payload.get("band_steering_enabled") is False for fx in fixes)


def test_auditor_flags_double_dhcp_as_high_and_clean_network_as_ok() -> None:
    r1 = _make_router("router-1", "primary_ont", dhcp_enabled=True)
    r2 = _make_router("router-2", "secondary_ap", dhcp_enabled=True)
    report_double = audit_network_health(
        routers=[r1, r2],
        wifi_by_router={},
        dhcp_by_router={
            "router-1": DhcpConfig(router_id="router-1", enabled=True),
            "router-2": DhcpConfig(router_id="router-2", enabled=True),
        },
        dns_by_router={},
        devices=[],
    )
    assert report_double.overall_status == "high"
    assert any(f.id == "double-dhcp-conflict" and f.severity == "high" for f in report_double.findings)

    # Healthy network returns single ok finding
    r2_ok = _make_router("router-2", "secondary_ap", dhcp_enabled=False)
    report_ok = audit_network_health(
        routers=[r1, r2_ok],
        wifi_by_router={
            "router-1": WifiConfig(
                router_id="router-1",
                router_name="Primary ONT",
                model="F6600P",
                band_steering_enabled=True,
                radios=[
                    WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="1", channel_width_mhz=20, supported_widths_mhz=[20], tx_power_percent=100),
                    WifiRadio(band="5GHz", enabled=True, standard="802.11ax", channel="36", channel_width_mhz=80, supported_widths_mhz=[80], tx_power_percent=100),
                ],
                ssids=[
                    WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet", enabled=True, associated_clients=1),
                    WifiSsid(index=5, band="5GHz", ssid="ExampleNet", enabled=True, associated_clients=1),
                ],
            ),
            "router-2": WifiConfig(
                router_id="router-2",
                router_name="Secondary AP",
                model="F670L",
                band_steering_enabled=False,
                radios=[
                    WifiRadio(band="2.4GHz", enabled=True, standard="802.11n", channel="11", channel_width_mhz=20, supported_widths_mhz=[20], tx_power_percent=100),
                    WifiRadio(band="5GHz", enabled=True, standard="802.11ac", channel="161", channel_width_mhz=80, supported_widths_mhz=[80], tx_power_percent=100),
                ],
                ssids=[],
            ),
        },
        dhcp_by_router={
            "router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"]),
            "router-2": DhcpConfig(router_id="router-2", enabled=False),
        },
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=[],
    )
    assert report_ok.overall_status == "ok"
    assert len(report_ok.findings) == 1
    assert report_ok.findings[0].severity == "ok"


def test_health_audit_rest_endpoint(mock_env: Path) -> None:
    app = create_app()
    with TestClient(app) as client:
        res = client.get("/api/v1/health/audit")
        assert res.status_code == 200
        body = res.json()
        assert body["overall_status"] in {"high", "medium", "low", "ok"}
        assert isinstance(body["findings"], list) and len(body["findings"]) >= 1
