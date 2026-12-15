"""Phase 3 verification tests for ZTE RSA/AES write crypto, REST write endpoints, MCP tools, and ztectl CLI."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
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
from typer.testing import CliRunner

import mcp_server
from app.cli import app as cli_app
from app.core.audit import read_audit_entries
from app.main import create_app
from app.schemas import ErrorResponse, SnapshotDiffResponse, WifiUpdateRequest, WriteResult
from app.zte.auth import (
    build_integrity_check_header,
    encode_zte_key_iv,
    encode_zte_value,
    parse_shell_metadata,
    rsa_encrypt_pkcs1v15,
)
from app.zte.client import LiveZteClient


def _generate_synthetic_rsa_keypair() -> tuple[rsa.RSAPrivateKey, str]:
    """Generate a synthetic RSA-2048 keypair at test time (no hardcoded keys)."""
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


def test_rsa_integ_check_and_aes_set_encode_roundtrip() -> None:
    """Verify dynamic asyEncode PEM parsing, AES-256-CBC setEncode roundtrip, and RSA Check header."""
    private_key, public_pem = _generate_synthetic_rsa_keypair()
    js_escaped_pem = public_pem.replace("\n", "\\n")
    html = f"""
    <html><body><script>
    var _sessionTmpToken = "tmp-tok-123";
    var commConf = JSON.parse('{{"getEncode":true,"setEncode":true,"IntegCheck":true}}');
    function asyEncode(srcStr) {{
        var pubKey = "{js_escaped_pem}";
        var encrypt = new JSEncrypt();
        encrypt.setPublicKey(pubKey);
        return encrypt.encrypt(srcStr);
    }}
    </script></body></html>
    """
    meta = parse_shell_metadata(html)
    assert meta["rsa_public_key_pem"] is not None
    assert meta["rsa_public_key_pem"].strip() == public_pem

    # AES-256-CBC ZeroPadding encode_zte_value roundtrip
    crypto_key = "1234567890123456"
    crypto_iv = "6543210987654321"
    secret_phrase = "synthetic-wifi-pass-321"
    encoded = encode_zte_value(secret_phrase, crypto_key, crypto_iv)
    assert encoded != secret_phrase

    aes_key = hashlib.sha256(crypto_key.encode("utf-8")).digest()
    aes_iv = hashlib.sha256(crypto_iv.encode("utf-8")).digest()[:16]
    decryptor = Cipher(algorithms.AES(aes_key), modes.CBC(aes_iv)).decryptor()
    raw = decryptor.update(base64.b64decode(encoded)) + decryptor.finalize()
    assert raw.rstrip(b"\x00").decode("utf-8") == secret_phrase

    # RSA PKCS1v15 + Check SHA-256 header roundtrip
    enc_key_iv = encode_zte_key_iv(crypto_key, crypto_iv, public_pem)
    decrypted_key_iv = private_key.decrypt(base64.b64decode(enc_key_iv), asym_padding.PKCS1v15()).decode("utf-8")
    assert decrypted_key_iv == f"{crypto_key}+{crypto_iv}"

    body = "IF_ACTION=Apply&ESSID=ExampleNet_Lab&_sessionTOKEN=tmp-tok-123"
    check_header = build_integrity_check_header(body, public_pem)
    decrypted_digest = private_key.decrypt(base64.b64decode(check_header), asym_padding.PKCS1v15()).decode("utf-8")
    assert decrypted_digest == hashlib.sha256(body.encode("utf-8")).hexdigest()


@respx.mock
async def test_live_client_signed_encrypted_write_post(caplog: pytest.LogCaptureFixture) -> None:
    """Verify LiveZteClient attaches RSA `Check` + `encode` headers and AES-encodes password fields."""
    private_key, public_pem = _generate_synthetic_rsa_keypair()
    js_escaped_pem = public_pem.replace("\n", "\\n")
    base_url = "http://192.168.1.1"
    router_pw = "synthetic-admin-pw"
    wifi_pw = "synthetic-new-wifi-pass"
    sess_token = "tmp-signed-session-777"

    pre_login_html = '<html><body><input id="Frm_Password" /><script>var s = sha256(Password + t);</script></body></html>'
    post_login_html = f"""
    <html><body><script>
    var _sessionTmpToken = "{sess_token}";
    var curRight = "4";
    var commConf = JSON.parse('{{"getEncode":true,"setEncode":true,"IntegCheck":true}}');
    var menuTreeJSON = [{{"id":"wlan","page":"wlanBasic"}}];
    function asyEncode(srcStr) {{
        var pub = "{js_escaped_pem}";
        return pub;
    }}
    </script></body></html>
    """
    wlan_ssid_xml = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORTYPE>SUCC</IF_ERRORTYPE>
      <OBJ_WLAN_AP_ID>
        <Instance>
          <ParaName>WLANViewName</ParaName><ParaValue>WLAN1</ParaValue>
          <ParaName>ESSID</ParaName><ParaValue>ExampleNet_2G</ParaValue>
          <ParaName>Enable</ParaName><ParaValue>1</ParaValue>
          <ParaName>ESSIDHideEnable</ParaName><ParaValue>0</ParaValue>
          <ParaName>BeaconType</ParaName><ParaValue>11i</ParaValue>
        </Instance>
      </OBJ_WLAN_AP_ID>
      <OBJ_WLAN_PSK_ID>
        <Instance>
          <ParaName>WLANViewName</ParaName><ParaValue>WLAN1</ParaValue>
          <ParaName>KeyPassphrase</ParaName><ParaValue>oldpass123</ParaValue>
        </Instance>
      </OBJ_WLAN_PSK_ID>
    </ajax_response_xml_root>"""
    wlan_basic_xml = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORTYPE>SUCC</IF_ERRORTYPE>
      <OBJ_WLANSETTING_ID>
        <Instance>
          <ParaName>ViewName</ParaName><ParaValue>IGD.LD1.WLAN1</ParaValue>
          <ParaName>Band</ParaName><ParaValue>2.4GHz</ParaValue>
          <ParaName>RadioStatus</ParaName><ParaValue>1</ParaValue>
          <ParaName>Channel</ParaName><ParaValue>Auto</ParaValue>
          <ParaName>BandWidth</ParaName><ParaValue>20M</ParaValue>
          <ParaName>TxPower</ParaName><ParaValue>100</ParaValue>
        </Instance>
      </OBJ_WLANSETTING_ID>
    </ajax_response_xml_root>"""
    band_steering_xml = """<?xml version="1.0" encoding="utf-8"?>
    <ajax_response_xml_root>
      <IF_ERRORPARAM>SUCC</IF_ERRORPARAM><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORTYPE>SUCC</IF_ERRORTYPE>
      <OBJ_BANDSTEERING_ID><Instance><ParaName>BandSteeringEnable</ParaName><ParaValue>0</ParaValue></Instance></OBJ_BANDSTEERING_ID>
    </ajax_response_xml_root>"""

    get_root_calls = 0

    def _root_get(request: httpx.Request) -> httpx.Response:
        nonlocal get_root_calls
        get_root_calls += 1
        return httpx.Response(200, text=pre_login_html if get_root_calls == 1 else post_login_html)

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(side_effect=_root_get)
    respx.get(f"{base_url}/jquery/common_lib.js").mock(return_value=httpx.Response(200, text="h.sha256=1;"))
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "pre-tok", "lockingTime": 0, "loginErrMsg": ""})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>11223344</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": sess_token, "lockingTime": 0, "login_need_refresh": True})
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": ""})
    )
    respx.get(url__regex=r"^http://192\.168\.1\.1/\?_type=menuView.*").mock(
        return_value=httpx.Response(200, text="<div/>")
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_wlanbasicadconf_lua.lua"}).mock(
        return_value=httpx.Response(200, text=wlan_basic_xml)
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_wlansssidconf_lua.lua"}).mock(
        return_value=httpx.Response(200, text=wlan_ssid_xml)
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_BandSteering_lua.lua"}).mock(
        return_value=httpx.Response(200, text=band_steering_xml)
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_wlanstatus_lua.lua"}).mock(
        return_value=httpx.Response(
            200,
            text="<ajax_response_xml_root><IF_ERRORPARAM>SUCC</IF_ERRORPARAM></ajax_response_xml_root>",
        )
    )

    captured_posts: list[tuple[str, dict[str, str]]] = []

    def _ssid_post(request: httpx.Request) -> httpx.Response:
        raw_body = request.content.decode("utf-8")
        captured_posts.append((raw_body, dict(request.headers)))
        return httpx.Response(200, text=wlan_ssid_xml)

    respx.post(f"{base_url}/", params={"_type": "menuData", "_tag": "wlan_wlansssidconf_lua.lua"}).mock(
        side_effect=_ssid_post
    )

    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password=router_pw,
    )
    with caplog.at_level(logging.DEBUG):
        try:
            await client.update_wifi_config(
                WifiUpdateRequest(
                    ssid_index=1,
                    ssid="ExampleNet_2G_New",
                    password=wifi_pw,
                    confirm=True,
                )
            )
        finally:
            await client.close()

    assert len(captured_posts) == 1
    raw_body, headers = captured_posts[0]
    lowered_headers = {k.lower(): v for k, v in headers.items()}
    assert "check" in lowered_headers

    # Verify Check header matches SHA256(raw_body)
    decrypted_check = private_key.decrypt(
        base64.b64decode(lowered_headers["check"]), asym_padding.PKCS1v15()
    ).decode("utf-8")
    assert decrypted_check == hashlib.sha256(raw_body.encode("utf-8")).hexdigest()

    form = parse_qs(raw_body)
    assert "encode" in form
    # Verify encode form param decrypts to `<16-digit key>+<16-digit iv>` and decrypts KeyPassphrase
    key_iv = private_key.decrypt(
        base64.b64decode(form["encode"][0]), asym_padding.PKCS1v15()
    ).decode("utf-8")
    assert "+" in key_iv
    crypto_key, crypto_iv = key_iv.split("+", 1)
    assert len(crypto_key) == 16 and len(crypto_iv) == 16

    assert form["_sessionTOKEN"] == [sess_token]
    encoded_pw = form["KeyPassphrase"][0]
    assert encoded_pw != wifi_pw
    aes_key = hashlib.sha256(crypto_key.encode("utf-8")).digest()
    aes_iv = hashlib.sha256(crypto_iv.encode("utf-8")).digest()[:16]
    decryptor = Cipher(algorithms.AES(aes_key), modes.CBC(aes_iv)).decryptor()
    decrypted_pw = (decryptor.update(base64.b64decode(encoded_pw)) + decryptor.finalize()).rstrip(b"\x00").decode("utf-8")
    assert decrypted_pw == wifi_pw

    assert router_pw not in caplog.text
    assert wifi_pw not in caplog.text
    assert sess_token not in caplog.text


def _assert_confirmation_required(resp: httpx.Response | object) -> None:
    assert resp.status_code == 400
    err = ErrorResponse.model_validate(resp.json())
    assert err.error.code == "CONFIRMATION_REQUIRED"


def _assert_dry_run_ok(resp: httpx.Response | object) -> WriteResult:
    assert resp.status_code == 200, resp.text
    result = WriteResult.model_validate(resp.json())
    assert result.dry_run is True
    assert result.applied is False
    assert isinstance(result.before, dict)
    assert isinstance(result.after, dict)
    assert isinstance(result.target_payload, dict)
    return result


def _assert_confirm_applied(client: TestClient, resp: httpx.Response | object, *, expect_diff: bool = True) -> WriteResult:
    assert resp.status_code == 200, resp.text
    result = WriteResult.model_validate(resp.json())
    assert result.dry_run is False
    assert result.applied is True
    assert result.snapshot_id is not None

    diff_resp = client.get(f"/api/v1/snapshots/{result.snapshot_id}/diff")
    assert diff_resp.status_code == 200, diff_resp.text
    diff = SnapshotDiffResponse.model_validate(diff_resp.json())
    assert diff.snapshot_id == result.snapshot_id
    if expect_diff:
        assert len(diff.diff_lines) > 0
    return result


def test_all_guarded_write_rest_endpoints_mock_mode(
    mock_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise confirmation guard, dry-run, confirm+snapshot+diff, audit redaction, and Danger Zone 403."""
    import keyring

    monkeypatch.setattr(keyring, "set_password", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no keyring")))
    monkeypatch.setattr(keyring, "get_password", lambda *a, **kw: None)

    secret_wifi_pw = "synthetic-secret-wpa-key"
    app = create_app()
    with TestClient(app) as client:
        # 1. PATCH /api/v1/routers/router-1/wifi
        wifi_payload = {
            "band": "5GHz",
            "channel": "149",
            "channel_width_mhz": 80,
            "tx_power_percent": 75,
            "band_steering_enabled": True,
            "ssid_index": 2,
            "ssid": "ExampleNet_5G_Lab",
            "password": secret_wifi_pw,
        }
        _assert_confirmation_required(
            client.patch("/api/v1/routers/router-1/wifi", json={**wifi_payload, "dry_run": False, "confirm": False})
        )
        wifi_dry = _assert_dry_run_ok(
            client.patch("/api/v1/routers/router-1/wifi", json={**wifi_payload, "dry_run": True, "confirm": False})
        )
        assert wifi_dry.target_payload.get("password") == "[REDACTED]"
        wifi_applied = _assert_confirm_applied(
            client,
            client.patch("/api/v1/routers/router-1/wifi", json={**wifi_payload, "dry_run": False, "confirm": True}),
        )
        assert wifi_applied.target_payload.get("password") == "[REDACTED]"

        # 2. POST /api/v1/devices/{mac}/block & unblock (both-routers + single-router)
        target_mac = "AA:BB:CC:DD:EE:05"
        _assert_confirmation_required(
            client.post(f"/api/v1/devices/{target_mac}/block", json={"dry_run": False, "confirm": False})
        )
        block_dry = _assert_dry_run_ok(
            client.post(f"/api/v1/devices/{target_mac}/block", json={"dry_run": True, "confirm": False, "reason": "test"})
        )
        assert block_dry.router_id is None
        assert len(block_dry.per_router_results) == 2

        block_applied = _assert_confirm_applied(
            client,
            client.post(f"/api/v1/devices/{target_mac}/block", json={"dry_run": False, "confirm": True, "reason": "test"}),
        )
        assert len(block_applied.per_router_results) == 2
        assert all(item["applied"] is True for item in block_applied.per_router_results)

        # Single-router unblock on router-2 only
        _assert_confirmation_required(
            client.post(f"/api/v1/devices/{target_mac}/unblock", json={"router_id": "router-2", "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post(f"/api/v1/devices/{target_mac}/unblock", json={"router_id": "router-2", "dry_run": True, "confirm": False})
        )
        unblock_single = _assert_confirm_applied(
            client,
            client.post(f"/api/v1/devices/{target_mac}/unblock", json={"router_id": "router-2", "dry_run": False, "confirm": True}),
        )
        assert unblock_single.router_id == "router-2"
        assert len(unblock_single.per_router_results) == 1

        # 3. POST /api/v1/routers/router-1/dhcp/static
        static_payload = {"mac": "AA:BB:CC:DD:EE:09", "ip": "192.168.1.210", "hostname": "demo-nas", "action": "add"}
        _assert_confirmation_required(
            client.post("/api/v1/routers/router-1/dhcp/static", json={**static_payload, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post("/api/v1/routers/router-1/dhcp/static", json={**static_payload, "dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/router-1/dhcp/static", json={**static_payload, "dry_run": False, "confirm": True}),
        )

        # 4. POST /api/v1/routers/router-1/port-forwards
        pf_payload = {
            "name": "Demo-SSH",
            "protocol": "TCP",
            "external_port": 2222,
            "internal_ip": "192.168.1.210",
            "internal_port": 22,
            "enabled": True,
            "action": "add",
        }
        _assert_confirmation_required(
            client.post("/api/v1/routers/router-1/port-forwards", json={**pf_payload, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post("/api/v1/routers/router-1/port-forwards", json={**pf_payload, "dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/router-1/port-forwards", json={**pf_payload, "dry_run": False, "confirm": True}),
        )

        # 5. PUT /api/v1/routers/router-1/dmz
        dmz_payload = {"enabled": True, "internal_ip": "192.168.1.210"}
        _assert_confirmation_required(
            client.put("/api/v1/routers/router-1/dmz", json={**dmz_payload, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.put("/api/v1/routers/router-1/dmz", json={**dmz_payload, "dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.put("/api/v1/routers/router-1/dmz", json={**dmz_payload, "dry_run": False, "confirm": True}),
        )

        # 6. PUT /api/v1/routers/router-1/dns
        dns_payload = {"dns_servers": ["9.9.9.9", "1.1.1.1"], "domain_name": "lab.local"}
        _assert_confirmation_required(
            client.put("/api/v1/routers/router-1/dns", json={**dns_payload, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.put("/api/v1/routers/router-1/dns", json={**dns_payload, "dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.put("/api/v1/routers/router-1/dns", json={**dns_payload, "dry_run": False, "confirm": True}),
        )

        # 7. POST /api/v1/routers/router-1/parental-controls
        pc_payload = {
            "name": "Demo-Homework",
            "mac": "AA:BB:CC:DD:EE:04",
            "enabled": True,
            "schedule": "18:00-21:00",
            "days": ["Mon", "Wed"],
            "action": "add",
        }
        _assert_confirmation_required(
            client.post("/api/v1/routers/router-1/parental-controls", json={**pc_payload, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post("/api/v1/routers/router-1/parental-controls", json={**pc_payload, "dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/router-1/parental-controls", json={**pc_payload, "dry_run": False, "confirm": True}),
        )

        # 8. POST /api/v1/routers/router-1/reboot & POST /api/v1/routers/reboot-all
        _assert_confirmation_required(
            client.post("/api/v1/routers/router-1/reboot", json={"dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post("/api/v1/routers/router-1/reboot", json={"dry_run": True, "confirm": False})
        )
        _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/router-1/reboot", json={"dry_run": False, "confirm": True}),
            expect_diff=False,
        )

        _assert_confirmation_required(
            client.post("/api/v1/routers/reboot-all", json={"dry_run": False, "confirm": False})
        )
        reboot_all_dry = _assert_dry_run_ok(
            client.post("/api/v1/routers/reboot-all", json={"dry_run": True, "confirm": False})
        )
        assert len(reboot_all_dry.per_router_results) == 2
        reboot_all_ok = _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/reboot-all", json={"dry_run": False, "confirm": True}),
            expect_diff=False,
        )
        assert len(reboot_all_ok.per_router_results) == 2

        # 9. POST /api/v1/routers/router-1/backup + GET /api/v1/backups/{id}/download
        _assert_confirmation_required(
            client.post("/api/v1/routers/router-1/backup", json={"decrypt_xml": True, "dry_run": False, "confirm": False})
        )
        _assert_dry_run_ok(
            client.post("/api/v1/routers/router-1/backup", json={"decrypt_xml": True, "dry_run": True, "confirm": False})
        )
        backup_ok = _assert_confirm_applied(
            client,
            client.post("/api/v1/routers/router-1/backup", json={"decrypt_xml": True, "dry_run": False, "confirm": True}),
            expect_diff=False,
        )
        assert backup_ok.after["decrypted_xml_available"] is True
        assert backup_ok.after["xml_preview"]
        dl_resp = client.get(backup_ok.after["download_url"])
        assert dl_resp.status_code == 200
        assert len(dl_resp.content) > 0

        # 10. POST /api/v1/routers/router-1/danger-zone/wan -> 403 DANGER_ZONE_BLOCKED
        dz_resp = client.post(
            "/api/v1/routers/router-1/danger-zone/wan",
            json={"dry_run": False, "confirm": True},
        )
        assert dz_resp.status_code == 403
        dz_err = ErrorResponse.model_validate(dz_resp.json())
        assert dz_err.error.code == "DANGER_ZONE_BLOCKED"

    # Verify audit.jsonl statuses and zero leaked secrets
    raw_audit = (mock_env / "audit.jsonl").read_text(encoding="utf-8")
    assert secret_wifi_pw not in raw_audit
    entries = read_audit_entries(limit=200, data_dir=mock_env)
    statuses = {entry.status for entry in entries}
    assert {"dry_run", "ok", "denied"}.issubset(statuses)


async def test_all_16_fastmcp_tools_callable_and_audited(mock_env: Path) -> None:
    """Verify all 16 FastMCP tools (9 read/session + 7 guarded write) and actor='mcp' audit entries."""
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
        "update_wifi_config",
        "block_device",
        "unblock_device",
        "set_static_lease",
        "set_port_forward",
        "reboot_router",
        "backup_config",
    }
    assert len(tools) >= 29
    assert expected.issubset(names)

    mcp_server._shared_manager = None
    mcp_server._fallback_manager = None
    mcp_server._force_direct = True
    try:
        # 9 read/session tools
        assert len(await mcp_server.list_routers()) == 2
        assert (await mcp_server.get_router_status("router-1"))["model"] == "F6600P"
        assert (await mcp_server.list_connected_devices())["total"] >= 8
        assert (await mcp_server.get_wifi_config("router-1"))["router_id"] == "router-1"
        assert (await mcp_server.get_dhcp_leases("router-1"))["enabled"] is True
        assert (await mcp_server.get_pon_metrics("router-1"))["supported"] is True
        assert isinstance(await mcp_server.get_audit_log(limit=5), list)
        assert (await mcp_server.pause_polling())["paused"] is True
        assert (await mcp_server.resume_polling())["paused"] is False

        # 7 guarded write tools: dry_run=True and confirm=True
        for dry_res in [
            await mcp_server.update_wifi_config("router-1", band="5GHz", channel="153", dry_run=True),
            await mcp_server.block_device("AA:BB:CC:DD:EE:05", dry_run=True),
            await mcp_server.unblock_device("AA:BB:CC:DD:EE:05", dry_run=True),
            await mcp_server.set_static_lease("router-1", "AA:BB:CC:DD:EE:08", "192.168.1.220", dry_run=True),
            await mcp_server.set_port_forward("router-1", "Demo-HTTP", 8080, "192.168.1.220", 80, dry_run=True),
            await mcp_server.reboot_router("router-1", dry_run=True),
            await mcp_server.backup_config("router-1", decrypt_xml=True, dry_run=True),
        ]:
            parsed = WriteResult.model_validate(dry_res)
            assert parsed.dry_run is True
            assert parsed.applied is False

        for ok_res in [
            await mcp_server.update_wifi_config("router-1", band="5GHz", channel="153", dry_run=False, confirm=True),
            await mcp_server.block_device("AA:BB:CC:DD:EE:05", dry_run=False, confirm=True),
            await mcp_server.unblock_device("AA:BB:CC:DD:EE:05", dry_run=False, confirm=True),
            await mcp_server.set_static_lease("router-1", "AA:BB:CC:DD:EE:08", "192.168.1.220", dry_run=False, confirm=True),
            await mcp_server.set_port_forward("router-1", "Demo-HTTP", 8080, "192.168.1.220", 80, dry_run=False, confirm=True),
            await mcp_server.reboot_router("router-1", dry_run=False, confirm=True),
            await mcp_server.backup_config("router-1", decrypt_xml=True, dry_run=False, confirm=True),
        ]:
            parsed = WriteResult.model_validate(ok_res)
            assert parsed.dry_run is False
            assert parsed.applied is True
            assert parsed.snapshot_id is not None
    finally:
        if mcp_server._fallback_manager is not None:
            await mcp_server._fallback_manager.stop()
            mcp_server._fallback_manager = None
        mcp_server._force_direct = False

    mcp_entries = read_audit_entries(limit=100, actor="mcp", data_dir=mock_env)
    assert any(e.status == "dry_run" and e.actor == "mcp" for e in mcp_entries)
    assert any(e.status == "ok" and e.actor == "mcp" for e in mcp_entries)


def test_ztectl_cli_mock_dry_run_write_commands(mock_env: Path) -> None:
    """Verify `ztectl --mock --json --dry-run` for block, wifi-set, reboot, and backup."""
    runner = CliRunner()
    commands = [
        ["--mock", "--json", "--dry-run", "block", "AA:BB:CC:DD:EE:01", "--reason", "cli-test"],
        ["--mock", "--json", "--dry-run", "wifi-set", "router-1", "--band", "5GHz", "--channel", "149"],
        ["--mock", "--json", "--dry-run", "reboot", "router-1"],
        ["--mock", "--json", "--dry-run", "backup", "router-1", "--decrypt-xml"],
    ]
    for argv in commands:
        res = runner.invoke(cli_app, argv)
        assert res.exit_code == 0, f"{argv} failed: {res.output}"
        parsed = WriteResult.model_validate(json.loads(res.output))
        assert parsed.dry_run is True
        assert parsed.applied is False

    cli_entries = read_audit_entries(limit=50, actor="cli", data_dir=mock_env)
    assert len(cli_entries) >= 4
    assert all(entry.actor == "cli" and entry.status == "dry_run" for entry in cli_entries[:4])
