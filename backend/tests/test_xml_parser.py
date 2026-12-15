"""Tests for defusedxml parsing, F6600P/F670L fixtures, and model-aware tag registry."""

from __future__ import annotations

from pathlib import Path
import base64
import hashlib

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import pytest

from app.errors import ErrorCode, ZteHubError
from app.zte.mock_client import MockZteClient
from app.zte.tags import get_tag, is_tag_supported, list_supported_modules
from app.zte.xml_parser import (
    ZteXmlParseError,
    build_wifi_qr_payload,
    extract_zte_error,
    normalize_mac,
    parse_accessdev,
    parse_dhcp,
    parse_login_token,
    parse_mac_filter,
    parse_pon,
    parse_status,
    parse_wan,
    parse_wifi,
    parse_wifi_qr,
    parse_xml_objects,
    parse_xml_root,
)

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "app" / "zte" / "fixtures"


def test_parse_all_f6600p_and_f670l_xml_fixtures() -> None:
    """Every shipped XML fixture must parse cleanly through defusedxml."""
    f6600p_files = sorted((FIXTURES_ROOT / "f6600p").glob("*.xml"))
    f670l_files = sorted((FIXTURES_ROOT / "f670l").glob("*.xml"))
    assert len(f6600p_files) >= 6
    assert len(f670l_files) >= 5

    for xml_file in [*f6600p_files, *f670l_files]:
        raw = xml_file.read_text(encoding="utf-8")
        root = parse_xml_root(raw)
        assert root.tag == "ajax_response_xml_root"
        assert extract_zte_error(raw) is None
        objects = parse_xml_objects(raw)
        assert isinstance(objects, dict)
        assert len(objects) >= 1


def test_f6600p_typed_mappers() -> None:
    f6600p = FIXTURES_ROOT / "f6600p"
    status = parse_status((f6600p / "status.xml").read_text(encoding="utf-8"))
    assert status["online"] is True
    assert status["wan_ip"] == "198.51.100.42"
    assert status["rx_bytes"] > 0
    assert status["tx_bytes"] > 0

    pon = parse_pon((f6600p / "pon.xml").read_text(encoding="utf-8"), supported=True)
    assert pon.supported is True
    assert pon.rx_power_dbm == pytest.approx(-18.42)
    assert pon.tx_power_dbm == pytest.approx(2.15)
    assert pon.temperature_c == pytest.approx(42.5)
    assert pon.voltage_v == pytest.approx(3.28)
    assert pon.bias_current_ma == pytest.approx(11.4)
    assert pon.signal_health == "optimal"

    wifi = parse_wifi((f6600p / "wifi.xml").read_text(encoding="utf-8"), "router-1", "Primary ONT", "F6600P")
    assert len(wifi.radios) == 2
    widths_5g = next(r for r in wifi.radios if r.band == "5GHz")
    assert 160 in widths_5g.supported_widths_mhz
    assert widths_5g.channel_width_mhz == 160
    assert {s.ssid for s in wifi.ssids} >= {"ExampleNet_5G", "ExampleNet_2G", "ExampleGuest"}
    assert all(s.password_masked == "••••••••" for s in wifi.ssids if s.password_available)

    qr = parse_wifi_qr((f6600p / "wifi.xml").read_text(encoding="utf-8"), "router-1", ssid_index=1)
    assert qr.wifi_qr_payload.startswith("WIFI:T:WPA;S:")

    devices = parse_accessdev((f6600p / "accessdev.xml").read_text(encoding="utf-8"), "router-1", "Primary ONT")
    assert len(devices) >= 6
    assert all(d.mac == normalize_mac(d.mac) for d in devices)

    dhcp = parse_dhcp((f6600p / "dhcp.xml").read_text(encoding="utf-8"), "router-1")
    assert dhcp.enabled is True
    assert len(dhcp.leases) >= 8

    wan = parse_wan((f6600p / "wan.xml").read_text(encoding="utf-8"), "router-1")
    assert wan.read_only_danger_zone is True
    assert wan.wan_ip == "198.51.100.42"


def test_f670l_typed_mappers() -> None:
    f670l = FIXTURES_ROOT / "f670l"
    pon = parse_pon("", supported=False)
    assert pon.supported is False
    assert pon.signal_health == "unavailable"

    wifi = parse_wifi((f670l / "wifi.xml").read_text(encoding="utf-8"), "router-2", "Secondary AP", "F670L")
    assert len(wifi.radios) == 2
    assert {s.ssid for s in wifi.ssids} >= {"ExampleNet_AP2_5G", "ExampleNet_AP2_2G"}

    dhcp = parse_dhcp((f670l / "dhcp.xml").read_text(encoding="utf-8"), "router-2")
    assert dhcp.enabled is False

    devices = parse_accessdev((f670l / "accessdev.xml").read_text(encoding="utf-8"), "router-2", "Secondary AP")
    assert len(devices) == 4
    assert all(d.connection_type in {"wifi_5", "wifi_24"} for d in devices)

    blocked = parse_mac_filter((f670l / "mac_filter.xml").read_text(encoding="utf-8"))
    assert "AA:BB:CC:DD:EE:99" in blocked


@pytest.mark.parametrize(
    "bad_xml",
    [
        "",
        "   ",
        "<ajax_response_xml_root><unclosed></ajax_response_xml_root>",
        '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><ajax_response_xml_root>&xxe;</ajax_response_xml_root>',
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><ajax_response_xml_root>&lol2;</ajax_response_xml_root>',
        '<?xml version="1.0"?><!DOCTYPE root SYSTEM "http://127.0.0.1:9999/evil.dtd"><ajax_response_xml_root/>',
    ],
)
def test_rejects_malformed_and_xxe_dtd_payloads(bad_xml: str) -> None:
    with pytest.raises(ZteXmlParseError):
        parse_xml_root(bad_xml)
    with pytest.raises(ZteXmlParseError):
        parse_xml_objects(bad_xml)


def test_parse_login_token_and_qr_escaping() -> None:
    assert parse_login_token("<ajax_response_xml_root>12345678</ajax_response_xml_root>") == "12345678"
    with pytest.raises(ZteXmlParseError):
        parse_login_token("<ajax_response_xml_root></ajax_response_xml_root>")

    escaped = build_wifi_qr_payload('Test;SSID:"A"', "pass;1\\2", "WPA2-PSK", False)
    assert escaped == r'WIFI:T:WPA;S:Test\;SSID\:\"A\";P:pass\;1\\2;H:false;;'


def test_model_tag_registry() -> None:
    assert is_tag_supported("F6600P", "pon") is True
    assert is_tag_supported("F670L", "pon") is False
    assert "pon" in list_supported_modules("F6600P")
    assert "pon" not in list_supported_modules("F670L")
    assert get_tag("F6600P", "pon") == "pon_optical_info_lua.lua"

    with pytest.raises(ZteHubError) as exc_info:
        get_tag("F670L", "pon", router_id="router-2")
    assert exc_info.value.code == ErrorCode.UNSUPPORTED_TAG


async def test_mock_clients_exercise_real_xml_parsing_and_counter_progression() -> None:
    c1 = MockZteClient(router_id="router-1", router_name="Primary ONT", model="F6600P")
    c2 = MockZteClient(router_id="router-2", router_name="Secondary AP", model="F670L")

    s1_first = await c1.get_status()
    s1_second = await c1.get_status()
    assert s1_second["rx_bytes"] > s1_first["rx_bytes"]
    assert s1_second["tx_bytes"] > s1_first["tx_bytes"]
    assert c1.login_count == 1

    pon1 = await c1.get_pon_metrics()
    pon2 = await c2.get_pon_metrics()
    assert pon1.supported is True
    assert pon2.supported is False

    await c1.close()
    await c2.close()


def _build_zte_xml(objects: dict[str, list[dict[str, str]]]) -> str:
    parts = ['<?xml version="1.0"?><ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>']
    for obj_name, instances in objects.items():
        parts.append(f"<{obj_name}>")
        for inst in instances:
            parts.append("<Instance>")
            for k, v in inst.items():
                parts.append(f"<ParaName>{k}</ParaName><ParaValue>{v}</ParaValue>")
            parts.append("</Instance>")
        parts.append(f"</{obj_name}>")
    parts.append("</ajax_response_xml_root>")
    return "".join(parts)


def test_live_firmware_xml_schemas_and_get_encode_decode() -> None:
    """Verify real F6600P/F670L XML schemas (multi-core CPU, ID_WAN_COMFIG, LOS, WLAN_AD, AES PSK)."""
    status_xml = _build_zte_xml(
        {
            "OBJ_DEVINFO_ID": [{"ModelName": "F6600P", "SoftwareVer": "V9.0.10-SYNTH"}],
            "OBJ_CPUMEMUSAGE_ID": [
                {"CpuUsage1": "2", "CpuUsage2": "6", "CpuUsage3": "0", "CpuUsage4": "4", "MemUsage": "47"}
            ],
            "OBJ_POWERONTIME_ID": [{"PowerOnTime": "54321"}],
        }
    )
    lan_xml = _build_zte_xml({"OBJ_PON_PORT_BASIC_STATUS_ID": [{"InBytes": "1000", "OutBytes": "500"}]})
    wan_xml = _build_zte_xml(
        {
            "ID_WAN_COMFIG": [
                {
                    "Enable": "1",
                    "ServList": "INTERNET",
                    "ConnStatus": "Connected",
                    "IPAddress": "198.51.100.88",
                    "GateWay": "198.51.100.1",
                    "VLANID": "100",
                    "DNS1": "1.1.1.1",
                    "Addressingtype": "PPPoE",
                }
            ]
        }
    )
    parsed_status = parse_status(status_xml, extra_xmls=[lan_xml, wan_xml])
    assert parsed_status["cpu_percent"] == 3.0
    assert parsed_status["ram_percent"] == 47.0
    assert parsed_status["uptime_seconds"] == 54321
    assert parsed_status["wan_ip"] == "198.51.100.88"
    assert parsed_status["rx_bytes"] == 1000
    assert parsed_status["tx_bytes"] == 500

    wan_summary = parse_wan(wan_xml, "router-1")
    assert wan_summary.wan_ip == "198.51.100.88"
    assert wan_summary.gateway == "198.51.100.1"
    assert wan_summary.vlan_id == 100
    assert wan_summary.dns_servers == ["1.1.1.1"]

    pon_ok_xml = _build_zte_xml(
        {
            "OBJ_LOS_INFO_ID": [{"LosInfo": "0"}],
            "OBJ_GPONREGSTATUS_ID": [{"RegStatus": "5"}],
            "OBJ_PON_OPTICALPARA_ID": [
                {"RxPower": "-19.8716", "TxPower": "2.4529", "Temp": "38.406", "Volt": "3229", "Current": "11.75"}
            ],
        }
    )
    pon_ok = parse_pon(pon_ok_xml, supported=True)
    assert pon_ok.supported is True
    assert pon_ok.rx_power_dbm == pytest.approx(-19.87)
    assert pon_ok.voltage_v == pytest.approx(3.229)
    assert pon_ok.onu_state == "O5 (Operation)"
    assert pon_ok.signal_health == "optimal"

    pon_los_xml = _build_zte_xml(
        {
            "OBJ_LOS_INFO_ID": [{"LosInfo": "1"}],
            "OBJ_PON_OPTICALPARA_ID": [{"RxPower": "-40"}],
        }
    )
    pon_los = parse_pon(pon_los_xml, supported=True)
    assert pon_los.supported is False
    assert pon_los.signal_health == "unavailable"

    # Encrypt synthetic Wi-Fi key using ZTE getEncode format
    sess_token = "SyntheticToken16"
    raw_psk = b"DemoWifiPass2026"
    key = hashlib.sha256(sess_token.encode("utf-8")).digest()
    iv = hashlib.sha256(sess_token[::-1].encode("utf-8")).digest()[:16]
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    enc_psk = base64.b64encode(enc.update(raw_psk) + enc.finalize()).decode("ascii")

    radio_xml = _build_zte_xml(
        {
            "OBJ_WLANSETTING_ID": [
                {
                    "_InstID": "DEV.WIFI.RD1",
                    "Band": "2.4GHz",
                    "Standard": "b,g,n,ax",
                    "Channel": "1",
                    "AutoChannelEnabled": "1",
                    "BandWidth": "20MHz",
                    "TxPower": "100%",
                    "RadioStatus": "1",
                },
                {
                    "_InstID": "DEV.WIFI.RD2",
                    "Band": "5GHz",
                    "Standard": "a,n,ac,ax",
                    "Channel": "161",
                    "AutoChannelEnabled": "0",
                    "BandWidth": "80MHz",
                    "TxPower": "100%",
                    "RadioStatus": "1",
                },
            ]
        }
    )
    ssid_xml = _build_zte_xml(
        {
            "OBJ_WLANAP_ID": [
                {
                    "_InstID": "DEV.WIFI.AP5",
                    "WLANViewName": "DEV.WIFI.RD2",
                    "ESSID": "ExampleNet_5G",
                    "Enable": "1",
                    "BeaconType": "WPAand11i",
                    "WPA3AuthMode": "SAE",
                    "ESSIDHideEnable": "0",
                }
            ],
            "OBJ_WLANPSK_ID": [{"_InstID": "DEV.WIFI.AP5.PSK1", "KeyPassphrase": enc_psk}],
        }
    )
    wifi_cfg = parse_wifi(radio_xml, "router-1", "Primary ONT", "F6600P", extra_xmls=[ssid_xml], sess_token=sess_token)
    assert len(wifi_cfg.radios) == 2
    assert wifi_cfg.radios[0].channel == "Auto (Ch 1)"
    assert wifi_cfg.radios[1].channel_width_mhz == 80
    assert wifi_cfg.ssids[0].band == "5GHz"
    assert wifi_cfg.ssids[0].index == 5
    assert wifi_cfg.ssids[0].security_mode == "WPA2/WPA3-PSK"
    assert wifi_cfg.ssids[0].password_masked == "••••••••"

    qr = parse_wifi_qr(ssid_xml, "router-1", ssid_index=5, sess_token=sess_token)
    assert qr.wifi_qr_payload == "WIFI:T:WPA;S:ExampleNet_5G;P:DemoWifiPass2026;H:false;;"

    wlan_clients_xml = _build_zte_xml(
        {
            "OBJ_WLANAP_ID": [{"_InstID": "DEV.WIFI.AP5", "ESSID": "ExampleNet_5G"}],
            "OBJ_WLAN_AD_ID": [
                {
                    "_InstID": "DEV.WIFI.AP5.AD1",
                    "MACAddress": "AA:BB:CC:DD:EE:11",
                    "IPAddress": "192.168.1.50",
                    "HostName": "demo-client",
                    "RSSI": "-53",
                    "RxRate": "866000",
                    "TxRate": "433000",
                }
            ],
        }
    )
    devs = parse_accessdev(wlan_clients_xml, "router-2", "Secondary AP")
    assert len(devs) == 1
    assert devs[0].connection_type == "wifi_5"
    assert devs[0].ssid == "ExampleNet_5G"
    assert devs[0].link_rate_mbps == 866
    assert devs[0].rssi_dbm == -53

    dhcp_xml = _build_zte_xml(
        {
            "OBJ_Br0AndDhcpsHosCfg_ID": [
                {
                    "ServerEnable": "1",
                    "MinAddress": "192.168.1.10",
                    "MaxAddress": "192.168.1.200",
                    "LeaseTime": "86400",
                    "DNSServer1": "1.1.1.1",
                }
            ],
            "OBJ_DHCPHOSTINFO_ID": [
                {
                    "MACAddr": "aa:bb:cc:dd:ee:11",
                    "IPAddr": "192.168.1.50",
                    "HostName": "demo-client",
                    "ExpiredTime": "12:00:00",
                }
            ],
        }
    )
    dhcp_cfg = parse_dhcp(dhcp_xml, "router-1")
    assert dhcp_cfg.enabled is True
    assert len(dhcp_cfg.leases) == 1
    assert dhcp_cfg.leases[0].mac == "AA:BB:CC:DD:EE:11"
    assert dhcp_cfg.leases[0].expires_seconds == 43200
