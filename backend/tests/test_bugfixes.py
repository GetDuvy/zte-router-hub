"""Unit tests for Part 1 bug fixes (AES DHCP/DNS decrypt & encrypt, hostname enrichment, SSID counts, peer uplinks)."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from app.config import HubConfig, RouterEntry, ServerConfig
from app.errors import ErrorCode, ZteHubError
from app.main import create_app
from app.schemas import ConnectedDevice, DhcpConfig, DhcpLease, DnsUpdateRequest, WifiUpdateRequest
from app.services.router_manager import RouterManager
from app.zte.auth import (
    encode_zte_key_iv,
    encode_zte_value,
    extract_session_tmp_token,
    try_decode_zte_value,
)
from app.zte.client import LiveZteClient
from app.zte.xml_parser import (
    extract_encoded_fields,
    is_generic_interface_placeholder,
    parse_accessdev,
    parse_dhcp,
    parse_dns,
    parse_wifi,
)


def _generate_test_rsa_keypair() -> tuple[rsa.RSAPrivateKey, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
        .strip()
    )
    return private_key, public_pem


def test_aes_decode_roundtrip_and_unknown_key_safe_fallback() -> None:
    """Verify AES-256-CBC ZeroPadding decrypt/encrypt and clean fallback when key is wrong."""
    sess_token = "synthetic-session-token-2026"
    iv = sess_token[::-1]

    enc_ip = encode_zte_value("192.168.1.100", sess_token, iv)
    decoded, ok = try_decode_zte_value(enc_ip, sess_token)
    assert ok is True
    assert decoded == "192.168.1.100"

    wrong_decoded, wrong_ok = try_decode_zte_value(enc_ip, "wrong-token")
    assert wrong_ok is False
    assert wrong_decoded == enc_ip

    # RSA key+iv formatting matches ZTE encodeKey(key, iv) -> "<key>+<iv>"
    priv, pub_pem = _generate_test_rsa_keypair()
    enc_kv = encode_zte_key_iv("1111222233334444", "5555666677778888", pub_pem)
    plain_kv = priv.decrypt(base64.b64decode(enc_kv), asym_padding.PKCS1v15()).decode("utf-8")
    assert plain_kv == "1111222233334444+5555666677778888"

    # JS \xHH-escaped _sessionTmpToken extraction (with and without `var`)
    escaped_tok = "".join(f"\\x{ord(c):02x}" for c in "Tok24CharExample12345678")
    assert extract_session_tmp_token(f'var _sessionTmpToken = "{escaped_tok}";') == "Tok24CharExample12345678"
    assert extract_session_tmp_token(f'_sessionTmpToken = "{escaped_tok}";') == "Tok24CharExample12345678"


def test_parse_encrypted_dhcp_and_dns_xml_and_unknown_key_fallback() -> None:
    """Decrypt <encode> fields into valid IPv4s and flag undecodable fields instead of returning Base64."""
    sess_token = "tok-aes-998877"
    iv = sess_token[::-1]

    enc_min = encode_zte_value("192.168.1.100", sess_token, iv)
    enc_max = encode_zte_value("192.168.1.200", sess_token, iv)
    enc_dns1 = encode_zte_value("1.1.1.1", sess_token, iv)
    enc_dns2 = encode_zte_value("8.8.8.8", sess_token, iv)
    enc_host = encode_zte_value("demo-workstation", sess_token, iv)

    dhcp_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>MinAddress,MaxAddress,DNSServer1,DNSServer2,HostName</encode>
      <OBJ_Br0AndDhcpsHosCfg_ID>
        <Instance>
          <ParaName>ServerEnable</ParaName><ParaValue>1</ParaValue>
          <ParaName>MinAddress</ParaName><ParaValue>{enc_min}</ParaValue>
          <ParaName>MaxAddress</ParaName><ParaValue>{enc_max}</ParaValue>
          <ParaName>LeaseTime</ParaName><ParaValue>86400</ParaValue>
          <ParaName>DNSServer1</ParaName><ParaValue>{enc_dns1}</ParaValue>
          <ParaName>DNSServer2</ParaName><ParaValue>{enc_dns2}</ParaValue>
        </Instance>
      </OBJ_Br0AndDhcpsHosCfg_ID>
      <OBJ_DHCPHOSTINFO_ID>
        <Instance>
          <ParaName>MACAddr</ParaName><ParaValue>aa:bb:cc:dd:ee:01</ParaValue>
          <ParaName>IPAddr</ParaName><ParaValue>192.168.1.101</ParaValue>
          <ParaName>HostName</ParaName><ParaValue>{enc_host}</ParaValue>
          <ParaName>ExpiredTime</ParaName><ParaValue>3600</ParaValue>
        </Instance>
      </OBJ_DHCPHOSTINFO_ID>
    </ajax_response_xml_root>"""

    assert extract_encoded_fields(dhcp_xml) == {"MinAddress", "MaxAddress", "DNSServer1", "DNSServer2", "HostName"}

    parsed = parse_dhcp(dhcp_xml, router_id="router-1", sess_token=sess_token)
    assert parsed.enabled is True
    assert parsed.encrypted is False
    assert parsed.encrypted_fields == []
    assert parsed.start_ip == "192.168.1.100"
    assert parsed.end_ip == "192.168.1.200"
    assert parsed.dns_servers == ["1.1.1.1", "8.8.8.8"]
    assert parsed.leases[0].hostname == "demo-workstation"

    # Unknown session token must safely set encrypted=True without exposing raw Base64 in IP fields
    fallback = parse_dhcp(dhcp_xml, router_id="router-1", sess_token="wrong-session-token")
    assert fallback.encrypted is True
    assert set(fallback.encrypted_fields) == {"start_ip", "end_ip", "DNSServer1", "DNSServer2"}
    assert fallback.start_ip is None
    assert fallback.end_ip is None
    assert fallback.dns_servers == []

    # Same safe decode + fallback on DNS XML
    dns_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>SerIPAddress1,SerIPAddress2</encode>
      <OBJ_DNS_ID>
        <Instance>
          <ParaName>SerIPAddress1</ParaName><ParaValue>{enc_dns1}</ParaValue>
          <ParaName>SerIPAddress2</ParaName><ParaValue>{enc_dns2}</ParaValue>
          <ParaName>DomainName</ParaName><ParaValue>lan.example</ParaValue>
        </Instance>
      </OBJ_DNS_ID>
    </ajax_response_xml_root>"""

    dns_ok = parse_dns(dns_xml, router_id="router-1", sess_token=sess_token)
    assert dns_ok.encrypted is False
    assert dns_ok.dns_servers == ["1.1.1.1", "8.8.8.8"]
    assert dns_ok.domain_name == "lan.example"

    dns_unknown = parse_dns(dns_xml, router_id="router-1", sess_token="wrong-key")
    assert dns_unknown.encrypted is True
    assert dns_unknown.dns_servers == []


@respx.mock
async def test_live_client_dhcp_decrypt_and_dns_reencrypt_post() -> None:
    """Verify LiveZteClient decrypts GET DHCP/DNS and re-encrypts PUT DNS with form `encode` + `Check`."""
    private_key, public_pem = _generate_test_rsa_keypair()
    js_escaped_pem = public_pem.replace("\n", "\\n")
    base_url = "http://192.168.1.1"
    sess_token = "live-sess-token-abc123"
    iv = sess_token[::-1]

    pre_login_html = '<html><body><input id="Frm_Password" /><script>var s = sha256(Password + t);</script></body></html>'
    post_login_html = f"""
    <html><body><script>
    var _sessionTmpToken = "{sess_token}";
    var curRight = "1";
    var commConf = JSON.parse('{{"getEncode":true,"setEncode":true,"IntegCheck":true}}');
    function asyEncode(srcStr) {{ var pubKey = "{js_escaped_pem}"; return pubKey; }}
    </script></body></html>
    """
    dhcp_basic_xml = f"""<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>MinAddress,MaxAddress,DNSServer1,DNSServer2</encode>
      <OBJ_Br0AndDhcpsHosCfg_ID><Instance>
        <ParaName>ServerEnable</ParaName><ParaValue>1</ParaValue>
        <ParaName>MinAddress</ParaName><ParaValue>{encode_zte_value("192.168.1.2", sess_token, iv)}</ParaValue>
        <ParaName>MaxAddress</ParaName><ParaValue>{encode_zte_value("192.168.1.250", sess_token, iv)}</ParaValue>
        <ParaName>LeaseTime</ParaName><ParaValue>86400</ParaValue>
        <ParaName>DNSServer1</ParaName><ParaValue>{encode_zte_value("1.1.1.1", sess_token, iv)}</ParaValue>
        <ParaName>DNSServer2</ParaName><ParaValue>{encode_zte_value("9.9.9.9", sess_token, iv)}</ParaValue>
      </Instance></OBJ_Br0AndDhcpsHosCfg_ID>
    </ajax_response_xml_root>"""
    empty_ok_xml = "<ajax_response_xml_root><IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID></ajax_response_xml_root>"

    dns_xml_get = f"""<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>SerIPAddress1,SerIPAddress2</encode>
      <OBJ_DNS_ID><Instance>
        <ParaName>SerIPAddress1</ParaName><ParaValue>{encode_zte_value("1.1.1.1", sess_token, iv)}</ParaValue>
        <ParaName>SerIPAddress2</ParaName><ParaValue>{encode_zte_value("9.9.9.9", sess_token, iv)}</ParaValue>
      </Instance></OBJ_DNS_ID>
    </ajax_response_xml_root>"""

    dns_xml_after = f"""<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>SerIPAddress1,SerIPAddress2</encode>
      <OBJ_DNS_ID><Instance>
        <ParaName>SerIPAddress1</ParaName><ParaValue>{encode_zte_value("8.8.8.8", sess_token, iv)}</ParaValue>
        <ParaName>SerIPAddress2</ParaName><ParaValue>{encode_zte_value("1.0.0.1", sess_token, iv)}</ParaValue>
      </Instance></OBJ_DNS_ID>
    </ajax_response_xml_root>"""

    dhcp_basic_xml_after = f"""<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <encode>MinAddress,MaxAddress,DNSServer1,DNSServer2</encode>
      <OBJ_Br0AndDhcpsHosCfg_ID><Instance>
        <ParaName>ServerEnable</ParaName><ParaValue>1</ParaValue>
        <ParaName>MinAddress</ParaName><ParaValue>{encode_zte_value("192.168.1.2", sess_token, iv)}</ParaValue>
        <ParaName>MaxAddress</ParaName><ParaValue>{encode_zte_value("192.168.1.250", sess_token, iv)}</ParaValue>
        <ParaName>LeaseTime</ParaName><ParaValue>86400</ParaValue>
        <ParaName>DNSServer1</ParaName><ParaValue>{encode_zte_value("8.8.8.8", sess_token, iv)}</ParaValue>
        <ParaName>DNSServer2</ParaName><ParaValue>{encode_zte_value("1.0.0.1", sess_token, iv)}</ParaValue>
      </Instance></OBJ_Br0AndDhcpsHosCfg_ID>
    </ajax_response_xml_root>"""

    root_calls = 0

    def _root_get(request: httpx.Request) -> httpx.Response:
        nonlocal root_calls
        root_calls += 1
        return httpx.Response(200, text=pre_login_html if root_calls == 1 else post_login_html)

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(side_effect=_root_get)
    respx.get(f"{base_url}/jquery/common_lib.js").mock(return_value=httpx.Response(200, text="h.sha256=1;"))
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "pre-tok", "lockingTime": 0})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>99887766</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": sess_token, "lockingTime": 0, "login_need_refresh": True})
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": ""})
    )
    def _menu_view(request: httpx.Request) -> httpx.Response:
        tag_param = request.url.params.get("_tag", "")
        if tag_param == "dns":
            return httpx.Response(
                200,
                text='<div/><script>var _sessionTmpToken = "rotated-dns-token-999";</script>',
            )
        return httpx.Response(
            200,
            text=f'<div/><script>var _sessionTmpToken = "{sess_token}";</script>',
        )

    respx.get(url__regex=r"^http://192\.168\.1\.1/\?_type=menuView.*").mock(
        side_effect=_menu_view
    )

    captured_dhcp_posts: list[str] = []
    dhcp_updated = False

    def _dhcp_basic_get(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=dhcp_basic_xml_after if dhcp_updated else dhcp_basic_xml)

    def _dhcp_basic_post(request: httpx.Request) -> httpx.Response:
        nonlocal dhcp_updated
        dhcp_updated = True
        captured_dhcp_posts.append(request.content.decode("utf-8"))
        return httpx.Response(200, text=dhcp_basic_xml_after)

    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua"}).mock(
        side_effect=_dhcp_basic_get
    )
    respx.post(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua"}).mock(
        side_effect=_dhcp_basic_post
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPHostInfo_lua.lua"}).mock(
        return_value=httpx.Response(200, text=empty_ok_xml)
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua"}).mock(
        return_value=httpx.Response(200, text=empty_ok_xml)
    )

    dns_gets = 0

    def _dns_get(request: httpx.Request) -> httpx.Response:
        nonlocal dns_gets
        dns_gets += 1
        return httpx.Response(200, text=dns_xml_get if dns_gets == 1 else dns_xml_after)

    captured_dns_posts: list[tuple[str, dict[str, str]]] = []

    def _dns_post(request: httpx.Request) -> httpx.Response:
        captured_dns_posts.append((request.content.decode("utf-8"), dict(request.headers)))
        return httpx.Response(200, text=dns_xml_after)

    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "dns_localdns_lua.lua"}).mock(side_effect=_dns_get)
    respx.post(f"{base_url}/", params={"_type": "menuData", "_tag": "dns_localdns_lua.lua"}).mock(side_effect=_dns_post)

    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password="synthetic-password",
    )
    try:
        dhcp = await client.get_dhcp_config()
        assert dhcp.encrypted is False
        assert dhcp.start_ip == "192.168.1.2"
        assert dhcp.end_ip == "192.168.1.250"
        assert dhcp.dns_servers == ["1.1.1.1", "9.9.9.9"]

        updated_dns = await client.set_dns_config(
            DnsUpdateRequest(dns_servers=["8.8.8.8", "1.0.0.1"], confirm=True)
        )
        assert updated_dns.dns_servers == ["8.8.8.8", "1.0.0.1"]
    finally:
        await client.close()

    assert len(captured_dhcp_posts) == 1
    assert len(captured_dns_posts) == 1
    body, hdrs = captured_dns_posts[0]
    form = parse_qs(body)
    assert "encode" in form
    assert "Check" in hdrs or "check" in {k.lower(): v for k, v in hdrs.items()}
    key_iv = private_key.decrypt(base64.b64decode(form["encode"][0]), asym_padding.PKCS1v15()).decode("utf-8")
    ck, civ = key_iv.split("+", 1)
    aes_key = hashlib.sha256(ck.encode("utf-8")).digest()
    aes_iv = hashlib.sha256(civ.encode("utf-8")).digest()[:16]
    dec = Cipher(algorithms.AES(aes_key), modes.CBC(aes_iv)).decryptor()
    plain_dns1 = (dec.update(base64.b64decode(form["SerIPAddress1"][0])) + dec.finalize()).rstrip(b"\x00").decode("utf-8")
    assert plain_dns1 == "8.8.8.8"

    dhcp_form = parse_qs(captured_dhcp_posts[0])
    assert "encode" in dhcp_form
    d_key_iv = private_key.decrypt(base64.b64decode(dhcp_form["encode"][0]), asym_padding.PKCS1v15()).decode("utf-8")
    dck, dciv = d_key_iv.split("+", 1)
    d_dec = Cipher(
        algorithms.AES(hashlib.sha256(dck.encode("utf-8")).digest()),
        modes.CBC(hashlib.sha256(dciv.encode("utf-8")).digest()[:16]),
    ).decryptor()
    plain_dhcp_dns1 = (d_dec.update(base64.b64decode(dhcp_form["DNSServer1"][0])) + d_dec.finalize()).rstrip(b"\x00").decode("utf-8")
    assert plain_dhcp_dns1 == "8.8.8.8"


def test_put_dns_dry_run_support(mock_env: Path) -> None:
    """Verify PUT /api/v1/routers/{router_id}/dns supports dry_run=true cleanly."""
    app = create_app()
    with TestClient(app) as client:
        res = client.put(
            "/api/v1/routers/router-1/dns",
            json={"dns_servers": ["1.1.1.1", "8.8.8.8"], "dry_run": True, "confirm": False},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["dry_run"] is True
        assert body["applied"] is False
        assert body["after"]["dns_servers"] == ["1.1.1.1", "8.8.8.8"]


def test_parse_accessdev_extracts_interface_placeholders() -> None:
    """Generic ZTE interface names (DEV.WIFI.AP1, LAN1) go to interface_label, not hostname."""
    assert is_generic_interface_placeholder("DEV.WIFI.AP1") is True
    assert is_generic_interface_placeholder("LAN1") is True
    assert is_generic_interface_placeholder("demo-laptop-01") is False

    xml = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <OBJ_WLAN_AD_ID>
        <Instance>
          <_InstID>DEV.WIFI.AP1.STA1</_InstID>
          <MACAddress>aa:bb:cc:dd:ee:11</MACAddress>
          <IPAddress>192.168.1.10</IPAddress>
          <HostName>DEV.WIFI.AP1</HostName>
          <SSID>ExampleNet_2G</SSID>
          <RSSI>-56</RSSI>
          <Active>1</Active>
        </Instance>
      </OBJ_WLAN_AD_ID>
      <OBJ_ACCESSDEV_ID>
        <Instance>
          <MACAddress>aa:bb:cc:dd:ee:90</MACAddress>
          <IPAddress>192.168.1.1</IPAddress>
          <HostName>LAN1</HostName>
          <InterfaceType>LAN</InterfaceType>
          <Active>1</Active>
        </Instance>
      </OBJ_ACCESSDEV_ID>
    </ajax_response_xml_root>"""

    devs = parse_accessdev(xml, router_id="router-2", router_name="Secondary AP")
    wifi_dev = next(d for d in devs if d.mac == "AA:BB:CC:DD:EE:11")
    assert wifi_dev.hostname == ""
    assert wifi_dev.interface_label == "DEV.WIFI.AP1"

    lan_dev = next(d for d in devs if d.mac == "AA:BB:CC:DD:EE:90")
    assert lan_dev.hostname == ""
    assert lan_dev.interface_label == "LAN1"


async def test_bug2_and_bug3_enrichment_ssid_counts_and_uplink_exclusion(
    mock_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify router-2 hostname enrichment from router-1 DHCP, SSID client counts, and uplink classification."""
    cfg = HubConfig(
        server=ServerConfig(mock_mode=True),
        routers=[
            RouterEntry(
                id="router-1",
                name="Primary ONT",
                model="F6600P",
                role="primary_ont",
                base_url="http://192.168.1.1",
            ),
            RouterEntry(
                id="router-2",
                name="Secondary AP",
                model="F670L",
                role="secondary_ap",
                base_url="http://192.168.1.2",
            ),
        ],
        data_dir=mock_env,
    )
    manager = RouterManager(cfg)
    try:
        c1 = manager.get_client("router-1")
        c2 = manager.get_client("router-2")

        async def _c1_devs() -> list[ConnectedDevice]:
            return [
                ConnectedDevice(
                    mac="AA:BB:CC:DD:EE:11",
                    ip="192.168.1.50",
                    hostname="demo-phone-01",
                    router_id="router-1",
                    router_name="Primary ONT",
                    connection_type="lan",
                    active=True,
                    seen_on_routers=["router-1"],
                )
            ]

        async def _c1_dhcp() -> DhcpConfig:
            return DhcpConfig(
                router_id="router-1",
                enabled=True,
                start_ip="192.168.1.2",
                end_ip="192.168.1.250",
                dns_servers=["1.1.1.1"],
                leases=[
                    DhcpLease(mac="AA:BB:CC:DD:EE:11", ip="192.168.1.50", hostname="demo-phone-01"),
                    DhcpLease(mac="AA:BB:CC:DD:EE:22", ip="192.168.1.51", hostname="demo-laptop-02"),
                ],
            )

        async def _c2_devs() -> list[ConnectedDevice]:
            return [
                ConnectedDevice(
                    mac="AA:BB:CC:DD:EE:11",
                    ip="192.168.1.50",
                    hostname="",
                    interface_label="DEV.WIFI.AP1",
                    router_id="router-2",
                    router_name="Secondary AP",
                    connection_type="wifi_24",
                    ssid="ExampleNet_AP2_2G",
                    rssi_dbm=-55,
                    active=True,
                    seen_on_routers=["router-2"],
                ),
                ConnectedDevice(
                    mac="AA:BB:CC:DD:EE:22",
                    ip="192.168.1.51",
                    hostname="",
                    interface_label="DEV.WIFI.AP5",
                    router_id="router-2",
                    router_name="Secondary AP",
                    connection_type="wifi_5",
                    ssid="ExampleNet_AP2_5G",
                    rssi_dbm=-48,
                    active=True,
                    seen_on_routers=["router-2"],
                ),
                # Primary router uplink seen on router-2 LAN1
                ConnectedDevice(
                    mac="AA:BB:CC:DD:EE:F1",
                    ip="192.168.1.1",
                    hostname="",
                    interface_label="LAN1",
                    router_id="router-2",
                    router_name="Secondary AP",
                    connection_type="lan",
                    active=True,
                    seen_on_routers=["router-2"],
                ),
            ]

        monkeypatch.setattr(c1, "get_connected_devices", _c1_devs)
        monkeypatch.setattr(c1, "get_dhcp_config", _c1_dhcp)
        monkeypatch.setattr(c2, "get_connected_devices", _c2_devs)

        await manager.poller.poll_all(force=True)

        # Default device listing excludes peer router uplink, enriches hostnames & keeps interface_label
        merged_default = await manager.get_merged_devices(include_uplinks=False)
        assert merged_default.uplink_count == 1
        assert merged_default.online_count == 2
        assert merged_default.total == 3
        by_mac = {d.mac: d for d in merged_default.devices}
        assert by_mac["AA:BB:CC:DD:EE:11"].hostname == "demo-phone-01"
        assert by_mac["AA:BB:CC:DD:EE:11"].interface_label == "DEV.WIFI.AP1"
        assert by_mac["AA:BB:CC:DD:EE:22"].hostname == "demo-laptop-02"
        assert by_mac["AA:BB:CC:DD:EE:22"].interface_label == "DEV.WIFI.AP5"
        assert "AA:BB:CC:DD:EE:F1" not in by_mac

        # include_uplinks=True returns the peer router labeled as Uplink: Primary ONT
        merged_with_uplinks = await manager.get_merged_devices(include_uplinks=True)
        assert merged_with_uplinks.total == 4
        uplink = next(d for d in merged_with_uplinks.devices if d.mac == "AA:BB:CC:DD:EE:F1")
        assert uplink.device_role == "router_uplink"
        assert uplink.hostname == "Uplink: Primary ONT"
        assert uplink.interface_label == "LAN1"

        # router-2 connected_clients_count excludes the uplink
        status2 = await manager.get_router_status("router-2")
        assert status2.connected_clients_count == 2

        # SSID associated_clients counts match active clients by router_id, band, and ssid
        wifi2 = await manager.get_wifi_config("router-2")
        ssid_2g = next(s for s in wifi2.ssids if s.ssid == "ExampleNet_AP2_2G")
        ssid_5g = next(s for s in wifi2.ssids if s.ssid == "ExampleNet_AP2_5G")
        assert ssid_2g.associated_clients == 1
        assert ssid_5g.associated_clients == 1
    finally:
        await manager.stop()


@respx.mock
async def test_f6600p_band_steering_inverted_mesh_bs_parse_and_write() -> None:
    """Verify inverted MeshBSEnable parse & Band Steering form write (_InstID=DEV.MULTIAPCFG)."""
    base_url = "http://192.168.1.1"
    bs_xml_on = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
      <OBJ_MULTIAP_BANDSTEER_ID><Instance>
        <ParaName>_InstID</ParaName><ParaValue>DEV.MULTIAPCFG</ParaValue>
        <ParaName>EnBandSteer</ParaName><ParaValue>1</ParaValue>
        <ParaName>MeshBSEnable</ParaName><ParaValue>0</ParaValue>
        <ParaName>BsRssiLmt24G</ParaName><ParaValue>-78</ParaValue>
      </Instance></OBJ_MULTIAP_BANDSTEER_ID>
    </ajax_response_xml_root>"""

    bs_xml_off_only_mesh = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <OBJ_MULTIAP_BANDSTEER_ID><Instance>
        <ParaName>_InstID</ParaName><ParaValue>DEV.MULTIAPCFG</ParaValue>
        <ParaName>MeshBSEnable</ParaName><ParaValue>1</ParaValue>
      </Instance></OBJ_MULTIAP_BANDSTEER_ID>
    </ajax_response_xml_root>"""

    assert parse_wifi(bs_xml_on, "router-1", "Primary ONT", "F6600P").band_steering_enabled is True
    assert parse_wifi(bs_xml_off_only_mesh, "router-1", "Primary ONT", "F6600P").band_steering_enabled is False

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(
        return_value=httpx.Response(200, text='<input id="Frm_Password" /><script>var _sessionTmpToken="tok123";</script>')
    )
    respx.get(f"{base_url}/jquery/common_lib.js").mock(return_value=httpx.Response(200, text="h.sha256=1;"))
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "pre", "lockingTime": 0})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>112233</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok123", "lockingTime": 0, "login_need_refresh": True})
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": ""})
    )
    respx.get(url__regex=r"^http://192\.168\.1\.1/\?_type=menuView.*").mock(return_value=httpx.Response(200, text="<div/>"))
    empty_ok = "<ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR></ajax_response_xml_root>"
    for tag in ("wlan_wlanbasicadconf_lua.lua", "wlan_wlansssidconf_lua.lua", "wlan_wlanstatus_lua.lua"):
        respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": tag}).mock(
            return_value=httpx.Response(200, text=empty_ok)
        )

    bs_updated = False
    bs_posts: list[dict[str, list[str]]] = []

    def _bs_get(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=bs_xml_off_only_mesh if bs_updated else bs_xml_on)

    def _bs_post(req: httpx.Request) -> httpx.Response:
        nonlocal bs_updated
        bs_updated = True
        bs_posts.append(parse_qs(req.content.decode("utf-8")))
        return httpx.Response(200, text=bs_xml_off_only_mesh)

    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_BandSteering_lua.lua"}).mock(side_effect=_bs_get)
    respx.post(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_BandSteering_lua.lua"}).mock(side_effect=_bs_post)

    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password="synthetic-password",
    )
    try:
        res = await client.update_wifi_config(WifiUpdateRequest(band_steering_enabled=False, dry_run=False, confirm=True))
        assert res.band_steering_enabled is False
    finally:
        await client.close()

    assert len(bs_posts) == 1
    assert bs_posts[0]["_InstID"] == ["DEV.MULTIAPCFG"]
    assert bs_posts[0]["EnBandSteer"] == ["0"]
    assert bs_posts[0]["MeshBSEnable"] == ["1"]
    assert bs_posts[0]["BsRssiLmt24G"] == ["-78"]


@respx.mock
async def test_f6600p_static_dhcp_binding_parse_and_write_includes_name() -> None:
    """Verify OBJ_DHCPBIND_ID static lease parsing & required Name submission on F6600P."""
    base_url = "http://192.168.1.1"
    static_xml = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORSTR>SUCC</IF_ERRORSTR>
      <OBJ_DHCPBIND_ID><Instance>
        <ParaName>_InstID</ParaName><ParaValue>IGD.LD1.HostCfg.DHCPBind1</ParaValue>
        <ParaName>Name</ParaName><ParaValue>demo-nas</ParaValue>
        <ParaName>MACAddr</ParaName><ParaValue>aa:bb:cc:dd:ee:44</ParaValue>
        <ParaName>IPAddr</ParaName><ParaValue>192.168.1.44</ParaValue>
      </Instance></OBJ_DHCPBIND_ID>
    </ajax_response_xml_root>"""
    parsed = parse_dhcp(
        "<ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR></ajax_response_xml_root>",
        "router-1",
        extra_xmls=[static_xml],
    )
    assert len(parsed.leases) == 1
    assert parsed.leases[0].mac == "AA:BB:CC:DD:EE:44"
    assert parsed.leases[0].is_static is True

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(
        return_value=httpx.Response(200, text='<input id="Frm_Password" /><script>var _sessionTmpToken="tok123";</script>')
    )
    respx.get(f"{base_url}/jquery/common_lib.js").mock(return_value=httpx.Response(200, text="h.sha256=1;"))
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "pre", "lockingTime": 0})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>112233</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok123", "lockingTime": 0, "login_need_refresh": True})
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": ""})
    )
    respx.get(url__regex=r"^http://192\.168\.1\.1/\?_type=menuView.*").mock(return_value=httpx.Response(200, text="<div/>"))
    empty_ok = "<ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR></ajax_response_xml_root>"
    for tag in ("Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua", "Localnet_LanMgrIpv4_DHCPHostInfo_lua.lua"):
        respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": tag}).mock(return_value=httpx.Response(200, text=empty_ok))

    static_posts: list[dict[str, list[str]]] = []
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua"}).mock(
        return_value=httpx.Response(200, text=empty_ok)
    )

    def _static_post(req: httpx.Request) -> httpx.Response:
        static_posts.append(parse_qs(req.content.decode("utf-8")))
        return httpx.Response(200, text=static_xml)

    respx.post(f"{base_url}/", params={"_type": "menuData", "_tag": "Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua"}).mock(
        side_effect=_static_post
    )

    from app.schemas import StaticLeaseRequest

    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password="synthetic-password",
    )
    try:
        await client.set_static_lease(
            StaticLeaseRequest(mac="AA:BB:CC:DD:EE:44", ip="192.168.1.44", hostname="demo-nas", action="add", confirm=True)
        )
    finally:
        await client.close()

    assert len(static_posts) == 1
    assert static_posts[0]["Name"] == ["demo-nas"]
    assert static_posts[0]["MACAddr"] == ["AA:BB:CC:DD:EE:44"]
    assert static_posts[0]["IPAddr"] == ["192.168.1.44"]


def test_patch_dhcp_peer_overlap_guard_and_apply(mock_env: Path) -> None:
    """Verify PATCH /dhcp warns/refuses unreserved peer static LAN IP overlap unless allow_peer_ip_overlap=True."""
    app = create_app()
    with TestClient(app) as client:
        dry = client.patch(
            "/api/v1/routers/router-1/dhcp",
            json={"start_ip": "192.168.1.2", "end_ip": "192.168.1.100", "dry_run": True, "confirm": False},
        )
        assert dry.status_code == 200
        assert any("192.168.1.2" in w for w in dry.json()["warnings"])

        blocked = client.patch(
            "/api/v1/routers/router-1/dhcp",
            json={"start_ip": "192.168.1.2", "end_ip": "192.168.1.100", "dry_run": False, "confirm": True},
        )
        assert blocked.status_code in (400, 409)

        allowed = client.patch(
            "/api/v1/routers/router-1/dhcp",
            json={
                "start_ip": "192.168.1.10",
                "end_ip": "192.168.1.200",
                "lease_time_seconds": 43200,
                "dns_servers": ["1.1.1.1", "8.8.8.8"],
                "dry_run": False,
                "confirm": True,
            },
        )
        assert allowed.status_code == 200
        assert allowed.json()["applied"] is True
        assert allowed.json()["after"]["start_ip"] == "192.168.1.10"
        assert allowed.json()["after"]["dns_servers"] == ["1.1.1.1", "8.8.8.8"]


@respx.mock
async def test_live_backup_404_surfaces_firmware_diagnostic() -> None:
    """Verify 404 defCfgMgr firmware pages surface explicit UNSUPPORTED_TAG diagnostic instead of SessionTimeout."""
    base_url = "http://192.168.1.1"
    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(
        return_value=httpx.Response(200, text='<input id="Frm_Password" /><script>var _sessionTmpToken="tok123";</script>')
    )
    respx.get(f"{base_url}/jquery/common_lib.js").mock(return_value=httpx.Response(200, text="h.sha256=1;"))
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "pre", "lockingTime": 0})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>112233</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok123", "lockingTime": 0, "login_need_refresh": True})
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": ""})
    )
    respx.get(url__regex=r"^http://192\.168\.1\.1/\?_type=menuView.*").mock(
        return_value=httpx.Response(200, text="<title>404 Not Found</title>")
    )

    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password="synthetic-password",
    )
    try:
        with pytest.raises(ZteHubError) as exc_info:
            await client.download_config_backup()
        assert exc_info.value.code == ErrorCode.UNSUPPORTED_TAG
        assert exc_info.value.status_code == 501
        assert exc_info.value.details.get("reason") == "firmware_disabled_defcfgmgr_404"
    finally:
        await client.close()
