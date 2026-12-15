"""Interactive network topology graph schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TopologyNode(BaseModel):
    """Single node in the Fiber WAN -> ONT -> AP -> Clients topology tree."""

    id: str
    kind: Literal["fiber_wan", "primary_ont", "secondary_ap", "client"]
    label: str
    subtitle: str = ""
    router_id: str | None = None
    model: str | None = None
    online: bool = True
    ip: str | None = None
    mac: str | None = None
    vendor: str | None = None
    trusted: bool | None = None
    connection_type: Literal["fiber", "uplink", "wifi_5", "wifi_24", "lan"] = "lan"
    band: str | None = None
    ssid: str | None = None
    rssi_dbm: int | None = None
    signal_quality: Literal["good", "fair", "weak", "wired", "optical"] = "wired"
    metadata: dict[str, Any] = Field(default_factory=dict)


class TopologyEdge(BaseModel):
    """Directed link between two topology nodes."""

    id: str
    source: str
    target: str
    link_type: Literal["fiber", "lan_uplink", "wifi_5", "wifi_24", "lan"]
    band: str | None = None
    ssid: str | None = None
    rssi_dbm: int | None = None
    signal_quality: Literal["good", "fair", "weak", "wired", "optical"] = "wired"
    label: str = ""


class NetworkTopologyResponse(BaseModel):
    """Complete topology tree for visual rendering and inspection."""

    nodes: list[TopologyNode] = Field(default_factory=list)
    edges: list[TopologyEdge] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)
