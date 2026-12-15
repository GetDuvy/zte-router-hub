"""Tests for ZTE Lua SHA256 authentication, asyncio.Lock serialization, lockout backoff, and pause logout."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from urllib.parse import parse_qs

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import httpx
import pytest
import respx

from app.errors import ErrorCode, ZteHubError
from app.zte.auth import compute_password_hash, decode_zte_value, detect_auth_mode, login
from app.zte.client import LiveZteClient
from app.zte.session import RouterSessionManager

_PRE_LOGIN_HTML = """
<html><body>
<input type="password" id="Frm_Password" name="Frm_Password" />
<script>var SHA256Password = sha256(Password + xmlObj);</script>
</body></html>
"""

_POST_LOGIN_HTML = """
<html><body>
<script>
function MenuTreeClass(menuTreeJSON) { this.menuTreeJSON = menuTreeJSON; }
MenuTreeClass.prototype.findMenu = function() { var menuTreeJSON = this.menuTreeJSON; };
var menuTreeJSON = [{"id":"status","name":"Status","page":"statusMgr"}];
var _sessionTmpToken = "tmp-session-token-999";
var curRight = "4";
var commConf = JSON.parse('{"getEncode":true,"setEncode":true,"IntegCheck":true}');
</script>
</body></html>
"""


def test_detect_auth_mode_common_lib() -> None:
    sha_js = """
    function doLogin(pwd, token) {
        return CryptoJS.SHA256(pwd + token).toString();
    }
    """
    rsa_js = """
    var encrypt = new JSEncrypt();
    encrypt.setPublicKey(pubKey);
    """
    assert detect_auth_mode(sha_js) == "sha256"
    assert detect_auth_mode(rsa_js) == "rsa"
    assert detect_auth_mode("console.log('other');") == "unknown"


def test_detect_auth_mode_minified_js_sha256_and_login_html() -> None:
    minified = 'var i=!h.JS_SHA256_NO_NODE_JS;var l=d();h.sha256=l.sha256;'
    inline_html = '<script>var SHA256Password = sha256(Password+xmlObj);</script>'
    assert detect_auth_mode(minified) == "sha256"
    assert detect_auth_mode(inline_html) == "sha256"


def test_compute_password_hash_matches_sha256_pw_plus_token() -> None:
    pw = "synthetic-demo-pw"
    token = "87654321"
    expected = hashlib.sha256((pw + token).encode("utf-8")).hexdigest()
    assert compute_password_hash(pw, token) == expected


def test_decode_zte_value_roundtrip() -> None:
    sess_token = "AbCdEfGh12345678"
    plaintext = "ExampleValue_5G"
    key = hashlib.sha256(sess_token.encode("utf-8")).digest()
    iv = hashlib.sha256(sess_token[::-1].encode("utf-8")).digest()[:16]
    raw = plaintext.encode("utf-8")
    pad_len = (16 - len(raw) % 16) % 16
    padded = raw + b"\x00" * pad_len
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    encoded = base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode("ascii")

    assert decode_zte_value(encoded, sess_token) == plaintext
    assert decode_zte_value("not-base64-@@@", sess_token) == "not-base64-@@@"


@respx.mock
async def test_login_sequence_headers_hash_and_no_secret_logs(caplog: pytest.LogCaptureFixture) -> None:
    base_url = "http://192.168.1.1"
    pw = "synthetic-test-password-999"
    nonce = "12345678"
    sess_token = "synthetic-sess-token-xyz"
    expected_hash = hashlib.sha256((pw + nonce).encode("utf-8")).hexdigest()

    root_calls = 0

    def _root_handler(request: httpx.Request) -> httpx.Response:
        nonlocal root_calls
        root_calls += 1
        if root_calls == 1:
            return httpx.Response(200, text=_PRE_LOGIN_HTML, headers={"Set-Cookie": "SID=abc; Path=/"})
        return httpx.Response(200, text=_POST_LOGIN_HTML)

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(side_effect=_root_handler)
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="var l=d();h.sha256=l.sha256;")
    )

    def _entry_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Requested-With") == "XMLHttpRequest"
        return httpx.Response(
            200,
            json={"sess_token": sess_token, "lockingTime": 0, "loginErrMsg": "", "promptMsg": ""},
        )

    def _token_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Requested-With") == "XMLHttpRequest"
        return httpx.Response(200, text=f"<ajax_response_xml_root>{nonce}</ajax_response_xml_root>")

    captured_form: dict[str, list[str]] = {}

    def _post_login_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Requested-With") == "XMLHttpRequest"
        captured_form.update(parse_qs(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"sess_token": "updated-tok", "lockingTime": 0, "loginErrMsg": "", "login_need_refresh": True},
        )

    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(side_effect=_entry_handler)
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(side_effect=_token_handler)
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(side_effect=_post_login_handler)

    with caplog.at_level(logging.DEBUG):
        async with httpx.AsyncClient(base_url=base_url) as client:
            result = await login(client, username="admin", password=pw, router_id="router-1")

    assert root_calls == 2
    assert result.auth_mode == "sha256"
    assert result.sess_token == "tmp-session-token-999"
    assert result.cur_right == "4"
    assert result.comm_conf.get("getEncode") is True
    assert result.menu_tree_json == [{"id": "status", "name": "Status", "page": "statusMgr"}]
    assert captured_form["action"] == ["login"]
    assert captured_form["Username"] == ["admin"]
    assert captured_form["Password"] == [expected_hash]
    assert captured_form["_sessionTOKEN"] == [sess_token]
    assert pw not in caplog.text
    assert sess_token not in caplog.text
    assert "tmp-session-token-999" not in caplog.text


@respx.mock
async def test_login_need_refresh_false_raises_auth_locked() -> None:
    base_url = "http://192.168.1.1"
    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(return_value=httpx.Response(200, text=_PRE_LOGIN_HTML))
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="h.sha256=l.sha256;")
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok", "lockingTime": 0, "loginErrMsg": ""})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>12345678</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok2", "lockingTime": 0, "loginErrMsg": "", "login_need_refresh": False})
    )

    async with httpx.AsyncClient(base_url=base_url) as client:
        with pytest.raises(ZteHubError) as exc_info:
            await login(client, username="admin", password="wrong-password", router_id="router-1")
    assert exc_info.value.code == ErrorCode.AUTH_LOCKED


@respx.mock
async def test_login_remaining_on_login_page_raises_auth_locked() -> None:
    base_url = "http://192.168.1.1"
    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(return_value=httpx.Response(200, text=_PRE_LOGIN_HTML))
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="h.sha256=l.sha256;")
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok", "lockingTime": 0, "loginErrMsg": ""})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>12345678</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok2", "lockingTime": 0, "loginErrMsg": "", "login_need_refresh": True})
    )

    async with httpx.AsyncClient(base_url=base_url) as client:
        with pytest.raises(ZteHubError) as exc_info:
            await login(client, username="admin", password="synthetic-password", router_id="router-1")
    assert exc_info.value.code == ErrorCode.AUTH_LOCKED


@respx.mock
async def test_rsa_common_lib_rejected_without_login_post() -> None:
    base_url = "http://192.168.1.1"
    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(return_value=httpx.Response(200, text="<html><body>login</body></html>"))
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="var j = new JSEncrypt(); j.setPublicKey(k);")
    )
    post_route = respx.post(f"{base_url}/").mock(return_value=httpx.Response(200, json={}))

    async with httpx.AsyncClient(base_url=base_url) as client:
        with pytest.raises(ZteHubError) as exc_info:
            await login(client, username="admin", password="synthetic-pw", router_id="router-1")

    assert exc_info.value.code == ErrorCode.UNSUPPORTED_TAG
    assert post_route.call_count == 0


async def test_session_manager_serializes_concurrent_calls_via_lock() -> None:
    mgr = RouterSessionManager(router_id="router-1")
    login_calls = 0
    active_inside = 0
    max_concurrent = 0

    async def _login() -> None:
        nonlocal login_calls
        login_calls += 1
        await asyncio.sleep(0.02)

    async def _action(val: int) -> int:
        nonlocal active_inside, max_concurrent
        active_inside += 1
        max_concurrent = max(max_concurrent, active_inside)
        await asyncio.sleep(0.02)
        active_inside -= 1
        return val

    results = await asyncio.gather(
        mgr.run_authenticated(_login, lambda: _action(1)),
        mgr.run_authenticated(_login, lambda: _action(2)),
        mgr.run_authenticated(_login, lambda: _action(3)),
    )
    assert results == [1, 2, 3]
    assert max_concurrent == 1
    assert login_calls == 1


@respx.mock
async def test_locking_time_halts_immediately_and_enforces_backoff() -> None:
    base_url = "http://192.168.1.1"
    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(return_value=httpx.Response(200, text=_PRE_LOGIN_HTML))
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="CryptoJS.SHA256(a+b)")
    )
    entry_route = respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(
            200,
            json={"sess_token": "", "lockingTime": 180, "loginErrMsg": "Locked for 180s"},
        )
    )

    mgr = RouterSessionManager(router_id="router-1", base_backoff_seconds=30, max_backoff_seconds=900)
    client = LiveZteClient(
        router_id="router-1",
        router_name="Primary ONT",
        model="F6600P",
        base_url=base_url,
        username="admin",
        password="synthetic-password",
        session_manager=mgr,
    )

    try:
        with pytest.raises(ZteHubError) as first_exc:
            await client.get_status()
        assert first_exc.value.code == ErrorCode.AUTH_LOCKED
        assert first_exc.value.retry_after_seconds == 180
        assert entry_route.call_count == 1

        state = await client.get_session_state()
        assert state.state == "locked"
        assert state.consecutive_failures == 1
        assert state.backoff_seconds == 180

        # Second call during backoff MUST NOT hit the router at all (zero lockout loops!)
        with pytest.raises(ZteHubError) as second_exc:
            await client.get_status()
        assert second_exc.value.code == ErrorCode.AUTH_LOCKED
        assert entry_route.call_count == 1
    finally:
        await client.close()


@respx.mock
async def test_pause_polling_triggers_clean_logout_and_blocks_calls() -> None:
    base_url = "http://192.168.1.1"
    root_calls = 0

    def _root_handler(request: httpx.Request) -> httpx.Response:
        nonlocal root_calls
        root_calls += 1
        return httpx.Response(200, text=_PRE_LOGIN_HTML if root_calls == 1 else _POST_LOGIN_HTML)

    respx.get(url__regex=r"^http://192\.168\.1\.1/$").mock(side_effect=_root_handler)
    respx.get(f"{base_url}/jquery/common_lib.js").mock(
        return_value=httpx.Response(200, text="CryptoJS.SHA256(a+b)")
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok-1", "lockingTime": 0, "loginErrMsg": ""})
    )
    respx.get(f"{base_url}/", params={"_type": "loginData", "_tag": "login_token"}).mock(
        return_value=httpx.Response(200, text="<ajax_response_xml_root>11223344</ajax_response_xml_root>")
    )
    respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "login_entry"}).mock(
        return_value=httpx.Response(200, json={"sess_token": "tok-2", "lockingTime": 0, "loginErrMsg": "", "login_need_refresh": True})
    )
    respx.get(f"{base_url}/", params={"_type": "menuView"}).mock(
        return_value=httpx.Response(200, text="<div>view</div>")
    )
    respx.get(f"{base_url}/", params={"_type": "menuData", "_tag": "devmgr_statusmgr_lua.lua"}).mock(
        return_value=httpx.Response(
            200,
            text="""<?xml version="1.0"?>
            <ajax_response_xml_root>
              <IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID>
              <OBJ_DEVINFO_ID><Instance><ParaName>ModelName</ParaName><ParaValue>F6600P</ParaValue></Instance></OBJ_DEVINFO_ID>
              <OBJ_CPUMEMUSAGE_ID><Instance><ParaName>CpuUsage1</ParaName><ParaValue>4</ParaValue><ParaName>CpuUsage2</ParaName><ParaValue>8</ParaValue><ParaName>MemUsage</ParaName><ParaValue>42</ParaValue></Instance></OBJ_CPUMEMUSAGE_ID>
              <OBJ_POWERONTIME_ID><Instance><ParaName>PowerOnTime</ParaName><ParaValue>12345</ParaValue></Instance></OBJ_POWERONTIME_ID>
            </ajax_response_xml_root>""",
        )
    )
    respx.get(f"{base_url}/", params={"_type": "menuData"}).mock(
        return_value=httpx.Response(
            200,
            text="<ajax_response_xml_root><IF_ERRORSTR>SUCC</IF_ERRORSTR><IF_ERRORID>0</IF_ERRORID></ajax_response_xml_root>",
        )
    )

    logout_form: dict[str, list[str]] = {}

    def _logout_handler(request: httpx.Request) -> httpx.Response:
        logout_form.update(parse_qs(request.content.decode("utf-8")))
        return httpx.Response(200, json={"need_refresh": True})

    logout_route = respx.post(f"{base_url}/", params={"_type": "loginData", "_tag": "logout_entry"}).mock(
        side_effect=_logout_handler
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
        status = await client.get_status()
        assert status["online"] is True

        paused_state = await client.pause()
        assert paused_state.paused is True
        assert paused_state.state == "paused"
        assert logout_route.call_count == 1
        assert logout_form["IF_LogOff"] == ["1"]
        assert logout_form["_sessionTOKEN"] == ["tmp-session-token-999"]

        with pytest.raises(ZteHubError) as paused_exc:
            await client.get_status()
        assert paused_exc.value.code == ErrorCode.POLLING_PAUSED

        resumed_state = await client.resume()
        assert resumed_state.paused is False
        assert resumed_state.state == "idle"
    finally:
        await client.close()
