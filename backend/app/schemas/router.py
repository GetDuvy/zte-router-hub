"""Router telemetry, optical PON, session, and configuration schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import WriteGuard


class SessionState(BaseModel):
    """Per-router authentication and polling session state."""

    state: Literal["idle", "active", "paused", "locked", "error"]
    paused: bool
    locked_until: datetime | None = None
    backoff_seconds: int = 0
    consecutive_failures: int = 0
    last_error_code: str | None = None
    last_poll_at: datetime | None = None


class ThroughputSample(BaseModel):
    """Point-in-time throughput and resource sample for rolling sparklines."""

    timestamp: datetime
    rx_bps: float
    tx_bps: float
    cpu_percent: float
    ram_percent: float
    pon_rx_dbm: float | None = None


class PonMetrics(BaseModel):
    """GPON optical transceiver telemetry."""

    supported: bool
    rx_power_dbm: float | None = None
    tx_power_dbm: float | None = None
    temperature_c: float | None = None
    voltage_v: float | None = None
    bias_current_ma: float | None = None
    onu_state: str | None = None
    signal_health: Literal["optimal", "warning", "critical", "unavailable"] = "unavailable"


class RouterStatus(BaseModel):
    """Full live status snapshot for a managed router."""

    router_id: str
    name: str
    model: Literal["F6600P", "F670L"]
    role: Literal["primary_ont", "secondary_ap"]
    base_url: str
    online: bool
    firmware_version: str = ""
    hardware_version: str | None = None
    serial_number: str | None = None
    uptime_seconds: int = 0
    cpu_percent: float = 0.0
    ram_percent: float = 0.0
    wan_ip: str | None = None
    wan_status: str | None = None
    rx_bytes: int = 0
    tx_bytes: int = 0
    rx_bps: float = 0.0
    tx_bps: float = 0.0
    connected_clients_count: int = 0
    dhcp_server_enabled: bool | None = None
    topology_warning: str | None = None
    has_credentials: bool = False
    pon: PonMetrics
    session: SessionState
    history: list[ThroughputSample] = Field(default_factory=list)
    capabilities: dict[str, bool] = Field(default_factory=dict)


class RouterConfigItem(BaseModel):
    """Sanitized router configuration item exposed to the UI/CLI."""

    id: str
    name: str
    model: Literal["F6600P", "F670L"]
    role: Literal["primary_ont", "secondary_ap"]
    base_url: str
    username: str = "admin"
    enabled: bool = True
    has_credentials: bool = False


class RouterConfigUpdate(BaseModel):
    """Non-secret router configuration update payload."""

    name: str | None = None
    base_url: str | None = None
    username: str | None = None
    enabled: bool | None = None


class CredentialsUpdate(BaseModel):
    """Write-only credentials update payload."""

    username: str | None = None
    password: str


class RebootRequest(WriteGuard):
    """Guarded router reboot request."""

    router_id: str | None = None


class BackupRequest(WriteGuard):
    """Guarded router configuration backup request."""

    decrypt_xml: bool = False


class BackupResult(BaseModel):
    """Metadata and optional XML preview for a downloaded router backup."""

    backup_id: str
    router_id: str
    filename: str
    size_bytes: int
    download_url: str
    decrypted_xml_available: bool = False
    xml_preview: str | None = None
