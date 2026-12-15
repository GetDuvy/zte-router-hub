"""DHCP, port forwarding, DMZ, DNS, parental control, and WAN Danger Zone schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import WriteGuard


class DhcpLease(BaseModel):
    """Single DHCPv4 lease entry."""

    mac: str
    ip: str
    hostname: str = ""
    expires_seconds: int | None = None
    is_static: bool = False


class DhcpConfig(BaseModel):
    """DHCP server configuration and active lease table."""

    router_id: str
    enabled: bool
    start_ip: str | None = None
    end_ip: str | None = None
    lease_time_seconds: int | None = None
    dns_servers: list[str] = Field(default_factory=list)
    leases: list[DhcpLease] = Field(default_factory=list)
    encrypted: bool = False
    encrypted_fields: list[str] = Field(default_factory=list)


class WanSummary(BaseModel):
    """Read-only WAN / GPON / TR-069 summary."""

    router_id: str
    read_only_danger_zone: bool = True
    danger_zone_unlocked: bool = False
    connection_type: str | None = None
    wan_ip: str | None = None
    gateway: str | None = None
    vlan_id: int | None = None
    dns_servers: list[str] = Field(default_factory=list)
    tr069_enabled: bool | None = None


class StaticLeaseRequest(WriteGuard):
    """Guarded static DHCP reservation add/delete payload."""

    mac: str
    ip: str
    hostname: str = ""
    action: Literal["add", "delete"] = "add"


class PortForwardRule(BaseModel):
    """Configured port forwarding rule."""

    id: str
    name: str
    protocol: Literal["TCP", "UDP", "TCP_UDP"]
    external_port: int
    internal_ip: str
    internal_port: int
    enabled: bool = True


class PortForwardRequest(WriteGuard):
    """Guarded port forwarding rule add/delete payload."""

    name: str
    protocol: Literal["TCP", "UDP", "TCP_UDP"] = "TCP"
    external_port: int
    internal_ip: str
    internal_port: int
    enabled: bool = True
    action: Literal["add", "delete"] = "add"


class DmzConfig(BaseModel):
    """DMZ host configuration for a router."""

    router_id: str
    enabled: bool
    internal_ip: str | None = None


class DmzUpdateRequest(WriteGuard):
    """Guarded DMZ host update payload."""

    enabled: bool
    internal_ip: str | None = None


class DnsConfig(BaseModel):
    """Local DNS server and domain configuration for a router."""

    router_id: str
    dns_servers: list[str] = Field(default_factory=list)
    domain_name: str | None = None
    dns_server_source: Literal["custom", "isp", "unknown"] | None = None
    encrypted: bool = False
    encrypted_fields: list[str] = Field(default_factory=list)


class DnsUpdateRequest(WriteGuard):
    """Guarded DNS update payload."""

    dns_servers: list[str]
    domain_name: str | None = None


class DhcpUpdateRequest(WriteGuard):
    """Guarded DHCPv4 pool and LAN DNS update payload."""

    enabled: bool | None = None
    start_ip: str | None = None
    end_ip: str | None = None
    lease_time_seconds: int | None = None
    dns_servers: list[str] | None = None
    domain_name: str | None = None
    allow_peer_ip_overlap: bool = False


class ParentalControlRule(BaseModel):
    """Parental control MAC schedule rule."""

    id: str
    name: str
    mac: str
    enabled: bool = True
    schedule: str = "00:00-23:59"
    days: list[str] = Field(default_factory=list)


class ParentalControlRequest(WriteGuard):
    """Guarded parental control rule add/delete payload."""

    name: str
    mac: str
    enabled: bool = True
    schedule: str = "00:00-23:59"
    days: list[str] = Field(default_factory=list)
    action: Literal["add", "delete"] = "add"
