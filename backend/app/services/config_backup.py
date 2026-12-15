"""Configuration backup capability detection, storage, and path resolution."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import re
import uuid

from app.config import get_data_dir
from app.errors import ErrorCode, ZteHubError
from app.schemas import BackupResult, StoredBackupItem

_SAFE_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_VALID_BACKUP_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")
_XML_PREVIEW_LIMIT = 8192


def _backups_dir(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "backups"


def _clean_segment(value: str) -> str:
    return _SAFE_SEGMENT_RE.sub("_", value.strip()) or "unknown"


def _clean_filename(filename: str) -> str:
    base_name = Path(filename.strip()).name if filename else ""
    cleaned = _SAFE_FILENAME_RE.sub("_", base_name).lstrip(".")
    return cleaned or "config.bin"


def _try_extract_xml_preview(data: bytes) -> tuple[bool, str | None]:
    """Return (decrypted_xml_available, xml_preview) from plaintext XML or optional zcu."""
    stripped = data.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped.startswith(b"<"):
        xml_text = data.decode("utf-8", errors="replace")
        return True, xml_text[:_XML_PREVIEW_LIMIT]

    if importlib.util.find_spec("zcu") is None:
        return False, None

    try:
        import io
        import zcu  # type: ignore[import-not-found]

        infile = io.BytesIO(data)
        reader = getattr(zcu, "xcrypt", None)
        if reader is not None and hasattr(reader, "read_header"):
            # Best-effort inspection without hardcoded router keys.
            header = reader.read_header(infile)
            if header is None:
                return False, None
    except Exception:
        return False, None
    return False, None


def get_capabilities() -> dict[str, bool]:
    """Detect optional zcu library availability and raw backup support."""
    zcu_available = importlib.util.find_spec("zcu") is not None
    return {
        "zcu_available": zcu_available,
        "raw_download_supported": True,
    }


def save_backup_file(
    router_id: str,
    filename: str,
    data: bytes,
    data_dir: Path | None = None,
    decrypt_xml: bool = False,
) -> BackupResult:
    """Persist a router configuration backup under data/backups/ and optionally preview XML."""
    now = datetime.now(timezone.utc)
    ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
    safe_router = _clean_segment(router_id)
    backup_id = f"{ts_slug}_{safe_router}_{uuid.uuid4().hex[:6]}"
    safe_filename = _clean_filename(filename)

    backups_dir = _backups_dir(data_dir)
    backups_dir.mkdir(parents=True, exist_ok=True)
    target_path = backups_dir / f"{backup_id}_{safe_filename}"
    target_path.write_bytes(data)

    decrypted_xml_available = False
    xml_preview: str | None = None
    if decrypt_xml:
        decrypted_xml_available, xml_preview = _try_extract_xml_preview(data)

    return BackupResult(
        backup_id=backup_id,
        router_id=router_id,
        filename=safe_filename,
        size_bytes=len(data),
        download_url=f"/api/v1/backups/{backup_id}/download",
        decrypted_xml_available=decrypted_xml_available,
        xml_preview=xml_preview,
    )


def resolve_backup_path(backup_id: str, data_dir: Path | None = None) -> Path:
    """Resolve an existing backup file safely, preventing path traversal."""
    candidate_id = backup_id.strip()
    if (
        not candidate_id
        or ".." in candidate_id
        or "/" in candidate_id
        or "\\" in candidate_id
        or not _VALID_BACKUP_ID_RE.fullmatch(candidate_id)
    ):
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Backup '{backup_id}' not found.",
            status_code=404,
            details={"backup_id": backup_id},
        )

    backups_dir = _backups_dir(data_dir).resolve()
    if not backups_dir.is_dir():
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Backup '{backup_id}' not found.",
            status_code=404,
            details={"backup_id": backup_id},
        )

    prefix = f"{candidate_id}_"
    for entry in sorted(backups_dir.iterdir()):
        if not entry.is_file():
            continue
        if not entry.name.startswith(prefix):
            continue
        resolved = entry.resolve()
        if resolved.is_relative_to(backups_dir):
            return resolved

    raise ZteHubError(
        code=ErrorCode.ROUTER_NOT_FOUND,
        message=f"Backup '{backup_id}' not found.",
        status_code=404,
        details={"backup_id": backup_id},
    )


_BACKUP_NAME_RE = re.compile(r"^(\d{8}T\d{6}Z)_([^_]+)_([0-9a-fA-F]+)_(.+)$")


def list_backups(
    router_id: str | None = None,
    data_dir: Path | None = None,
) -> list[StoredBackupItem]:
    """List locally stored config.bin backups newest-first, optionally filtered by router_id."""
    backups_dir = _backups_dir(data_dir)
    if not backups_dir.is_dir():
        return []

    items: list[StoredBackupItem] = []
    safe_filter = _clean_segment(router_id) if router_id else None
    for entry in backups_dir.iterdir():
        if not entry.is_file():
            continue
        match = _BACKUP_NAME_RE.match(entry.name)
        if not match:
            continue
        ts_str, parsed_router, hex_id, orig_name = match.groups()
        if safe_filter and parsed_router != safe_filter:
            continue
        try:
            created_at = datetime.strptime(ts_str, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            created_at = datetime.fromtimestamp(entry.stat().st_mtime, tz=timezone.utc)
        backup_id = f"{ts_str}_{parsed_router}_{hex_id}"
        items.append(
            StoredBackupItem(
                backup_id=backup_id,
                router_id=parsed_router,
                filename=orig_name,
                size_bytes=entry.stat().st_size,
                created_at=created_at,
                download_url=f"/api/v1/backups/{backup_id}/download",
            )
        )
    items.sort(key=lambda item: item.created_at, reverse=True)
    return items


def prune_router_backups(
    router_id: str,
    keep: int = 5,
    data_dir: Path | None = None,
) -> list[str]:
    """Keep only the newest `keep` backups for `router_id` and delete older files."""
    if keep < 1:
        return []
    items = list_backups(router_id=router_id, data_dir=data_dir)
    if len(items) <= keep:
        return []
    to_remove = items[keep:]
    deleted: list[str] = []
    for item in to_remove:
        try:
            path = resolve_backup_path(item.backup_id, data_dir=data_dir)
            path.unlink(missing_ok=True)
            deleted.append(item.backup_id)
        except Exception:
            continue
    return deleted
