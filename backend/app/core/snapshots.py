"""Pre-write module snapshot archival and listing."""

from __future__ import annotations

import difflib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import get_data_dir
from app.core.credentials import redact_secrets
from app.errors import ErrorCode, ZteHubError
from app.schemas.audit import SnapshotMeta

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _snapshots_dir(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "snapshots"


def _clean_segment(value: str) -> str:
    return _SAFE_SEGMENT_RE.sub("_", value.strip()) or "unknown"


def save_snapshot(
    *,
    router_id: str,
    module: str,
    payload: dict[str, Any] | str,
    data_dir: Path | None = None,
) -> SnapshotMeta:
    """Save a pre-write JSON/XML snapshot under data/snapshots/."""
    now = datetime.now(timezone.utc)
    ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
    safe_router = _clean_segment(router_id)
    safe_module = _clean_segment(module)
    snap_id = f"{ts_slug}_{safe_router}_{safe_module}"

    target_dir = _snapshots_dir(data_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    file_path = target_dir / f"{snap_id}.json"

    sanitized_payload: Any = redact_secrets(payload) if isinstance(payload, (dict, list)) else payload
    document = {
        "id": snap_id,
        "timestamp": now.isoformat(),
        "router_id": router_id,
        "module": module,
        "payload": sanitized_payload,
    }
    file_path.write_text(json.dumps(document, indent=2), encoding="utf-8")

    return SnapshotMeta(
        id=snap_id,
        timestamp=now,
        router_id=router_id,
        module=module,
        path=str(file_path),
    )


def list_snapshots(
    *,
    router_id: str | None = None,
    data_dir: Path | None = None,
) -> list[SnapshotMeta]:
    """List saved snapshots newest-first, optionally filtered by router_id."""
    target_dir = _snapshots_dir(data_dir)
    if not target_dir.exists():
        return []

    results: list[SnapshotMeta] = []
    for file_path in sorted(target_dir.glob("*.json"), reverse=True):
        try:
            doc = json.loads(file_path.read_text(encoding="utf-8"))
            meta = SnapshotMeta(
                id=str(doc.get("id") or file_path.stem),
                timestamp=datetime.fromisoformat(doc["timestamp"]),
                router_id=str(doc["router_id"]),
                module=str(doc["module"]),
                path=str(file_path),
            )
        except Exception:
            continue
        if router_id and meta.router_id != router_id:
            continue
        results.append(meta)
    return results


def load_snapshot(snapshot_id: str, data_dir: Path | None = None) -> dict[str, Any]:
    """Load a saved snapshot document by ID, guarding against path traversal."""
    cleaned_input = (snapshot_id or "").strip()
    safe_id = _clean_segment(cleaned_input)
    if not cleaned_input or safe_id != cleaned_input:
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Snapshot '{snapshot_id}' not found.",
            status_code=404,
            details={"snapshot_id": snapshot_id},
        )

    target_dir = _snapshots_dir(data_dir).resolve()
    file_path = (target_dir / f"{safe_id}.json").resolve()
    if file_path.parent != target_dir or not file_path.is_file():
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Snapshot '{snapshot_id}' not found.",
            status_code=404,
            details={"snapshot_id": snapshot_id},
        )

    try:
        doc = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Snapshot '{snapshot_id}' could not be read.",
            status_code=404,
            details={"snapshot_id": snapshot_id},
        ) from exc

    if not isinstance(doc, dict):
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Snapshot '{snapshot_id}' is malformed.",
            status_code=404,
            details={"snapshot_id": snapshot_id},
        )
    return redact_secrets(doc)


def compute_diff_lines(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return unified diff lines comparing pretty-printed redacted JSON payloads."""
    before_redacted = redact_secrets(before)
    after_redacted = redact_secrets(after)
    before_lines = json.dumps(before_redacted, indent=2, sort_keys=True, default=str).splitlines()
    after_lines = json.dumps(after_redacted, indent=2, sort_keys=True, default=str).splitlines()
    return list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile="snapshot",
            tofile="current",
            lineterm="",
        )
    )
