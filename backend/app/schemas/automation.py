"""Schemas for Timed Guest Wi-Fi, Smart Idle Reboot, and Automation/Backup Scheduling."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import WriteGuard


class GuestWifiEnableRequest(WriteGuard):
    """Enable a Guest Wi-Fi SSID for a fixed duration with automatic expiry."""

    ssid_index: int | None = None
    duration: Literal["1h", "2h", "4h", "8h"] | None = "2h"
    duration_minutes: int | None = None
    ssid: str | None = None
    password: str | None = None


class GuestWifiTimer(BaseModel):
    """Persisted Guest Wi-Fi auto-disable timer."""

    router_id: str
    ssid_index: int
    ssid: str
    enabled_at: datetime
    expires_at: datetime
    remaining_seconds: int
    security_mode: str | None = None
    hidden: bool = False
    wifi_qr_payload: str | None = None
    active: bool = True


class IdleRebootRequest(WriteGuard):
    """Schedule a Smart Idle Reboot once router traffic stays below threshold."""

    threshold_kbps: float = 100.0
    sustain_seconds: int = 60
    max_wait_minutes: int = 60


class IdleRebootJob(BaseModel):
    """Persisted Smart Idle Reboot job state."""

    router_id: str
    status: Literal["waiting", "rebooting", "completed", "cancelled", "timed_out"]
    threshold_kbps: float
    sustain_seconds: int
    max_wait_minutes: int
    created_at: datetime
    expires_at: datetime
    idle_since: datetime | None = None
    idle_elapsed_seconds: int = 0
    current_kbps: float | None = None


class AutomationConfig(BaseModel):
    """Alert webhook and weekly config backup settings."""

    webhook_url: str | None = None
    auto_weekly_backup_enabled: bool = False
    backup_retention_per_router: int = 5
    backup_interval_days: int = 7
    last_backup_by_router: dict[str, datetime | None] = Field(default_factory=dict)


class AutomationConfigUpdate(BaseModel):
    """Partial update payload for automation and alert settings."""

    webhook_url: str | None = None
    clear_webhook: bool = False
    auto_weekly_backup_enabled: bool | None = None
    backup_retention_per_router: int | None = None
    backup_interval_days: int | None = None


class StoredBackupItem(BaseModel):
    """Metadata for a locally archived router configuration backup."""

    backup_id: str
    router_id: str
    filename: str
    size_bytes: int
    created_at: datetime
    download_url: str
