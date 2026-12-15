"""Append-only JSONL audit trail with automatic secret redaction."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from app.config import get_data_dir
from app.core.credentials import redact_secrets
from app.schemas.audit import AuditEntry

_AUDIT_LOCK = threading.Lock()


def _audit_file(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "audit.jsonl"


def write_audit_entry(
    *,
    actor: Literal["ui", "mcp", "cli", "system"],
    action: str,
    status: Literal["ok", "dry_run", "denied", "error"],
    router_id: str | None = None,
    dry_run: bool = False,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    error_code: str | None = None,
    message: str | None = None,
    data_dir: Path | None = None,
) -> AuditEntry:
    """Redact secrets and append an AuditEntry line to data/audit.jsonl."""
    entry = AuditEntry(
        id=uuid.uuid4().hex[:12],
        timestamp=datetime.now(timezone.utc),
        actor=actor,
        router_id=router_id,
        action=action,
        status=status,
        dry_run=dry_run,
        before=redact_secrets(before) if before is not None else None,
        after=redact_secrets(after) if after is not None else None,
        error_code=error_code,
        message=message,
    )
    path = _audit_file(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = entry.model_dump_json() + "\n"
    with _AUDIT_LOCK:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    return entry


def read_audit_entries(
    *,
    limit: int = 50,
    router_id: str | None = None,
    actor: str | None = None,
    data_dir: Path | None = None,
) -> list[AuditEntry]:
    """Read recent audit entries newest-first with optional router_id/actor filters."""
    path = _audit_file(data_dir)
    if not path.exists():
        return []

    entries: list[AuditEntry] = []
    with _AUDIT_LOCK:
        lines = path.read_text(encoding="utf-8").splitlines()

    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            item = AuditEntry.model_validate(json.loads(line))
        except Exception:
            continue
        if router_id and item.router_id != router_id:
            continue
        if actor and item.actor != actor:
            continue
        entries.append(item)
        if len(entries) >= limit:
            break
    return entries
