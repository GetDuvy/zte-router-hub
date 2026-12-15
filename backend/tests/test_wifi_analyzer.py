"""Unit and integration tests for Wi-Fi Analyzer (IE parser, wlanapi/netsh, scoring, auditor, REST)."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
import sys
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from app.core.audit import read_audit_entries
from app.errors import ErrorCode, ZteHubError
from app.main import create_app
from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
    DnsConfig,
    PonMetrics,
    RouterConfigItem,
    RouterStatus,
    SessionState,
    WifiAccessPoint,
    WifiConfig,
    WifiRadio,
    WifiScanResponse,
    WifiSsid,
    WifiUpdateRequest,
)
from app.services.health_auditor import audit_network_health
from app.services.router_manager import RouterManager
from app.services.wifi_scanner import (
    WifiScannerService,
    parse_80211_ies,
    parse_netsh_bssid_output,
    scan_windows_wlanapi,
    score_and_recommend_channels,
)


def _ie(eid: int, payload: bytes) -> bytes:
    return bytes([eid, len(payload)]) + payload


def _rsn_ie(akms: list[int]) -> bytes:
    # Version=1, Group Cipher=00-0F-AC-04, Pairwise Count=1 (00-0F-AC-04)
    body = bytearray(b"\x01\x00\x00\x0f\xac\x04\x01\x00\x00\x0f\xac\x04")
    body.extend(len(akms).to_bytes(2, "little"))
    for akm in akms:
        body.extend(b"\x00\x0f\xac" + bytes([akm]))
    return _ie(48, bytes(body))


def test_wlan_bss_entry_ctypes_layout_on_windows() -> None:
    if sys.platform != "win32":
        pytest.skip("Windows-only ctypes struct verification")
    from app.services.wifi_scanner import WLAN_BSS_ENTRY

    assert ctypes.sizeof(WLAN_BSS_ENTRY) == 360
    assert WLAN_BSS_ENTRY.ulChCenterFrequency.offset == 92
    assert WLAN_BSS_ENTRY.ulIeOffset.offset == 352
    assert WLAN_BSS_ENTRY.ulIeSize.offset == 356


def test_ie_decoding_20_40_80_160_bss_load_and_security() -> None:
    # Empty / truncated IE bytes safely default to 20 MHz
    empty = parse_80211_ies(b"", band="2.4GHz", primary_channel=6)
    assert empty.channel_width_mhz == 20
    assert empty.center_channel == 6
    assert empty.security == "Open"

    truncated = parse_80211_ies(b"\x3d\x10\x06", band="2.4GHz", primary_channel=6)
    assert truncated.channel_width_mhz == 20

    # 40 MHz HT Operation (secondary channel above -> center = primary + 2)
    ht40_ies = _ie(45, b"\x00" * 26) + _ie(61, bytes([6, 0x05, 0, 0])) + _rsn_ie([2])
    ht40 = parse_80211_ies(ht40_ies, band="2.4GHz", primary_channel=6)
    assert ht40.channel_width_mhz == 40
    assert ht40.center_channel == 8
    assert ht40.standard == "Wi-Fi 4"
    assert ht40.security == "WPA2-PSK"

    # 80 MHz VHT Operation (width=1, ccfs0=42, ccfs1=0) + BSS Load (128/255 ~= 50.2%)
    vht80_ies = (
        _ie(11, bytes([5, 0, 128, 0, 0]))
        + _ie(191, b"\x00" * 12)
        + _ie(192, bytes([1, 42, 0, 0, 0]))
        + _rsn_ie([2, 8])
    )
    vht80 = parse_80211_ies(vht80_ies, band="5GHz", primary_channel=36)
    assert vht80.channel_width_mhz == 80
    assert vht80.center_channel == 42
    assert vht80.standard == "Wi-Fi 5"
    assert vht80.security == "WPA2/WPA3-PSK"
    assert vht80.channel_utilization_pct == 50.2

    # 160 MHz VHT Operation (width=2)
    vht160_ies = _ie(192, bytes([2, 50, 0, 0, 0]))
    vht160 = parse_80211_ies(vht160_ies, band="5GHz", primary_channel=36)
    assert vht160.channel_width_mhz == 160
    assert vht160.center_channel == 50

    # 160 MHz IEEE 802.11-2016 encoding via HE Op (255/36) VHT Info Present (bit 14)
    he_params = (1 << 14).to_bytes(3, "little")
    he_op_payload = bytes([36]) + he_params + b"\x01\x00\x00" + bytes([1, 42, 50])
    he160_ies = _ie(255, he_op_payload) + _rsn_ie([8])
    he160 = parse_80211_ies(he160_ies, band="5GHz", primary_channel=36)
    assert he160.channel_width_mhz == 160
    assert he160.center_channel == 50
    assert he160.standard == "Wi-Fi 6"
    assert he160.security == "WPA3-SAE"

    # WEP privacy capability fallback
    wep = parse_80211_ies(b"", band="2.4GHz", primary_channel=1, capability_info=0x0010)
    assert wep.security == "WEP"


def test_netsh_fallback_parsing_and_location_permission_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    sample_output = """
Interface name : Wi-Fi
There are 3 networks currently visible.

SSID 1 : ExampleNet_2G
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 00:19:c6:a1:01:01
         Signal             : 92%
         Radio type         : 802.11ax
         Band               : 2.4 GHz
         Channel            : 6

SSID 2 :
    Network type            : Infrastructure
    Authentication          : WPA3-Personal
    Encryption              : GCMP
    BSSID 1                 : 00:1d:0f:88:10:01
         Signal             : 64%
         Radio type         : 802.11ac
         Band               : 5 GHz
         Channel            : 149
"""
    aps, iface = parse_netsh_bssid_output(sample_output)
    assert iface == "Wi-Fi"
    assert len(aps) == 2

    ap0, ap1 = aps
    assert ap0.ssid == "ExampleNet_2G"
    assert ap0.bssid == "00:19:C6:A1:01:01"
    assert ap0.vendor == "ZTE"
    assert ap0.band == "2.4GHz"
    assert ap0.channel == 6
    assert ap0.channel_width_mhz == 20
    assert ap0.standard == "Wi-Fi 6"
    assert ap0.rssi_dbm == -54

    assert ap1.ssid == "(Hidden)"
    assert ap1.hidden is True
    assert ap1.vendor == "TP-Link"
    assert ap1.band == "5GHz"
    assert ap1.channel == 149
    assert ap1.standard == "Wi-Fi 5"

    # Location permission message in netsh -> LOCATION_PERMISSION_REQUIRED
    with pytest.raises(ZteHubError) as exc_info:
        parse_netsh_bssid_output(
            "This command requires location permission. Enable Location Services in Settings."
        )
    assert exc_info.value.code == ErrorCode.LOCATION_PERMISSION_REQUIRED
    assert exc_info.value.status_code == 403

    # wlanapi ERROR_ACCESS_DENIED (5) -> LOCATION_PERMISSION_REQUIRED
    if sys.platform == "win32":
        fake_dll = MagicMock()
        fake_dll.WlanOpenHandle.return_value = 0
        fake_dll.WlanEnumInterfaces.return_value = 5
        monkeypatch.setattr("app.services.wifi_scanner._load_wlanapi", lambda: fake_dll)
        with pytest.raises(ZteHubError) as wlan_exc:
            scan_windows_wlanapi(trigger_scan=False)
        assert wlan_exc.value.code == ErrorCode.LOCATION_PERMISSION_REQUIRED


def test_channel_scoring_and_pair_recommendation_respects_dfs_and_excludes_owned() -> None:
    router_configs = [
        RouterConfigItem(
            id="router-1",
            name="Primary ONT",
            model="F6600P",
            role="primary_ont",
            base_url="http://192.168.1.1",
            enabled=True,
        ),
        RouterConfigItem(
            id="router-2",
            name="Secondary AP",
            model="F670L",
            role="secondary_ap",
            base_url="http://192.168.1.2",
            enabled=True,
        ),
    ]
    wifi_by_router = {
        "router-1": WifiConfig(
            router_id="router-1",
            router_name="Primary ONT",
            model="F6600P",
            radios=[
                WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="6", channel_width_mhz=40, supported_widths_mhz=[20, 40], tx_power_percent=100),
                WifiRadio(band="5GHz", enabled=True, standard="802.11ax", channel="36", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80, 160], tx_power_percent=100),
            ],
        ),
        "router-2": WifiConfig(
            router_id="router-2",
            router_name="Secondary AP",
            model="F670L",
            radios=[
                WifiRadio(band="2.4GHz", enabled=True, standard="802.11n", channel="11", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100),
                WifiRadio(band="5GHz", enabled=True, standard="802.11ac", channel="36", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80], tx_power_percent=100),
            ],
        ),
    }

    # Heavy neighbor on 2.4 GHz Ch 6 and 5 GHz UNII-1 (Ch 36 @ 80 MHz) & UNII-3 (Ch 149 @ 80 MHz)
    # while DFS Ch 100 is completely clean
    aps = [
        # Owned AP on Ch 1 @ -42 dBm must NOT penalize Ch 1!
        WifiAccessPoint(
            ssid="ExampleNet_Owned",
            bssid="00:19:C6:A1:01:01",
            vendor="ZTE",
            band="2.4GHz",
            frequency_mhz=2412,
            channel=1,
            center_channel=1,
            channel_width_mhz=20,
            rssi_dbm=-42,
            signal_percent=100,
            standard="Wi-Fi 6",
            security="WPA2/WPA3-PSK",
            ownership="router-1",
        ),
        WifiAccessPoint(
            ssid="NeighborHeavy_6",
            bssid="00:1D:0F:10:00:01",
            vendor="TP-Link",
            band="2.4GHz",
            frequency_mhz=2437,
            channel=6,
            center_channel=6,
            channel_width_mhz=20,
            rssi_dbm=-50,
            signal_percent=95,
            standard="Wi-Fi 4",
            security="WPA2-PSK",
            ownership="neighbor",
        ),
        WifiAccessPoint(
            ssid="NeighborHeavy_36",
            bssid="00:1D:0F:10:00:02",
            vendor="TP-Link",
            band="5GHz",
            frequency_mhz=5180,
            channel=36,
            center_channel=42,
            channel_width_mhz=80,
            rssi_dbm=-54,
            signal_percent=90,
            standard="Wi-Fi 6",
            security="WPA2-PSK",
            ownership="neighbor",
        ),
    ]

    rec_no_dfs = score_and_recommend_channels(
        access_points=aps,
        router_configs=router_configs,
        wifi_by_router=wifi_by_router,
        allow_dfs=False,
    )
    scores_24 = {c.channel: c for c in rec_no_dfs.band_24ghz.channels}
    assert scores_24[1].score > scores_24[6].score
    assert scores_24[11].score > scores_24[6].score
    pair_24_chs = {a.recommended_channel for a in rec_no_dfs.band_24ghz.best_pair}
    assert pair_24_chs == {1, 11}

    # With allow_dfs=False, no DFS channels are assigned on 5 GHz
    assert all(not a.is_dfs for a in rec_no_dfs.band_5ghz.best_pair)
    pair_5_chs = {a.recommended_channel for a in rec_no_dfs.band_5ghz.best_pair}
    assert len(pair_5_chs) == 2

    # Dry-run safety defaults on suggested_fix and mcp_payload
    for assignment in rec_no_dfs.band_24ghz.best_pair + rec_no_dfs.band_5ghz.best_pair:
        assert assignment.suggested_fix.payload["dry_run"] is True
        assert assignment.suggested_fix.payload["confirm"] is False
        assert assignment.mcp_payload["dry_run"] is True
        assert assignment.mcp_payload["confirm"] is False

    # With allow_dfs=True, clean DFS channels are eligible and chosen over congested UNII-1
    rec_dfs = score_and_recommend_channels(
        access_points=aps,
        router_configs=router_configs,
        wifi_by_router=wifi_by_router,
        allow_dfs=True,
    )
    assert any(a.is_dfs for a in rec_dfs.band_5ghz.best_pair)


def test_health_auditor_flags_strong_neighbor_overlap_only() -> None:
    r1 = RouterStatus(
        router_id="router-1",
        name="Primary ONT",
        model="F6600P",
        role="primary_ont",
        base_url="http://192.168.1.1",
        online=True,
        dhcp_server_enabled=True,
        pon=PonMetrics(supported=True, rx_power_dbm=-18.5, temperature_c=40.0, signal_health="optimal"),
        session=SessionState(state="active", paused=False),
    )
    wifi_1 = WifiConfig(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        radios=[
            WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="6", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100),
            WifiRadio(band="5GHz", enabled=True, standard="802.11ax", channel="149", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80], tx_power_percent=100),
        ],
    )

    scan = WifiScanResponse(
        scanned_at="2026-12-14T12:00:00Z",  # type: ignore[arg-type]
        scanner_backend="mock",
        total_aps=3,
        owned_aps=1,
        neighbor_aps=2,
        access_points=[
            # Strong neighbor on 2.4 GHz Ch 6 -> SHOULD flag
            WifiAccessPoint(
                ssid="NeighborStrong",
                bssid="00:1D:0F:88:10:01",
                vendor="TP-Link",
                band="2.4GHz",
                frequency_mhz=2437,
                channel=6,
                center_channel=6,
                channel_width_mhz=20,
                rssi_dbm=-58,
                signal_percent=84,
                standard="Wi-Fi 4",
                security="WPA2-PSK",
                ownership="neighbor",
            ),
            # Weak neighbor on 5 GHz Ch 149 (-78 dBm < -70) -> should NOT flag
            WifiAccessPoint(
                ssid="NeighborWeak",
                bssid="00:1D:0F:88:70:07",
                vendor="TP-Link",
                band="5GHz",
                frequency_mhz=5745,
                channel=149,
                center_channel=155,
                channel_width_mhz=80,
                rssi_dbm=-78,
                signal_percent=44,
                standard="Wi-Fi 5",
                security="WPA2-PSK",
                ownership="neighbor",
            ),
            # Owned AP on Ch 6 -> should NOT flag as neighbor overlap
            WifiAccessPoint(
                ssid="ExampleNet_2G",
                bssid="00:19:C6:A1:01:01",
                vendor="ZTE",
                band="2.4GHz",
                frequency_mhz=2437,
                channel=6,
                center_channel=6,
                channel_width_mhz=20,
                rssi_dbm=-44,
                signal_percent=100,
                standard="Wi-Fi 6",
                security="WPA2/WPA3-PSK",
                ownership="router-1",
            ),
        ],
    )

    report = audit_network_health(
        routers=[r1],
        wifi_by_router={"router-1": wifi_1},
        dhcp_by_router={"router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"])},
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=[
            ConnectedDevice(
                mac="AA:BB:CC:DD:EE:01",
                hostname="demo-client",
                router_id="router-1",
                router_name="Primary ONT",
                connection_type="wifi_5",
                rssi_dbm=-52,
                active=True,
            )
        ],
        wifi_scan=scan,
    )
    neighbor_findings = [f for f in report.findings if f.category == "neighbor_overlap"]
    assert len(neighbor_findings) == 1
    assert neighbor_findings[0].details["band"] == "2.4GHz"
    assert neighbor_findings[0].suggested_fix is not None
    assert neighbor_findings[0].suggested_fix.payload["dry_run"] is True


def test_wifi_analyzer_rest_mock_cache_and_guarded_apply(mock_env: Path) -> None:
    app = create_app()
    with TestClient(app) as client:
        # 1. Initial scan (fresh)
        r1 = client.get("/api/v1/wifi/scan?band=all&refresh=false")
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["scanner_backend"] == "mock"
        assert body1["cached"] is False
        assert body1["owned_aps"] >= 2
        assert body1["neighbor_aps"] >= 5

        # 2. Second scan within 5s with refresh=false -> cached=True
        r2 = client.get("/api/v1/wifi/scan?band=2.4GHz&refresh=false")
        assert r2.status_code == 200
        body2 = r2.json()
        assert body2["cached"] is True
        assert body2["band_filter"] == "2.4GHz"
        assert all(ap["band"] == "2.4GHz" for ap in body2["access_points"])

        # 3. Recommendations endpoint
        rec_res = client.get("/api/v1/wifi/channel-recommendations?allow_dfs=false")
        assert rec_res.status_code == 200
        rec = rec_res.json()
        assert len(rec["band_24ghz"]["channels"]) == 13
        assert len(rec["band_24ghz"]["best_pair"]) == 2
        assert len(rec["band_5ghz"]["best_pair"]) == 2
        assert all(not a["is_dfs"] for a in rec["band_5ghz"]["best_pair"])

        # 4. Guarded write flow for a recommended channel change
        target_fix = rec["band_24ghz"]["best_pair"][0]["suggested_fix"]
        endpoint = target_fix["endpoint"]
        dry_payload = dict(target_fix["payload"])

        # Dry-run preview works
        preview = client.patch(endpoint, json=dry_payload)
        assert preview.status_code == 200
        assert preview.json()["dry_run"] is True
        assert preview.json()["applied"] is False

        # Non-dry-run without confirm=true is rejected (400 CONFIRMATION_REQUIRED)
        unconfirmed = client.patch(endpoint, json={**dry_payload, "dry_run": False, "confirm": False})
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

        # Confirmed write applies, creates snapshot + audit entry, and invalidates scan cache
        applied = client.patch(endpoint, json={**dry_payload, "dry_run": False, "confirm": True})
        assert applied.status_code == 200
        applied_body = applied.json()
        assert applied_body["applied"] is True
        assert applied_body["snapshot_id"] is not None

        audit_entries = read_audit_entries(limit=10, data_dir=mock_env)
        assert any(e.action == "wifi.update" and e.status == "ok" for e in audit_entries)

        # Next scan reflects cache invalidation (cached=False)
        r3 = client.get("/api/v1/wifi/scan?band=2.4GHz&refresh=false")
        assert r3.status_code == 200
        assert r3.json()["cached"] is False


async def test_write_not_persisted_readback_mismatch(mock_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Post-write fresh read-back mismatch must return applied=False + WRITE_NOT_PERSISTED + audit status=error."""
    manager = RouterManager()
    await manager.start()
    try:
        client1 = manager.get_client("router-1")

        async def _noop_wifi_write(req: WifiUpdateRequest) -> WifiConfig:
            return await client1.get_wifi_config()

        monkeypatch.setattr(client1, "update_wifi_config", _noop_wifi_write)

        res = await manager.update_wifi_config(
            "router-1",
            WifiUpdateRequest(band_steering_enabled=False, dry_run=False, confirm=True),
            actor="ui",
        )
        assert res.applied is False
        assert res.error_code == "WRITE_NOT_PERSISTED"
        assert any("band_steering_enabled" in w for w in res.warnings)
        entries = read_audit_entries(limit=5, data_dir=mock_env)
        assert any(e.action == "wifi.update" and e.status == "error" and e.error_code == "WRITE_NOT_PERSISTED" for e in entries)
    finally:
        await manager.stop()


def test_unii3_only_two_routers_40mhz_split_recommendation_and_audit() -> None:
    """UNII-3-only 2-router setup must recommend 149 + 161 @ 40 MHz and audit zero overlap once split."""
    cfgs = [
        RouterConfigItem(id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1"),
        RouterConfigItem(id="router-2", name="Secondary AP", model="F670L", role="secondary_ap", base_url="http://192.168.1.2"),
    ]
    wifi_both_161 = {
        "router-1": WifiConfig(
            router_id="router-1",
            router_name="Primary ONT",
            model="F6600P",
            band_steering_enabled=False,
            radios=[
                WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="1", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100, country_code="IDI", allowed_channels=list(range(1, 14))),
                WifiRadio(band="5GHz", enabled=True, standard="802.11ax", channel="161", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80], tx_power_percent=100, country_code="IDI", allowed_channels=[149, 153, 157, 161]),
            ],
            ssids=[WifiSsid(index=1, band="5GHz", ssid="ExampleNet_5G", enabled=True)],
        ),
        "router-2": WifiConfig(
            router_id="router-2",
            router_name="Secondary AP",
            model="F670L",
            band_steering_enabled=False,
            radios=[
                WifiRadio(band="2.4GHz", enabled=True, standard="802.11n", channel="6", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100, country_code="IDI", allowed_channels=list(range(1, 14))),
                WifiRadio(band="5GHz", enabled=True, standard="802.11ac", channel="161", channel_width_mhz=80, supported_widths_mhz=[20, 40, 80], tx_power_percent=100, country_code="IDI", allowed_channels=[149, 153, 157, 161]),
            ],
            ssids=[WifiSsid(index=5, band="5GHz", ssid="ExampleNet_AP2_5G", enabled=True)],
        ),
    }

    recs = score_and_recommend_channels(access_points=[], router_configs=cfgs, wifi_by_router=wifi_both_161, allow_dfs=False)
    pair5 = recs.band_5ghz.best_pair
    assert len(pair5) == 2
    assert {p.recommended_channel for p in pair5} == {149, 161}
    assert all(p.recommended_width_mhz == 40 for p in pair5)
    assert all(p.suggested_fix.payload.get("channel_width_mhz") == 40 for p in pair5)
    assert all(p.mcp_payload.get("channel_width_mhz") == 40 for p in pair5)

    r1 = RouterStatus(router_id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1", online=True, pon=PonMetrics(supported=True), session=SessionState(state="active", paused=False))
    r2 = RouterStatus(router_id="router-2", name="Secondary AP", model="F670L", role="secondary_ap", base_url="http://192.168.1.2", online=True, pon=PonMetrics(supported=False), session=SessionState(state="active", paused=False))
    audit_overlap = audit_network_health(
        routers=[r1, r2],
        wifi_by_router=wifi_both_161,
        dhcp_by_router={"router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"]), "router-2": DhcpConfig(router_id="router-2", enabled=False)},
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=[],
    )
    co5 = [f for f in audit_overlap.findings if f.id == "co-channel-5g-router-1-router-2"]
    assert len(co5) == 1
    assert co5[0].suggested_fix is not None
    assert co5[0].suggested_fix.payload["channel"] == "149"
    assert co5[0].suggested_fix.payload["channel_width_mhz"] == 40

    # Once configured to 149 @ 40 MHz + 161 @ 40 MHz, zero 5 GHz co-channel overlap remains
    wifi_both_161["router-1"].radios[1].channel = "149"
    wifi_both_161["router-1"].radios[1].channel_width_mhz = 40
    wifi_both_161["router-2"].radios[1].channel_width_mhz = 40
    audit_clean = audit_network_health(
        routers=[r1, r2],
        wifi_by_router=wifi_both_161,
        dhcp_by_router={"router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"]), "router-2": DhcpConfig(router_id="router-2", enabled=False)},
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=[],
    )
    assert not any(f.id == "co-channel-5g-router-1-router-2" for f in audit_clean.findings)


def test_auto_channel_owned_bssid_rf_attribution() -> None:
    """Router reporting Auto (Ch 1) must be attributed to its owned BSSID's observed RF channel (Ch 7)."""
    cfgs = [
        RouterConfigItem(id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1"),
        RouterConfigItem(id="router-2", name="Secondary AP", model="F670L", role="secondary_ap", base_url="http://192.168.1.2"),
    ]
    wifi_map = {
        "router-1": WifiConfig(
            router_id="router-1",
            router_name="Primary ONT",
            model="F6600P",
            radios=[WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="Auto (Ch 1)", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100)],
            ssids=[WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet_2G", enabled=True)],
        ),
        "router-2": WifiConfig(
            router_id="router-2",
            router_name="Secondary AP",
            model="F670L",
            radios=[WifiRadio(band="2.4GHz", enabled=True, standard="802.11n", channel="6", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100)],
            ssids=[WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet_AP2_2G", enabled=True)],
        ),
    }
    aps = [
        WifiAccessPoint(
            ssid="ExampleNet_2G", bssid="AA:BB:CC:00:00:01", band="2.4GHz", frequency_mhz=2442,
            channel=7, center_channel=7, channel_width_mhz=20, rssi_dbm=-44, signal_percent=95,
            standard="Wi-Fi 4", security="WPA2-PSK", ownership="router-1", owner_role="primary_ont",
        ),
        WifiAccessPoint(
            ssid="ExampleNet_AP2_2G", bssid="AA:BB:CC:00:00:02", band="2.4GHz", frequency_mhz=2437,
            channel=6, center_channel=6, channel_width_mhz=20, rssi_dbm=-55, signal_percent=82,
            standard="Wi-Fi 4", security="WPA2-PSK", ownership="router-2", owner_role="secondary_ap",
        ),
    ]
    recs = score_and_recommend_channels(access_points=aps, router_configs=cfgs, wifi_by_router=wifi_map)
    ch7 = next(c for c in recs.band_24ghz.channels if c.channel == 7)
    ch1 = next(c for c in recs.band_24ghz.channels if c.channel == 1)
    assert "router-1" in ch7.owned_router_ids
    assert "router-1" not in ch1.owned_router_ids

    r1 = RouterStatus(router_id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1", online=True, pon=PonMetrics(supported=True), session=SessionState(state="active", paused=False))
    r2 = RouterStatus(router_id="router-2", name="Secondary AP", model="F670L", role="secondary_ap", base_url="http://192.168.1.2", online=True, pon=PonMetrics(supported=False), session=SessionState(state="active", paused=False))
    audit = audit_network_health(
        routers=[r1, r2],
        wifi_by_router=wifi_map,
        dhcp_by_router={"router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"]), "router-2": DhcpConfig(router_id="router-2", enabled=False)},
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=[],
        wifi_scan=WifiScanResponse(scanned_at="2026-12-14T12:00:00Z", scanner_backend="mock", total_aps=2, owned_aps=2, neighbor_aps=0, access_points=aps),
    )
    co24 = [f for f in audit.findings if f.id == "co-channel-24g-router-1-router-2"]
    assert len(co24) == 1
    assert co24[0].details["channels"]["router-1"] == 7


def test_owned_repeater_autodetect_and_manual_classification(mock_env: Path) -> None:
    """Owned repeaters (auto-detected or manual PUT) are excluded from neighbor interference & audit alerts."""
    from app.services.wifi_scanner import tag_ap_ownership

    cfgs = [RouterConfigItem(id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1")]
    wifi_map = {
        "router-1": WifiConfig(
            router_id="router-1",
            router_name="Primary ONT",
            model="F6600P",
            radios=[WifiRadio(band="2.4GHz", enabled=True, standard="802.11ax", channel="1", channel_width_mhz=20, supported_widths_mhz=[20, 40], tx_power_percent=100)],
            ssids=[WifiSsid(index=1, band="2.4GHz", ssid="ExampleNet_Home", enabled=True)],
        ),
    }
    raw_aps = [
        WifiAccessPoint(
            ssid="ExampleNet_Home", bssid="AA:BB:CC:DD:EE:01", band="2.4GHz", frequency_mhz=2412,
            channel=1, center_channel=1, channel_width_mhz=20, rssi_dbm=-48, signal_percent=92,
            standard="Wi-Fi 4", security="WPA2-PSK", ownership="neighbor",
        ),
        WifiAccessPoint(
            ssid="ExampleNet_EXT", bssid="00:19:C6:01:02:04", band="2.4GHz", frequency_mhz=2412,
            channel=1, center_channel=1, channel_width_mhz=20, rssi_dbm=-40, signal_percent=99,
            standard="Wi-Fi 4", security="WPA2-PSK", ownership="neighbor",
        ),
    ]
    devices = [
        ConnectedDevice(
            mac="00:19:C6:01:02:03",
            hostname="DemoRepeater-Hall",
            router_id="router-1",
            router_name="Primary ONT",
            connection_type="wifi_24",
            active=True,
        )
    ]
    tagged = tag_ap_ownership(
        raw_aps,
        router_configs=cfgs,
        wifi_by_router=wifi_map,
        router_macs_by_id={"router-1": ["AA:BB:CC:DD:EE:01"]},
        connected_devices=devices,
    )
    rep_ap = next(ap for ap in tagged if ap.bssid == "00:19:C6:01:02:04")
    assert rep_ap.ownership == "owned_repeater"

    # Neighbor overlap audit ignores owned_repeater
    r1 = RouterStatus(router_id="router-1", name="Primary ONT", model="F6600P", role="primary_ont", base_url="http://192.168.1.1", online=True, pon=PonMetrics(supported=True), session=SessionState(state="active", paused=False))
    audit = audit_network_health(
        routers=[r1],
        wifi_by_router=wifi_map,
        dhcp_by_router={"router-1": DhcpConfig(router_id="router-1", enabled=True, dns_servers=["1.1.1.1"])},
        dns_by_router={"router-1": DnsConfig(router_id="router-1", dns_servers=["1.1.1.1"])},
        devices=devices,
        wifi_scan=WifiScanResponse(scanned_at="2026-12-14T12:00:00Z", scanner_backend="mock", total_aps=2, owned_aps=1, repeater_aps=1, neighbor_aps=0, access_points=tagged),
    )
    assert not any(f.category == "neighbor_overlap" for f in audit.findings)

    # REST PUT /wifi/bssid/{bssid}/classification manually classifies a neighbor AP
    app = create_app()
    with TestClient(app) as client:
        scan1 = client.get("/api/v1/wifi/scan?band=all&refresh=false").json()
        neighbor_ap = next(ap for ap in scan1["access_points"] if ap["ownership"] == "neighbor")
        bssid = neighbor_ap["bssid"]

        put_res = client.put(
            f"/api/v1/wifi/bssid/{bssid}/classification",
            json={"classification": "owned_repeater", "label": "Demo Manual Repeater"},
        )
        assert put_res.status_code == 200
        assert put_res.json()["classification"] == "owned_repeater"

        scan2 = client.get("/api/v1/wifi/scan?band=all&refresh=false").json()
        retagged = next(ap for ap in scan2["access_points"] if ap["bssid"] == bssid)
        assert retagged["ownership"] == "owned_repeater"
        assert scan2["repeater_aps"] >= 1


async def test_auto_active_scan_when_passive_cache_returns_single_ap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Passive wlanapi scan returning <= 1 AP must automatically trigger active WlanScan."""
    from app.services import wifi_scanner as ws_mod

    monkeypatch.setenv("ZTE_MOCK", "0")
    scanner = WifiScannerService(mock_mode=False)
    calls: list[bool] = []

    def _fake_wlanapi(trigger_scan: bool = False):
        calls.append(trigger_scan)
        ap1 = WifiAccessPoint(
            ssid="ExampleNet_Home", bssid="AA:BB:CC:00:00:01", band="2.4GHz", frequency_mhz=2412,
            channel=1, center_channel=1, channel_width_mhz=20, rssi_dbm=-45, signal_percent=95,
            standard="Wi-Fi 4", security="WPA2-PSK", ownership="neighbor",
        )
        if not trigger_scan:
            return ([ap1], "Wi-Fi")
        ap2 = ap1.model_copy(update={"ssid": "NeighborNet_2", "bssid": "AA:BB:CC:00:00:02", "channel": 6, "frequency_mhz": 2437, "center_channel": 6, "rssi_dbm": -62})
        return ([ap1, ap2], "Wi-Fi")

    monkeypatch.setattr(ws_mod, "scan_windows_wlanapi", _fake_wlanapi)
    res = await scanner.scan(band="all", refresh=False, router_configs=[], wifi_by_router={}, router_macs_by_id={})
    assert calls == [False, True]
    assert res.total_aps == 2
