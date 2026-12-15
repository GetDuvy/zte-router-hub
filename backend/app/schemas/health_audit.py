"""Network health and conflict auditor schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class SuggestedFix(BaseModel):
    """Actionable dry-run/apply fix for a detected configuration issue."""

    label: str
    method: Literal["PATCH", "PUT", "POST"]
    endpoint: str
    router_id: str
    module: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AuditFinding(BaseModel):
    """Single prioritized health or conflict finding across managed routers."""

    id: str
    category: Literal[
        "co_channel",
        "neighbor_overlap",
        "unused_ssid",
        "band_steering",
        "dhcp_dns",
        "weak_signal",
        "pon_optical",
        "summary",
    ]
    severity: Literal["high", "medium", "low", "ok"]
    title: str
    description: str
    router_ids: list[str] = Field(default_factory=list)
    recommendation: str
    details: dict[str, Any] = Field(default_factory=dict)
    suggested_fix: SuggestedFix | None = None


class NetworkHealthAuditResponse(BaseModel):
    """Aggregated network health audit report."""

    generated_at: datetime
    overall_status: Literal["high", "medium", "low", "ok"]
    counts: dict[str, int] = Field(default_factory=dict)
    findings: list[AuditFinding] = Field(default_factory=list)
