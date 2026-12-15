"""Tests verifying strict mock runtime isolation and clean mock stripping."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

from app import config as app_config
from app.errors import ErrorCode, ZteHubError
from app.schemas import DeviceNicknameUpdate, RouterConfigUpdate
from app.services.router_manager import RouterManager
from app.zte.client import LiveZteClient


@pytest.mark.asyncio
async def test_mock_mode_isolates_runtime_data_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mock mode without ZTE_DATA_DIR must write solely under data/mock/, never live data/."""
    monkeypatch.delenv("ZTE_DATA_DIR", raising=False)
    monkeypatch.setenv("ZTE_MOCK", "true")
    monkeypatch.setattr(app_config, "REPO_ROOT", tmp_path)

    cfg = app_config.load_config()
    assert cfg.mock_mode is True
    assert cfg.data_dir == tmp_path / "data" / "mock"

    manager = RouterManager(settings=cfg)
    await manager.pause_polling(actor="cli")
    await manager.update_device_metadata(
        "AA:BB:CC:DD:EE:01",
        DeviceNicknameUpdate(nickname="Mock Lab Laptop", tags=["mock"]),
        actor="ui",
    )
    manager.update_router_config("router-1", RouterConfigUpdate(name="Mock ONT"), actor="ui")

    mock_dir = tmp_path / "data" / "mock"
    live_dir = tmp_path / "data"
    assert (mock_dir / "audit.jsonl").is_file()
    assert (mock_dir / "devices.json").is_file()
    assert (mock_dir / "config.yaml").is_file()

    # Live data/ root must remain completely free of mock runtime files
    assert not (live_dir / "audit.jsonl").exists()
    assert not (live_dir / "devices.json").exists()
    assert not (live_dir / "config.yaml").exists()
    assert not (live_dir / "snapshots").exists()


def test_live_mode_works_when_mock_module_stripped(
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live mode must initialize cleanly even if app.zte.mock_client is removed."""
    monkeypatch.setenv("ZTE_MOCK", "false")
    monkeypatch.setitem(sys.modules, "app.zte.mock_client", None)

    live_cfg = app_config.HubConfig(
        server=app_config.ServerConfig(mock_mode=False),
        routers=[
            app_config.RouterEntry(
                id="router-1",
                name="Primary ONT",
                model="F6600P",
                role="primary_ont",
                base_url="http://192.168.1.1",
            )
        ],
        data_dir=isolated_data_dir,
    )
    manager = RouterManager(settings=live_cfg)
    assert isinstance(manager.get_client("router-1"), LiveZteClient)

    mock_cfg = app_config.HubConfig(
        server=app_config.ServerConfig(mock_mode=True),
        routers=live_cfg.routers,
        data_dir=isolated_data_dir,
    )
    with pytest.raises(ZteHubError) as exc_info:
        RouterManager(settings=mock_cfg)
    assert exc_info.value.code == ErrorCode.UNSUPPORTED_TAG


def test_live_config_never_persists_mock_mode_true(
    isolated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Saving router updates in live data_dir must never persist mock_mode=true from env."""
    live_config_path = isolated_data_dir / "config.yaml"
    live_config_path.write_text(
        "server:\n"
        "  host: 127.0.0.1\n"
        "  port: 8000\n"
        "  mock_mode: false\n"
        "safety:\n"
        "  allow_danger_zone_writes: false\n"
        "routers:\n"
        "  - id: router-1\n"
        "    name: Primary ONT\n"
        "    model: F6600P\n"
        "    role: primary_ont\n"
        "    base_url: http://192.168.1.1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ZTE_MOCK", "true")
    app_config.save_router_update(
        "router-1",
        RouterConfigUpdate(name="Updated ONT"),
        data_dir=isolated_data_dir,
    )

    monkeypatch.setenv("ZTE_MOCK", "false")
    reloaded = app_config.load_config(data_dir=isolated_data_dir)
    assert reloaded.mock_mode is False
    assert reloaded.safety.allow_danger_zone_writes is False
    assert reloaded.get_router("router-1").name == "Updated ONT"


def test_frontend_source_has_no_mock_fixtures(repo_root: Path) -> None:
    """Frontend bundle must contain zero hardcoded mock SSIDs, hostnames, or MACs."""
    frontend_src = repo_root / "frontend" / "src"
    assert frontend_src.is_dir()
    forbidden = ("ExampleNet_", "demo-laptop", "AA:BB:CC:DD:EE:")
    for path in frontend_src.rglob("*"):
        if path.is_file() and path.suffix in {".ts", ".tsx", ".css", ".html"}:
            content = path.read_text(encoding="utf-8")
            for marker in forbidden:
                assert marker not in content, f"Found mock marker {marker!r} in {path}"
