"""Wi-Fi radio, SSID, QR code, and spectrum analyzer schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import WriteGuard
from app.schemas.health_audit import SuggestedFix


class WifiRadio(BaseModel):
    """Physical 2.4 GHz or 5 GHz Wi-Fi radio state."""

    band: Literal["2.4GHz", "5GHz"]
    enabled: bool
    standard: str
    channel: str
    channel_width_mhz: int
    supported_widths_mhz: list[int]
    tx_power_percent: int
    country_code: str | None = None
    allowed_channels: list[int] = Field(default_factory=list)


class WifiSsid(BaseModel):
    """Configured wireless SSID summary without plaintext secret exposure."""

    index: int
    band: Literal["2.4GHz", "5GHz"]
    ssid: str
    enabled: bool
    is_guest: bool = False
    hidden: bool = False
    security_mode: str = "WPA2-PSK"
    password_masked: str = "••••••••"
    password_available: bool = True
    associated_clients: int = 0


class WifiConfig(BaseModel):
    """Complete Wi-Fi configuration for a router."""

    router_id: str
    router_name: str
    model: str
    band_steering_enabled: bool = False
    radios: list[WifiRadio] = Field(default_factory=list)
    ssids: list[WifiSsid] = Field(default_factory=list)


class WifiQrResponse(BaseModel):
    """On-demand Wi-Fi QR payload fetched directly for modal rendering."""

    router_id: str
    ssid_index: int
    ssid: str
    security_mode: str
    hidden: bool
    wifi_qr_payload: str


class WifiUpdateRequest(WriteGuard):
    """Guarded Wi-Fi radio, band steering, and SSID update payload."""

    band: Literal["2.4GHz", "5GHz"] | None = None
    radio_enabled: bool | None = None
    channel: str | None = None
    channel_width_mhz: Literal[20, 40, 80, 160] | None = None
    tx_power_percent: int | None = None
    band_steering_enabled: bool | None = None
    ssid_index: int | None = None
    ssid: str | None = None
    password: str | None = None
    ssid_enabled: bool | None = None
    hidden: bool | None = None


class WifiAccessPoint(BaseModel):
    """Single scanned BSSID observation from Windows wlanapi, netsh, or mock mode."""

    ssid: str
    hidden: bool = False
    bssid: str
    vendor: str | None = None
    band: Literal["2.4GHz", "5GHz"]
    frequency_mhz: int
    channel: int
    center_channel: int
    channel_width_mhz: Literal[20, 40, 80, 160] = 20
    rssi_dbm: int
    signal_percent: int
    standard: str
    security: str
    channel_utilization_pct: float | None = None
    ownership: str = "neighbor"
    owner_router_name: str | None = None
    owner_role: Literal["primary_ont", "secondary_ap"] | None = None
    is_dfs: bool = False


class WifiScanResponse(BaseModel):
    """Aggregated read-only Wi-Fi environment scan result."""

    scanned_at: datetime
    scanner_backend: Literal["wlanapi", "netsh", "mock"]
    interface_name: str | None = None
    band_filter: Literal["all", "2.4GHz", "5GHz"] = "all"
    cached: bool = False
    total_aps: int
    owned_aps: int
    repeater_aps: int = 0
    neighbor_aps: int
    access_points: list[WifiAccessPoint] = Field(default_factory=list)


class BssidClassificationRequest(BaseModel):
    """Manual classification override for a scanned BSSID (repeater vs. neighbor)."""

    classification: Literal["owned_repeater", "neighbor"]
    label: str | None = None


class ChannelScore(BaseModel):
    """Congestion and quality score for a single Wi-Fi channel."""

    band: Literal["2.4GHz", "5GHz"]
    channel: int
    frequency_mhz: int
    score: int = Field(ge=0, le=100)
    stars: int = Field(ge=1, le=5)
    is_dfs: bool = False
    unii_band: str | None = None
    preferred: bool = False
    co_channel_aps: int = 0
    overlapping_aps: int = 0
    strongest_neighbor_dbm: int | None = None
    owned_router_ids: list[str] = Field(default_factory=list)


class RouterChannelAssignment(BaseModel):
    """Recommended channel assignment and guarded dry-run payload for one router."""

    router_id: str
    router_name: str
    model: str
    role: Literal["primary_ont", "secondary_ap"]
    band: Literal["2.4GHz", "5GHz"]
    current_channel: str | None = None
    recommended_channel: int
    recommended_width_mhz: Literal[20, 40, 80, 160]
    score: int = Field(ge=0, le=100)
    stars: int = Field(ge=1, le=5)
    is_dfs: bool = False
    changed: bool = False
    reason: str
    suggested_fix: SuggestedFix
    mcp_payload: dict[str, Any] = Field(default_factory=dict)


class BandRecommendation(BaseModel):
    """Per-band channel scores and best non-overlapping pair assignment."""

    band: Literal["2.4GHz", "5GHz"]
    channels: list[ChannelScore] = Field(default_factory=list)
    best_pair: list[RouterChannelAssignment] = Field(default_factory=list)
    summary: str


class WifiChannelRecommendationsResponse(BaseModel):
    """Full 2.4 GHz and 5 GHz channel scores and optimal pair recommendations."""

    generated_at: datetime
    scanner_backend: Literal["wlanapi", "netsh", "mock"]
    allow_dfs: bool = False
    scan_total_aps: int = 0
    band_24ghz: BandRecommendation
    band_5ghz: BandRecommendation
    suggested_fixes: list[SuggestedFix] = Field(default_factory=list)
