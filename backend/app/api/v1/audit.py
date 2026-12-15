"""Audit log, pre-write snapshot, and snapshot diff endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api import get_router_manager
from app.schemas import AuditEntry, SnapshotDiffResponse, SnapshotMeta
from app.services.router_manager import RouterManager

router = APIRouter(tags=["audit"])


@router.get("/audit", response_model=list[AuditEntry])
async def list_audit_entries(
    limit: int = Query(default=50, ge=1, le=500),
    router_id: str | None = Query(default=None),
    actor: str | None = Query(default=None),
    manager: RouterManager = Depends(get_router_manager),
) -> list[AuditEntry]:
    """Return filtered entries from data/audit.jsonl."""
    return manager.list_audit_entries(limit=limit, router_id=router_id, actor=actor)


@router.get("/snapshots", response_model=list[SnapshotMeta])
async def list_snapshots(
    router_id: str | None = Query(default=None),
    manager: RouterManager = Depends(get_router_manager),
) -> list[SnapshotMeta]:
    """Return saved module configuration snapshots."""
    return manager.list_snapshots(router_id=router_id)


@router.get("/snapshots/{snapshot_id}/diff", response_model=SnapshotDiffResponse)
async def get_snapshot_diff(
    snapshot_id: str,
    manager: RouterManager = Depends(get_router_manager),
) -> SnapshotDiffResponse:
    """Compare a saved pre-write snapshot against current router module state."""
    return await manager.get_snapshot_diff(snapshot_id)
