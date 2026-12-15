"""Audit log and pre-write snapshot schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class AuditEntry(BaseModel):
    """Append-only audit log record."""

    id: str
    timestamp: datetime
    actor: Literal["ui", "mcp", "cli", "system"]
    router_id: str | None = None
    action: str
    status: Literal["ok", "dry_run", "denied", "error"]
    dry_run: bool = False
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    error_code: str | None = None
    message: str | None = None


class SnapshotMeta(BaseModel):
    """Metadata for a saved module configuration snapshot."""

    id: str
    timestamp: datetime
    router_id: str
    module: str
    path: str


class SnapshotDiffResponse(BaseModel):
    """Unified diff comparing a saved snapshot against current router state."""

    snapshot_id: str
    router_id: str
    module: str
    timestamp: datetime
    snapshot_payload: dict[str, Any] = Field(default_factory=dict)
    current_payload: dict[str, Any] = Field(default_factory=dict)
    diff_lines: list[str] = Field(default_factory=list)
