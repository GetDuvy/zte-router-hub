"""Tests for Danger Zone guardrails, secret redaction, audit.jsonl, and anti-PII hygiene."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.config import HubConfig, SafetyConfig, load_config, save_router_update
from app.core.audit import read_audit_entries, write_audit_entry
from app.core.credentials import get_credential, redact_secrets, set_password
from app.core.safety import DANGER_ZONE_MODULES, check_write_guard, is_danger_zone_module
from app.core.snapshots import list_snapshots, save_snapshot
from app.errors import ErrorCode, ZteHubError
from app.schemas.common import ErrorResponse
from app.schemas.router import RouterConfigUpdate


def test_danger_zone_modules_blocked_by_default(isolated_data_dir: Path) -> None:
    cfg = HubConfig(data_dir=isolated_data_dir, safety=SafetyConfig(allow_danger_zone_writes=False))
    for module in sorted(DANGER_ZONE_MODULES):
        assert is_danger_zone_module(module)
        with pytest.raises(ZteHubError) as exc_info:
            check_write_guard(module, dry_run=False, confirm=True, config=cfg, router_id="router-1")
        err = exc_info.value
        assert err.code == ErrorCode.DANGER_ZONE_BLOCKED
        assert err.status_code == 403
        envelope = ErrorResponse.model_validate(err.to_error_response())
        assert envelope.error.code == "DANGER_ZONE_BLOCKED"
        assert envelope.error.router_id == "router-1"


def test_confirmation_required_for_non_danger_zone_writes(isolated_data_dir: Path) -> None:
    cfg = HubConfig(data_dir=isolated_data_dir, safety=SafetyConfig(require_confirm_for_writes=True))
    with pytest.raises(ZteHubError) as exc_info:
        check_write_guard("wifi", dry_run=False, confirm=False, config=cfg, router_id="router-1")
    err = exc_info.value
    assert err.code == ErrorCode.CONFIRMATION_REQUIRED
    assert err.status_code == 400
    envelope = ErrorResponse.model_validate(err.to_error_response())
    assert envelope.error.code == "CONFIRMATION_REQUIRED"

    # dry_run=True or confirm=True should pass for non-danger-zone modules
    check_write_guard("wifi", dry_run=True, confirm=False, config=cfg, router_id="router-1")
    check_write_guard("wifi", dry_run=False, confirm=True, config=cfg, router_id="router-1")


def test_danger_zone_unlocked_only_when_explicitly_enabled(isolated_data_dir: Path) -> None:
    cfg = HubConfig(data_dir=isolated_data_dir, safety=SafetyConfig(allow_danger_zone_writes=True))
    check_write_guard("wan", dry_run=False, confirm=True, config=cfg, router_id="router-1")


def test_save_router_update_preserves_danger_zone_false(isolated_data_dir: Path) -> None:
    config_file = isolated_data_dir / "config.yaml"
    config_file.write_text(
        """
server:
  host: 127.0.0.1
  port: 8000
  poll_interval_seconds: 10
  mock_mode: true
safety:
  allow_danger_zone_writes: false
  require_confirm_for_writes: true
routers:
  - id: router-1
    name: Primary ONT
    model: F6600P
    role: primary_ont
    base_url: http://192.168.1.1
    username: admin
    enabled: true
""".strip(),
        encoding="utf-8",
    )
    updated = save_router_update(
        "router-1",
        RouterConfigUpdate(name="Primary ONT Updated", base_url="http://192.168.1.1/"),
        data_dir=isolated_data_dir,
    )
    assert updated.name == "Primary ONT Updated"
    assert updated.base_url == "http://192.168.1.1"
    reloaded = load_config(isolated_data_dir)
    assert reloaded.safety.allow_danger_zone_writes is False
    assert reloaded.safety.require_confirm_for_writes is True


def test_redact_secrets_and_audit_jsonl(isolated_data_dir: Path) -> None:
    secret_pw = "synthetic-demo-secret-123"
    secret_token = "synthetic-sess-token-abc"
    secret_qr = "WIFI:T:WPA;S:ExampleNet_5G;P:synthetic-wifi-pass;;"

    redacted = redact_secrets(
        {
            "ssid": "ExampleNet_5G",
            "password": secret_pw,
            "nested": {
                "sess_token": secret_token,
                "_sessionTOKEN": "tok-xyz",
                "wifi_qr_payload": secret_qr,
                "password_masked": "••••••••",
                "password_available": True,
            },
            "items": [{"passwd": "abc"}, {"label": "ok"}],
        }
    )
    assert redacted["password"] == "[REDACTED]"
    assert redacted["nested"]["sess_token"] == "[REDACTED]"
    assert redacted["nested"]["_sessionTOKEN"] == "[REDACTED]"
    assert redacted["nested"]["wifi_qr_payload"] == "[REDACTED]"
    assert redacted["nested"]["password_masked"] == "••••••••"
    assert redacted["nested"]["password_available"] is True
    assert redacted["items"][0]["passwd"] == "[REDACTED]"

    entry = write_audit_entry(
        actor="ui",
        router_id="router-1",
        action="wifi.update_test",
        status="ok",
        before={"password": secret_pw, "ssid": "ExampleNet_5G"},
        after={"sess_token": secret_token, "wifi_qr_payload": secret_qr},
        data_dir=isolated_data_dir,
    )
    assert entry.before is not None and entry.before["password"] == "[REDACTED]"
    raw_audit = (isolated_data_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert secret_pw not in raw_audit
    assert secret_token not in raw_audit
    assert secret_qr not in raw_audit

    entries = read_audit_entries(limit=10, router_id="router-1", actor="ui", data_dir=isolated_data_dir)
    assert len(entries) == 1
    assert entries[0].id == entry.id


def test_snapshots_redact_secrets_and_list_newest_first(isolated_data_dir: Path) -> None:
    snap = save_snapshot(
        router_id="router-1",
        module="wifi",
        payload={"ssid": "ExampleNet_5G", "password": "synthetic-snapshot-secret"},
        data_dir=isolated_data_dir,
    )
    snap_content = json.loads(Path(snap.path).read_text(encoding="utf-8"))
    assert snap_content["payload"]["password"] == "[REDACTED]"
    listed = list_snapshots(router_id="router-1", data_dir=isolated_data_dir)
    assert len(listed) == 1
    assert listed[0].module == "wifi"


def test_credentials_fernet_fallback_and_env_override(
    isolated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import keyring

    def _boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("keyring unavailable in headless test")

    monkeypatch.setattr(keyring, "set_password", _boom)
    monkeypatch.setattr(keyring, "get_password", _boom)

    backend = set_password("router-1", "synthetic-router-pw", data_dir=isolated_data_dir)
    assert backend == "fernet_file"
    assert (isolated_data_dir / "secrets.enc").exists()
    assert (isolated_data_dir / ".secret.key").exists()

    pw, detected_backend = get_credential("router-1", data_dir=isolated_data_dir)
    assert pw == "synthetic-router-pw"
    assert detected_backend == "fernet_file"

    monkeypatch.setenv("ZTE_PASSWORD_ROUTER_1", "synthetic-env-override")
    pw_env, backend_env = get_credential("router-1", data_dir=isolated_data_dir)
    assert pw_env == "synthetic-env-override"
    assert backend_env == "env"


def test_codebase_anti_pii_and_no_hardcoded_secrets(repo_root: Path) -> None:
    """Scan source files for OS user profile paths or hardcoded real credential assignments."""
    scan_roots = [repo_root / "backend" / "app", repo_root / "frontend" / "src"]
    user_path_re = re.compile(
        r"(?:[A-Za-z]:(?:\\+|/)Users(?:\\+|/)|/(?:Users|home)/)(?!example\b|demo\b|user\b)[A-Za-z0-9_.-]+",
        re.IGNORECASE,
    )
    hardcoded_env_pw_re = re.compile(r'ZTE_PASSWORD_ROUTER_\d+\s*=\s*["\'][^"\']+["\']')
    findings: list[str] = []

    for root in scan_roots:
        if not root.exists():
            continue
        for file_path in root.rglob("*"):
            if not file_path.is_file():
                continue
            if file_path.suffix not in {".py", ".ts", ".tsx", ".js", ".jsx", ".xml", ".yaml", ".yml"}:
                continue
            text = file_path.read_text(encoding="utf-8", errors="ignore")
            rel = file_path.relative_to(repo_root)
            if match := user_path_re.search(text):
                findings.append(f"{rel}: personal profile path fragment {match.group(0)!r}")
            if match := hardcoded_env_pw_re.search(text):
                findings.append(f"{rel}: hardcoded env password {match.group(0)!r}")

    assert findings == [], f"Anti-PII / secret hygiene violations found: {findings}"
