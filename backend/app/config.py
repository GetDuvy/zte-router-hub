"""Configuration loading, environment overrides, and safe YAML persistence."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.errors import ErrorCode, ZteHubError
from app.schemas.router import RouterConfigUpdate

REPO_ROOT = Path(__file__).resolve().parents[2]


class EnvSettings(BaseSettings):
    """Environment variable overrides for ZTE Router Hub."""

    model_config = SettingsConfigDict(env_prefix="ZTE_", extra="ignore")

    data_dir: str | None = None
    mock: bool | None = None
    poll_interval: int | None = None
    host: str | None = None
    port: int | None = None


class ServerConfig(BaseModel):
    """HTTP server and polling runtime settings."""

    host: str = "127.0.0.1"
    port: int = 8000
    poll_interval_seconds: int = 10
    idle_logout_seconds: int = 120
    mock_mode: bool = False


class SafetyConfig(BaseModel):
    """Safety policy flags controlling guarded and Danger Zone writes."""

    allow_danger_zone_writes: bool = False
    require_confirm_for_writes: bool = True


class AlertsConfig(BaseModel):
    """Notification and new-device alert configuration."""

    webhook_url: str | None = None


class BackupScheduleConfig(BaseModel):
    """Automatic weekly config.bin backup schedule and retention."""

    auto_weekly_enabled: bool = False
    retention_per_router: int = 5
    interval_days: int = 7


class RouterEntry(BaseModel):
    """Configured ZTE router definition."""

    id: str
    name: str
    model: Literal["F6600P", "F670L"]
    role: Literal["primary_ont", "secondary_ap"]
    base_url: str
    username: str = "admin"
    enabled: bool = True


class HubConfig(BaseModel):
    """Resolved runtime configuration for ZTE Router Hub."""

    server: ServerConfig = Field(default_factory=ServerConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)
    backups: BackupScheduleConfig = Field(default_factory=BackupScheduleConfig)
    routers: list[RouterEntry] = Field(default_factory=list)
    data_dir: Path = Field(default_factory=lambda: REPO_ROOT / "data")

    @property
    def mock_mode(self) -> bool:
        return self.server.mock_mode

    @property
    def poll_interval_seconds(self) -> int:
        return self.server.poll_interval_seconds

    @property
    def host(self) -> str:
        return self.server.host

    @property
    def port(self) -> int:
        return self.server.port

    def get_router(self, router_id: str) -> RouterEntry:
        """Return router entry by ID or raise ROUTER_NOT_FOUND."""
        for router in self.routers:
            if router.id == router_id:
                return router
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Router '{router_id}' not found in configuration.",
            status_code=404,
            router_id=router_id,
        )


def get_data_dir(override: Path | None = None) -> Path:
    """Resolve the writable runtime data directory."""
    if override is not None:
        return Path(override)
    env_dir = os.environ.get("ZTE_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    return REPO_ROOT / "data"


def load_dotenv_file(env_path: Path | None = None) -> None:
    """Load key=value pairs from repo .env into os.environ without logging secrets."""
    if os.environ.get("ZTE_DISABLE_DOTENV") == "1":
        return
    target = env_path or (REPO_ROOT / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _read_yaml_dict(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def load_config(data_dir: Path | None = None) -> HubConfig:
    """Load data/config.yaml and apply environment overrides.

    When mock mode is active without an explicit data_dir/ZTE_DATA_DIR override,
    runtime files are strictly isolated to ``<data_dir>/mock`` so live data is
    never polluted.
    """
    load_dotenv_file()
    base_data_dir = get_data_dir(data_dir)
    explicit_data_dir = (data_dir is not None) or bool(os.environ.get("ZTE_DATA_DIR"))
    env = EnvSettings()

    base_raw = _read_yaml_dict(base_data_dir / "config.yaml")
    base_server = ServerConfig.model_validate(base_raw.get("server") or {})
    effective_mock = env.mock if env.mock is not None else base_server.mock_mode

    if effective_mock and not explicit_data_dir:
        resolved_data_dir = base_data_dir / "mock"
    else:
        resolved_data_dir = base_data_dir

    config_path = resolved_data_dir / "config.yaml"
    raw = _read_yaml_dict(config_path) if config_path != (base_data_dir / "config.yaml") else base_raw

    server = ServerConfig.model_validate(raw.get("server") or {})
    safety = SafetyConfig.model_validate(raw.get("safety") or {})
    alerts = AlertsConfig.model_validate(raw.get("alerts") or {})
    backups = BackupScheduleConfig.model_validate(raw.get("backups") or {})
    raw_routers = raw.get("routers")
    if isinstance(raw_routers, list):
        routers = [RouterEntry.model_validate(item) for item in raw_routers]
    else:
        routers = []

    if env.mock is not None:
        server.mock_mode = env.mock
    elif effective_mock:
        server.mock_mode = True
    if env.poll_interval is not None:
        server.poll_interval_seconds = max(1, env.poll_interval)
    if env.host is not None:
        server.host = env.host
    if env.port is not None:
        server.port = env.port

    if not config_path.exists() and server.mock_mode and not routers:
        try:
            from app.zte.mock_client import default_mock_routers
        except ModuleNotFoundError as exc:
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message="Mock mode is unavailable because mock modules have been stripped.",
                status_code=501,
            ) from exc
        routers = default_mock_routers()

    for router in routers:
        norm_id = router.id.upper().replace("-", "_")
        env_user = os.environ.get(f"ZTE_USERNAME_{norm_id}") or os.environ.get(f"ZTE_{norm_id}_USERNAME")
        if env_user:
            router.username = env_user.strip()

    return HubConfig(
        server=server,
        safety=safety,
        alerts=alerts,
        backups=backups,
        routers=routers,
        data_dir=resolved_data_dir,
    )


def _persist_hub_yaml(
    current: HubConfig,
    existing_raw: dict[str, Any],
    config_path: Path,
) -> None:
    """Write config.yaml while preserving safety.allow_danger_zone_writes and disk mock_mode."""
    existing_safety = existing_raw.get("safety")
    if not isinstance(existing_safety, dict):
        existing_safety = {}
    preserved_danger_zone = bool(existing_safety.get("allow_danger_zone_writes", False))
    preserved_confirm = bool(
        existing_safety.get("require_confirm_for_writes", current.safety.require_confirm_for_writes)
    )

    existing_server = existing_raw.get("server")
    if not isinstance(existing_server, dict):
        existing_server = {}
    server_payload = current.server.model_dump()
    server_payload["mock_mode"] = bool(existing_server.get("mock_mode", False))

    payload: dict[str, Any] = {
        "server": server_payload,
        "safety": {
            "allow_danger_zone_writes": preserved_danger_zone,
            "require_confirm_for_writes": preserved_confirm,
        },
        "alerts": current.alerts.model_dump(),
        "backups": current.backups.model_dump(),
        "routers": [r.model_dump() for r in current.routers],
    }
    config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def save_router_update(
    router_id: str,
    update: RouterConfigUpdate,
    data_dir: Path | None = None,
) -> RouterEntry:
    """Persist non-secret router updates while preserving safety.allow_danger_zone_writes."""
    current = load_config(data_dir)
    resolved_data_dir = current.data_dir
    resolved_data_dir.mkdir(parents=True, exist_ok=True)
    config_path = resolved_data_dir / "config.yaml"

    target = current.get_router(router_id)

    if update.name is not None:
        target.name = update.name
    if update.base_url is not None:
        target.base_url = update.base_url.rstrip("/")
    if update.username is not None:
        target.username = update.username
    if update.enabled is not None:
        target.enabled = update.enabled

    existing_raw = _read_yaml_dict(config_path)
    _persist_hub_yaml(current, existing_raw, config_path)
    return target


def save_automation_config(
    *,
    webhook_url: str | None = None,
    clear_webhook: bool = False,
    auto_weekly_enabled: bool | None = None,
    retention_per_router: int | None = None,
    interval_days: int | None = None,
    data_dir: Path | None = None,
) -> HubConfig:
    """Persist alerts and backup schedule settings while preserving safety flags."""
    current = load_config(data_dir)
    resolved_data_dir = current.data_dir
    resolved_data_dir.mkdir(parents=True, exist_ok=True)
    config_path = resolved_data_dir / "config.yaml"

    if clear_webhook:
        current.alerts.webhook_url = None
    elif webhook_url is not None:
        cleaned = webhook_url.strip()
        current.alerts.webhook_url = cleaned or None

    if auto_weekly_enabled is not None:
        current.backups.auto_weekly_enabled = auto_weekly_enabled
    if retention_per_router is not None:
        current.backups.retention_per_router = max(1, min(50, int(retention_per_router)))
    if interval_days is not None:
        current.backups.interval_days = max(1, min(90, int(interval_days)))

    existing_raw = _read_yaml_dict(config_path)
    _persist_hub_yaml(current, existing_raw, config_path)
    return current
