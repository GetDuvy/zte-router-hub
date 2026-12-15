"""Connected device and cross-router deduplication schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import WriteGuard


class ConnectedDevice(BaseModel):
    """Deduplicated client entry across primary ONT and secondary AP."""

    mac: str
    ip: str | None = None
    hostname: str = ""
    interface_label: str | None = None
    device_role: Literal["client", "router_uplink"] = "client"
    vendor: str | None = None
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    trusted: bool = False
    nickname: str | None = None
    tags: list[str] = Field(default_factory=list)
    router_id: str
    router_name: str
    connection_type: Literal["wifi_24", "wifi_5", "lan"]
    ssid: str | None = None
    rssi_dbm: int | None = None
    link_rate_mbps: int | None = None
    active: bool = True
    blocked_on_routers: list[str] = Field(default_factory=list)
    seen_on_routers: list[str] = Field(default_factory=list)
    lease_expires_seconds: int | None = None


class DeviceNicknameUpdate(BaseModel):
    """Local metadata update for a connected device."""

    nickname: str | None = None
    tags: list[str] = Field(default_factory=list)


class MergedDeviceList(BaseModel):
    """Aggregated device inventory response."""

    total: int
    online_count: int
    blocked_count: int
    uplink_count: int = 0
    unknown_count: int = 0
    devices: list[ConnectedDevice]


class MacFilterRequest(WriteGuard):
    """Guarded MAC block/unblock request (defaults to all enabled routers when router_id is None)."""

    router_id: str | None = None
    reason: str | None = None


class DeviceTrustRequest(BaseModel):
    """Mark a known device MAC address as trusted or untrusted."""

    trusted: bool = True


class UnknownDeviceRecord(BaseModel):
    """Untrusted/newly observed device entry from the local device registry."""

    mac: str
    first_seen: datetime
    last_seen: datetime
    trusted: bool = False
    last_router_id: str | None = None
    last_ip: str | None = None
    last_hostname: str = ""
    vendor: str | None = None
