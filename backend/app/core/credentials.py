"""Credential storage (keyring + encrypted local fallback) and secret redaction."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import keyring
from cryptography.fernet import Fernet

from app.config import get_data_dir, load_dotenv_file

KEYRING_SERVICE = "zte-router-hub"

_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pass",
        "pwd",
        "token",
        "sess_token",
        "_sessiontoken",
        "secret",
        "wifi_qr_payload",
        "authorization",
        "cookie",
        "set-cookie",
        "psk",
        "keypassphrase",
        "wepkey",
    }
)
_SAFE_METADATA_KEYS = frozenset(
    {
        "password_masked",
        "password_available",
        "has_credentials",
    }
)
_SENSITIVE_SUFFIXES = ("_password", "_passwd", "_token", "_secret")


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in _SAFE_METADATA_KEYS:
        return False
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    return any(lowered.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES)


def redact_secrets(obj: Any) -> Any:
    """Recursively scrub password, token, secret, and Wi-Fi QR payload values."""
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for key, value in obj.items():
            key_str = str(key)
            if _is_sensitive_key(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_secrets(value)
        return sanitized
    if isinstance(obj, list):
        return [redact_secrets(item) for item in obj]
    if isinstance(obj, tuple):
        return [redact_secrets(item) for item in obj]
    return obj


def _env_var_names(router_id: str) -> tuple[str, str]:
    normalized = router_id.upper().replace("-", "_")
    return f"ZTE_PASSWORD_{normalized}", f"ZTE_{normalized}_PASSWORD"


def _fallback_paths(data_dir: Path | None = None) -> tuple[Path, Path]:
    base = get_data_dir(data_dir)
    return base / "secrets.enc", base / ".secret.key"


def _load_or_create_fernet(key_path: Path) -> Fernet:
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if key_path.exists():
        raw_key = key_path.read_bytes().strip()
    else:
        raw_key = Fernet.generate_key()
        key_path.write_bytes(raw_key)
    return Fernet(raw_key)


def _read_fallback_store(data_dir: Path | None = None) -> dict[str, str]:
    enc_path, key_path = _fallback_paths(data_dir)
    if not enc_path.exists() or not key_path.exists():
        return {}
    fernet = _load_or_create_fernet(key_path)
    decrypted = fernet.decrypt(enc_path.read_bytes())
    loaded = json.loads(decrypted.decode("utf-8"))
    if isinstance(loaded, dict):
        return {str(k): str(v) for k, v in loaded.items()}
    return {}


def _write_fallback_store(store: dict[str, str], data_dir: Path | None = None) -> None:
    enc_path, key_path = _fallback_paths(data_dir)
    enc_path.parent.mkdir(parents=True, exist_ok=True)
    fernet = _load_or_create_fernet(key_path)
    encrypted = fernet.encrypt(json.dumps(store).encode("utf-8"))
    enc_path.write_bytes(encrypted)


def get_credential(router_id: str, data_dir: Path | None = None) -> tuple[str | None, str | None]:
    """Return (password, backend) from env override, keyring, or Fernet fallback."""
    load_dotenv_file()
    for env_key in _env_var_names(router_id):
        env_pw = os.environ.get(env_key)
        if env_pw:
            return env_pw, "env"

    try:
        kr_pw = keyring.get_password(KEYRING_SERVICE, router_id)
        if kr_pw:
            return kr_pw, "keyring"
    except Exception:
        pass

    try:
        store = _read_fallback_store(data_dir)
        if router_id in store and store[router_id]:
            return store[router_id], "fernet_file"
    except Exception:
        pass

    return None, None


def get_password(router_id: str, data_dir: Path | None = None) -> str | None:
    """Return stored password for router_id, or None if unavailable."""
    password, _ = get_credential(router_id, data_dir=data_dir)
    return password


def set_password(router_id: str, password: str, data_dir: Path | None = None) -> str:
    """Store router password in keyring, falling back to Fernet-encrypted local file."""
    try:
        keyring.set_password(KEYRING_SERVICE, router_id, password)
        return "keyring"
    except Exception:
        store = _read_fallback_store(data_dir)
        store[router_id] = password
        _write_fallback_store(store, data_dir=data_dir)
        return "fernet_file"


def has_credentials(router_id: str, data_dir: Path | None = None) -> bool:
    """Check whether a password is configured for router_id without returning it."""
    password, _ = get_credential(router_id, data_dir=data_dir)
    return bool(password)


def delete_password(router_id: str, data_dir: Path | None = None) -> None:
    """Remove stored credentials from keyring and encrypted fallback if present."""
    try:
        keyring.delete_password(KEYRING_SERVICE, router_id)
    except Exception:
        pass

    try:
        store = _read_fallback_store(data_dir)
        if router_id in store:
            del store[router_id]
            _write_fallback_store(store, data_dir=data_dir)
    except Exception:
        pass
