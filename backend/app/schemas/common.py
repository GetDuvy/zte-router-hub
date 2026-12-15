"""Shared schema models for errors, health, and write guards."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Machine-readable error payload."""

    code: str
    message: str
    router_id: str | None = None
    retry_after_seconds: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    """Canonical top-level error envelope."""

    error: ErrorDetail


class WriteGuard(BaseModel):
    """Confirmation and dry-run parameters for state-mutating endpoints."""

    dry_run: bool = False
    confirm: bool = False


class WriteResult(BaseModel):
    """Unified response envelope for guarded write and dry-run operations."""

    router_id: str | None = None
    module: str
    action: str
    dry_run: bool
    applied: bool
    error_code: str | None = None
    snapshot_id: str | None = None
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    target_payload: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    per_router_results: list[dict[str, Any]] = Field(default_factory=list)


class DryRunDiff(BaseModel):
    """Preview diff returned when dry_run=True."""

    router_id: str
    module: str
    dry_run: bool = True
    before: dict[str, Any]
    after: dict[str, Any]
    target_payload: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Hub runtime health and mode summary."""

    status: str
    mock_mode: bool
    polling_paused: bool
    poll_interval_seconds: int
    version: str
    danger_zone_writes_allowed: bool
