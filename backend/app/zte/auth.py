"""ZTE Lua WebUI authentication protocol (SHA256 + login_token + sess_token)."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
import httpx

from app.errors import ErrorCode, ZteHubError
from app.zte.xml_parser import ZteXmlParseError, parse_login_token

logger = logging.getLogger(__name__)

AuthMode = Literal["sha256", "rsa", "unknown"]

_SHA256_PATTERNS = (
    re.compile(r"cryptojs\.sha256", re.IGNORECASE),
    re.compile(r"\bhex_sha256\s*\(", re.IGNORECASE),
    re.compile(r"JS_SHA256_NO_NODE_JS"),
    re.compile(r"\.sha256\s*="),
    re.compile(r"\bsha256\s*\(\s*Password\s*\+", re.IGNORECASE),
    re.compile(r"\bsha256\s*\([^)]*(?:password|pass|pwd)[^)]*\+[^)]*token", re.IGNORECASE),
    re.compile(r"\bsha256\s*\(", re.IGNORECASE),
)

_RSA_PATTERNS = (
    re.compile(r"\bJSEncrypt\b", re.IGNORECASE),
    re.compile(r"\bsetPublicKey\s*\(", re.IGNORECASE),
    re.compile(r"\bRSAKey\b", re.IGNORECASE),
)

_SESSION_CONFLICT_KEYWORDS = (
    "already logged",
    "another user",
    "session conflict",
    "session is occupied",
    "max user",
    "logged in",
)

_SESSION_TMP_TOKEN_RE = re.compile(r"""(?:var\s+)?_sessionTmpToken\s*=\s*(["'])(.*?)\1""")
_CUR_RIGHT_RE = re.compile(r'var\s+curRight\s*=\s*"([^"]*)"')
_MENU_TREE_RE = re.compile(r"(?:var\s+)?menuTreeJSON\s*=\s*(?=\[)")
_COMM_CONF_RE = re.compile(r"commConf\s*=\s*JSON\.parse\(\s*'([^']*)'\s*\)")
_ASY_ENCODE_START_RE = re.compile(r"function\s+asyEncode\s*\([^)]*\)\s*\{")
_PEM_PUBLIC_KEY_RE = re.compile(
    r"-----BEGIN PUBLIC KEY-----.*?-----END PUBLIC KEY-----",
    re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class LoginResult:
    """Result of a successful ZTE WebUI authentication handshake."""

    sess_token: str
    auth_mode: AuthMode
    username: str
    menu_tree_json: list[dict[str, Any]] = field(default_factory=list)
    cur_right: str | None = None
    comm_conf: dict[str, Any] = field(default_factory=dict)
    rsa_public_key_pem: str | None = None


def detect_auth_mode(common_lib_js: str) -> AuthMode:
    """Inspect /jquery/common_lib.js or login HTML text to detect SHA256 vs RSA mode."""
    if not common_lib_js:
        return "unknown"
    for pattern in _SHA256_PATTERNS:
        if pattern.search(common_lib_js):
            return "sha256"
    for pattern in _RSA_PATTERNS:
        if pattern.search(common_lib_js):
            return "rsa"
    return "unknown"


def _extract_asy_encode_pem(html: str) -> str | None:
    """Extract the RSA public key PEM dynamically from JS `function asyEncode(srcStr)`."""
    if not html:
        return None
    start_match = _ASY_ENCODE_START_RE.search(html)
    if not start_match:
        return None

    # Walk braces to isolate the full asyEncode function body even if it contains nested blocks.
    idx = start_match.end()
    depth = 1
    while idx < len(html) and depth > 0:
        ch = html[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1

    body = html[start_match.end() : idx]
    pem_match = _PEM_PUBLIC_KEY_RE.search(body)
    if not pem_match:
        return None

    raw_pem = pem_match.group(0)
    # Collapse JS string concatenation like "...\n" + "..."
    cleaned = re.sub(r"""["']\s*\+\s*["']""", "", raw_pem)
    cleaned = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\r", "").replace("\r\n", "\n")
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return None
    return "\n".join(lines) + "\n"


_JS_ESCAPE_RE = re.compile(r"""\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|(["'\\]))""")


def unescape_js_string(raw: str) -> str:
    """Decode JS string escapes such as \\x70 or \\u0070 without mangling UTF-8."""
    if not raw or "\\" not in raw:
        return raw

    def _replace(match: re.Match[str]) -> str:
        hex2, hex4, lit = match.group(1), match.group(2), match.group(3)
        if hex2 is not None:
            return chr(int(hex2, 16))
        if hex4 is not None:
            return chr(int(hex4, 16))
        return lit or match.group(0)

    return _JS_ESCAPE_RE.sub(_replace, raw)


def extract_session_tmp_token(html: str) -> str:
    """Extract and JS-unescape `_sessionTmpToken` from ZTE shell or menuView HTML."""
    if not html:
        return ""
    tok_match = _SESSION_TMP_TOKEN_RE.search(html)
    if not tok_match:
        return ""
    return unescape_js_string(tok_match.group(2)).strip()


def parse_shell_metadata(html: str) -> dict[str, Any]:
    """Extract _sessionTmpToken, menuTreeJSON, curRight, commConf, and RSA PEM from ZTE shell HTML."""
    session_tmp_token = extract_session_tmp_token(html)

    cur_right: str | None = None
    right_match = _CUR_RIGHT_RE.search(html)
    if right_match:
        cur_right = right_match.group(1).strip()

    menu_tree_json: list[dict[str, Any]] = []
    menu_match = _MENU_TREE_RE.search(html)
    if menu_match:
        try:
            parsed_menu, _ = json.JSONDecoder().raw_decode(html, menu_match.end())
            if isinstance(parsed_menu, list):
                menu_tree_json = [item for item in parsed_menu if isinstance(item, dict)]
        except (ValueError, json.JSONDecodeError):
            pass

    comm_conf: dict[str, Any] = {}
    conf_match = _COMM_CONF_RE.search(html)
    if conf_match:
        try:
            parsed_conf = json.loads(conf_match.group(1))
            if isinstance(parsed_conf, dict):
                comm_conf = parsed_conf
        except (ValueError, json.JSONDecodeError):
            pass

    rsa_public_key_pem = _extract_asy_encode_pem(html)
    is_login_page = ('id="Frm_Password"' in html) or ("id='Frm_Password'" in html)
    return {
        "session_tmp_token": session_tmp_token,
        "menu_tree_json": menu_tree_json,
        "cur_right": cur_right,
        "comm_conf": comm_conf,
        "rsa_public_key_pem": rsa_public_key_pem,
        "is_login_page": is_login_page,
    }


def encode_zte_value(plaintext: str, key: str, iv: str) -> str:
    """Encode a ZTE parameter value using AES-256-CBC ZeroPadding + base64 (inverse of decode_zte_value)."""
    if not plaintext or not key:
        return plaintext
    key_bytes = hashlib.sha256(key.encode("utf-8")).digest()
    iv_bytes = hashlib.sha256(iv.encode("utf-8")).digest()[:16]
    raw = plaintext.encode("utf-8")
    pad_len = (16 - (len(raw) % 16)) % 16
    padded = raw + (b"\x00" * pad_len)
    encryptor = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(ciphertext).decode("ascii")


def rsa_encrypt_pkcs1v15(plaintext: str, public_key_pem: str) -> str:
    """Encrypt plaintext with an RSA public key PEM using PKCS1v15 padding, returning base64."""
    public_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    if not isinstance(public_key, RSAPublicKey):
        raise ValueError("Provided PEM is not an RSA public key")
    ciphertext = public_key.encrypt(plaintext.encode("utf-8"), asym_padding.PKCS1v15())
    return base64.b64encode(ciphertext).decode("ascii")


def encode_zte_key_iv(key: str, iv: str, public_key_pem: str) -> str:
    """Encrypt ZTE per-POST AES key and IV (`key + '+' + iv`) with router RSA public key."""
    return rsa_encrypt_pkcs1v15(f"{key}+{iv}", public_key_pem)


def build_integrity_check_header(post_body: str, rsa_public_key_pem: str) -> str:
    """Build ZTE `Check` HTTP header by RSA-PKCS1v15 encrypting SHA256(post_body).hexdigest()."""
    digest_hex = hashlib.sha256(post_body.encode("utf-8")).hexdigest()
    return rsa_encrypt_pkcs1v15(digest_hex, rsa_public_key_pem)


def is_valid_ipv4(value: str | None) -> bool:
    """Return True if value is a valid dotted-quad IPv4 address."""
    if not value:
        return False
    try:
        ipaddress.IPv4Address(value.strip())
        return True
    except ValueError:
        return False


def looks_like_base64_ciphertext(value: str | None) -> bool:
    """Return True if value looks like AES-CBC Base64 ciphertext rather than plaintext."""
    if not value:
        return False
    text = value.strip()
    if len(text) < 16 or is_valid_ipv4(text) or "," in text:
        return False
    try:
        raw = base64.b64decode(text, validate=True)
    except Exception:
        return False
    return bool(raw) and (len(raw) % 16 == 0)


def try_decode_zte_value(encoded: str, sess_token: str) -> tuple[str, bool]:
    """Decode ZTE AES-256-CBC ZeroPadding value and report (value, decoded_ok)."""
    if not encoded:
        return encoded, True
    if not sess_token:
        return encoded, False
    try:
        raw = base64.b64decode(encoded.strip(), validate=True)
        if not raw or len(raw) % 16 != 0:
            return encoded, False
        key = hashlib.sha256(sess_token.encode("utf-8")).digest()
        iv = hashlib.sha256(sess_token[::-1].encode("utf-8")).digest()[:16]
        decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        plaintext = decryptor.update(raw) + decryptor.finalize()
        decoded = plaintext.rstrip(b"\x00").decode("utf-8")
        if not decoded or decoded == "failed" or not decoded.isprintable():
            return encoded, False
        return decoded, True
    except Exception:
        return encoded, False


def decode_zte_value(encoded: str, sess_token: str) -> str:
    """Decode ZTE AES-256-CBC ZeroPadding parameter value when getEncode is active."""
    decoded, ok = try_decode_zte_value(encoded, sess_token)
    return decoded if ok else encoded


def compute_password_hash(password: str, login_token: str) -> str:
    """Compute SHA256(password + login_token) hex digest required by ZTE Lua login."""
    digest = hashlib.sha256((password + login_token).encode("utf-8")).hexdigest()
    return digest


def _safe_json(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            return payload
    except ValueError:
        pass
    return {}


def _check_login_json_errors(data: dict[str, Any], router_id: str | None) -> None:
    locking_raw = data.get("lockingTime", 0)
    try:
        locking_time = int(locking_raw or 0)
    except (TypeError, ValueError):
        locking_time = 0

    err_msg = str(data.get("loginErrMsg") or "").strip()
    prompt_msg = str(data.get("promptMsg") or "").strip()
    login_need_refresh = bool(data.get("login_need_refresh"))

    if locking_time > 0:
        raise ZteHubError(
            code=ErrorCode.AUTH_LOCKED,
            message=err_msg or prompt_msg or f"Router authentication locked for {locking_time} seconds",
            status_code=423,
            router_id=router_id,
            retry_after_seconds=locking_time,
            details={"lockingTime": locking_time},
        )

    combined_msg = err_msg or (prompt_msg if not login_need_refresh else "")
    if combined_msg:
        lowered = combined_msg.lower()
        if any(keyword in lowered for keyword in _SESSION_CONFLICT_KEYWORDS):
            raise ZteHubError(
                code=ErrorCode.SESSION_CONFLICT,
                message=combined_msg,
                status_code=409,
                router_id=router_id,
            )
        raise ZteHubError(
            code=ErrorCode.AUTH_LOCKED,
            message=combined_msg,
            status_code=423,
            router_id=router_id,
        )


async def inspect_common_lib(
    client: httpx.AsyncClient,
    router_id: str | None = None,
) -> AuthMode:
    """Fetch /jquery/common_lib.js and detect router login hash/encryption mode."""
    try:
        resp = await client.get("/jquery/common_lib.js")
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Failed to reach router while inspecting /jquery/common_lib.js: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if resp.status_code >= 400:
        return "unknown"
    return detect_auth_mode(resp.text)


async def login(
    client: httpx.AsyncClient,
    username: str,
    password: str,
    router_id: str | None = None,
    check_common_lib: bool = True,
) -> LoginResult:
    """Execute the single-attempt ZTE Lua login sequence without retrying on error."""
    # Step A: Bootstrap SID & _TESTCOOKIESUPPORT cookies from GET /
    try:
        landing_resp = await client.get("/")
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router unreachable during cookie bootstrap GET /: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if landing_resp.status_code >= 500:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router returned HTTP {landing_resp.status_code} on GET /",
            status_code=503,
            router_id=router_id,
        )

    landing_mode = detect_auth_mode(landing_resp.text)
    auth_mode: AuthMode = "sha256" if landing_mode == "sha256" else "sha256"

    # Step B: Inspect /jquery/common_lib.js if requested
    if check_common_lib:
        lib_mode = await inspect_common_lib(client, router_id=router_id)
        if landing_mode == "sha256" or lib_mode == "sha256":
            auth_mode = "sha256"
        elif lib_mode == "rsa" or landing_mode == "rsa":
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message="Router uses RSA/JSEncrypt login mode which is not supported by this client",
                status_code=501,
                router_id=router_id,
                details={"auth_mode": "rsa"},
            )

    headers = {"X-Requested-With": "XMLHttpRequest"}

    # Step C: Fetch login_entry for sess_token and lockout state
    try:
        entry_resp = await client.get(
            "/",
            params={"_type": "loginData", "_tag": "login_entry"},
            headers=headers,
        )
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router unreachable during login_entry check: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if entry_resp.status_code >= 500:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router returned HTTP {entry_resp.status_code} on login_entry",
            status_code=503,
            router_id=router_id,
        )

    entry_data = _safe_json(entry_resp)
    _check_login_json_errors(entry_data, router_id=router_id)
    sess_token = str(entry_data.get("sess_token") or entry_data.get("sessToken") or "").strip()

    # Step D: Fetch 8-digit login_token nonce
    try:
        token_resp = await client.get(
            "/",
            params={"_type": "loginData", "_tag": "login_token"},
            headers=headers,
        )
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router unreachable during login_token fetch: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if token_resp.status_code >= 500:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router returned HTTP {token_resp.status_code} on login_token",
            status_code=503,
            router_id=router_id,
        )

    try:
        nonce = parse_login_token(token_resp.text)
    except ZteXmlParseError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Invalid login_token XML from router: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    # Step E: Submit hashed credentials
    hashed_pw = compute_password_hash(password, nonce)
    form_payload = {
        "action": "login",
        "Username": username,
        "Password": hashed_pw,
        "_sessionTOKEN": sess_token,
    }

    try:
        post_resp = await client.post(
            "/",
            params={"_type": "loginData", "_tag": "login_entry"},
            data=form_payload,
            headers=headers,
        )
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router unreachable during login POST: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if post_resp.status_code >= 500:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router returned HTTP {post_resp.status_code} on login POST",
            status_code=503,
            router_id=router_id,
        )

    post_data = _safe_json(post_resp)
    if post_data:
        _check_login_json_errors(post_data, router_id=router_id)
        if "login_need_refresh" in post_data and not post_data.get("login_need_refresh"):
            raise ZteHubError(
                code=ErrorCode.AUTH_LOCKED,
                message="Router rejected login (login_need_refresh was false).",
                status_code=423,
                router_id=router_id,
            )
        updated_token = str(post_data.get("sess_token") or post_data.get("sessToken") or "").strip()
        if updated_token:
            sess_token = updated_token

    # Step F: Post-login shell refresh (GET /) to activate session & retrieve _sessionTmpToken + menuTreeJSON
    try:
        shell_resp = await client.get("/")
    except httpx.RequestError as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router unreachable during post-login shell refresh: {exc}",
            status_code=503,
            router_id=router_id,
        ) from exc

    if shell_resp.status_code >= 500:
        raise ZteHubError(
            code=ErrorCode.ROUTER_UNREACHABLE,
            message=f"Router returned HTTP {shell_resp.status_code} on post-login GET /",
            status_code=503,
            router_id=router_id,
        )

    meta = parse_shell_metadata(shell_resp.text)
    if meta["is_login_page"] and not meta["session_tmp_token"]:
        raise ZteHubError(
            code=ErrorCode.AUTH_LOCKED,
            message="Router remained on login page after login POST; verify username/password or close other web sessions.",
            status_code=423,
            router_id=router_id,
        )

    if meta["session_tmp_token"]:
        sess_token = meta["session_tmp_token"]

    rsa_pem = meta["rsa_public_key_pem"] or _extract_asy_encode_pem(landing_resp.text)

    logger.info("Authenticated ZTE WebUI session for router=%s user=%s mode=%s", router_id or "-", username, auth_mode)
    return LoginResult(
        sess_token=sess_token,
        auth_mode=auth_mode,
        username=username,
        menu_tree_json=meta["menu_tree_json"],
        cur_right=meta["cur_right"],
        comm_conf=meta["comm_conf"],
        rsa_public_key_pem=rsa_pem,
    )


async def logout(
    client: httpx.AsyncClient,
    sess_token: str | None = None,
    router_id: str | None = None,
) -> None:
    """Cleanly log out of the ZTE WebUI session without ever logging secrets."""
    headers = {"X-Requested-With": "XMLHttpRequest"}
    data: dict[str, str] = {"IF_LogOff": "1"}
    if sess_token:
        data["_sessionTOKEN"] = sess_token

    try:
        await client.post(
            "/",
            params={"_type": "loginData", "_tag": "logout_entry"},
            data=data,
            headers=headers,
        )
        logger.info("Logged out ZTE WebUI session for router=%s", router_id or "-")
    except httpx.RequestError as exc:
        logger.debug("Ignoring transport error during logout for router=%s: %s", router_id or "-", exc)
