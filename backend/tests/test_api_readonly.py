"""Tests for all Phase 1 read-only & metadata REST API endpoints in mock mode."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import load_config
from app.main import create_app
from app.schemas.common import ErrorResponse


def test_api_readonly_end_to_end_mock_mode(mock_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring

    monkeypatch.setattr(keyring, "set_password", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no keyring")))
    monkeypatch.setattr(keyring, "get_password", lambda *a, **kw: None)

    app = create_app()
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        health_json = health.json()
        assert health_json["status"] == "ok"
        assert health_json["mock_mode"] is True
        assert health_json["danger_zone_writes_allowed"] is False

        routers = client.get("/api/v1/routers")
        assert routers.status_code == 200
        router_list = routers.json()
        assert [r["router_id"] for r in router_list] == ["router-1", "router-2"]

        status1 = client.get("/api/v1/routers/router-1/status", params={"fresh": "true"})
        assert status1.status_code == 200
        assert status1.json()["model"] == "F6600P"

        pon1 = client.get("/api/v1/routers/router-1/pon")
        assert pon1.status_code == 200
        assert pon1.json()["supported"] is True

        pon2 = client.get("/api/v1/routers/router-2/pon")
        assert pon2.status_code == 200
        assert pon2.json()["supported"] is False

        wifi1 = client.get("/api/v1/routers/router-1/wifi")
        assert wifi1.status_code == 200
        assert len(wifi1.json()["ssids"]) >= 2

        qr1 = client.get("/api/v1/routers/router-1/wifi/1/qr")
        assert qr1.status_code == 200
        assert qr1.json()["wifi_qr_payload"].startswith("WIFI:")

        dhcp1 = client.get("/api/v1/routers/router-1/dhcp")
        assert dhcp1.status_code == 200
        assert dhcp1.json()["enabled"] is True

        dhcp2 = client.get("/api/v1/routers/router-2/dhcp")
        assert dhcp2.status_code == 200
        assert dhcp2.json()["enabled"] is False

        wan1 = client.get("/api/v1/routers/router-1/wan")
        assert wan1.status_code == 200
        assert wan1.json()["read_only_danger_zone"] is True
        assert wan1.json()["danger_zone_unlocked"] is False

        devices = client.get("/api/v1/devices")
        assert devices.status_code == 200
        dev_json = devices.json()
        assert dev_json["total"] >= 8
        assert dev_json["blocked_count"] >= 1

        filtered = client.get("/api/v1/devices", params={"router_id": "router-2", "band": "5GHz"})
        assert filtered.status_code == 200
        assert all(d["router_id"] == "router-2" and d["connection_type"] == "wifi_5" for d in filtered.json()["devices"])

        meta_resp = client.put(
            "/api/v1/devices/AA:BB:CC:DD:EE:02/metadata",
            json={"nickname": "Demo Studio Phone", "tags": ["mobile", "trusted"]},
        )
        assert meta_resp.status_code == 200
        assert meta_resp.json()["nickname"] == "Demo Studio Phone"
        assert meta_resp.json()["tags"] == ["mobile", "trusted"]

        # Pause & resume polling
        pause_resp = client.post("/api/v1/polling/pause", json={})
        assert pause_resp.status_code == 200
        assert pause_resp.json()["paused"] is True

        paused_fresh = client.get("/api/v1/routers/router-1/status", params={"fresh": "true"})
        assert paused_fresh.status_code == 409
        paused_err = ErrorResponse.model_validate(paused_fresh.json())
        assert paused_err.error.code == "POLLING_PAUSED"

        resume_resp = client.post("/api/v1/polling/resume", json={})
        assert resume_resp.status_code == 200
        assert resume_resp.json()["paused"] is False

        # Config update must preserve allow_danger_zone_writes=False
        cfg_list = client.get("/api/v1/config/routers")
        assert cfg_list.status_code == 200
        assert len(cfg_list.json()) == 2

        cfg_update = client.put(
            "/api/v1/config/routers/router-1",
            json={"name": "Primary ONT Lab"},
        )
        assert cfg_update.status_code == 200
        assert cfg_update.json()["name"] == "Primary ONT Lab"
        assert load_config(mock_env).safety.allow_danger_zone_writes is False

        cred_resp = client.put(
            "/api/v1/config/routers/router-1/credentials",
            json={"username": "admin", "password": "synthetic-api-password"},
        )
        assert cred_resp.status_code == 200
        assert cred_resp.json()["has_credentials"] is True

        audit_resp = client.get("/api/v1/audit", params={"limit": 20})
        assert audit_resp.status_code == 200
        audit_text = audit_resp.text
        assert "synthetic-api-password" not in audit_text
        assert any(item["action"] == "polling.pause" for item in audit_resp.json())

        snaps_resp = client.get("/api/v1/snapshots")
        assert snaps_resp.status_code == 200
        assert isinstance(snaps_resp.json(), list)

        backup_caps = client.get("/api/v1/backup/capabilities")
        assert backup_caps.status_code == 200
        assert "zcu_available" in backup_caps.json()

        missing_router = client.get("/api/v1/routers/router-999/status")
        assert missing_router.status_code == 404
        missing_err = ErrorResponse.model_validate(missing_router.json())
        assert missing_err.error.code == "ROUTER_NOT_FOUND"
