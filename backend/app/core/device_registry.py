"""SQLite persistence for known/trusted MACs, guest Wi-Fi timers, idle reboots, and scheduled backups."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any

from app.config import get_data_dir

_DB_LOCK = threading.Lock()


def _db_path(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "registry.db"


def _connect(data_dir: Path | None = None) -> sqlite3.Connection:
    path = _db_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_registry(data_dir: Path | None = None) -> None:
    """Ensure SQLite tables exist in <data_dir>/registry.db."""
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS known_devices (
                    mac TEXT PRIMARY KEY,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    trusted INTEGER NOT NULL DEFAULT 0,
                    last_router_id TEXT,
                    last_ip TEXT,
                    last_hostname TEXT,
                    vendor TEXT
                );

                CREATE TABLE IF NOT EXISTS guest_wifi_timers (
                    id TEXT PRIMARY KEY,
                    router_id TEXT NOT NULL,
                    ssid_index INTEGER NOT NULL,
                    ssid TEXT NOT NULL,
                    enabled_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    security_mode TEXT,
                    hidden INTEGER NOT NULL DEFAULT 0,
                    wifi_qr_payload TEXT,
                    active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS idle_reboot_jobs (
                    router_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    threshold_kbps REAL NOT NULL,
                    sustain_seconds INTEGER NOT NULL,
                    max_wait_minutes INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    idle_since TEXT,
                    current_kbps REAL
                );

                CREATE TABLE IF NOT EXISTS scheduled_backup_runs (
                    router_id TEXT PRIMARY KEY,
                    last_backup_at TEXT NOT NULL,
                    last_backup_id TEXT
                );
                """
            )
            conn.commit()


def record_seen_devices(
    observations: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    data_dir: Path | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Upsert seen client MACs and return (records_by_mac, newly_detected_devices).

    On initial bootstrap (when `known_devices` has 0 rows), all currently seen
    devices are recorded with `trusted=0` silently without emitting new-device
    alerts so first boot does not trigger a burst of notifications.
    """
    init_registry(data_dir)
    ts = (now or datetime.now(timezone.utc)).isoformat()
    newly_detected: list[dict[str, Any]] = []

    with _DB_LOCK:
        with _connect(data_dir) as conn:
            existing_count_row = conn.execute("SELECT COUNT(*) AS cnt FROM known_devices").fetchone()
            was_empty = (existing_count_row["cnt"] if existing_count_row else 0) == 0

            existing_rows = conn.execute("SELECT * FROM known_devices").fetchall()
            existing_by_mac: dict[str, dict[str, Any]] = {
                row["mac"]: {
                    "mac": row["mac"],
                    "first_seen": row["first_seen"],
                    "last_seen": row["last_seen"],
                    "trusted": bool(row["trusted"]),
                    "last_router_id": row["last_router_id"],
                    "last_ip": row["last_ip"],
                    "last_hostname": row["last_hostname"] or "",
                    "vendor": row["vendor"],
                }
                for row in existing_rows
            }

            for obs in observations:
                mac = str(obs.get("mac") or "").strip().upper()
                if not mac:
                    continue
                router_id = obs.get("router_id")
                ip = obs.get("ip")
                hostname = str(obs.get("hostname") or "").strip()
                vendor = obs.get("vendor")

                if mac in existing_by_mac:
                    prev = existing_by_mac[mac]
                    new_hostname = hostname or prev["last_hostname"]
                    new_vendor = vendor or prev["vendor"]
                    conn.execute(
                        """
                        UPDATE known_devices
                        SET last_seen = ?, last_router_id = ?, last_ip = ?, last_hostname = ?, vendor = ?
                        WHERE mac = ?
                        """,
                        (ts, router_id, ip, new_hostname, new_vendor, mac),
                    )
                    prev["last_seen"] = ts
                    prev["last_router_id"] = router_id
                    prev["last_ip"] = ip
                    prev["last_hostname"] = new_hostname
                    prev["vendor"] = new_vendor
                else:
                    conn.execute(
                        """
                        INSERT INTO known_devices (
                            mac, first_seen, last_seen, trusted, last_router_id, last_ip, last_hostname, vendor
                        ) VALUES (?, ?, ?, 0, ?, ?, ?, ?)
                        """,
                        (mac, ts, ts, router_id, ip, hostname, vendor),
                    )
                    rec = {
                        "mac": mac,
                        "first_seen": ts,
                        "last_seen": ts,
                        "trusted": False,
                        "last_router_id": router_id,
                        "last_ip": ip,
                        "last_hostname": hostname,
                        "vendor": vendor,
                    }
                    existing_by_mac[mac] = rec
                    if not was_empty:
                        newly_detected.append(dict(rec))

            conn.commit()
            return existing_by_mac, newly_detected


def get_known_devices_map(data_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Return all known device records keyed by uppercase MAC."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            rows = conn.execute("SELECT * FROM known_devices").fetchall()
            return {
                row["mac"]: {
                    "mac": row["mac"],
                    "first_seen": row["first_seen"],
                    "last_seen": row["last_seen"],
                    "trusted": bool(row["trusted"]),
                    "last_router_id": row["last_router_id"],
                    "last_ip": row["last_ip"],
                    "last_hostname": row["last_hostname"] or "",
                    "vendor": row["vendor"],
                }
                for row in rows
            }


def list_unknown_devices(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return all known devices where trusted == False, newest first."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            rows = conn.execute(
                "SELECT * FROM known_devices WHERE trusted = 0 ORDER BY last_seen DESC, first_seen DESC"
            ).fetchall()
            return [
                {
                    "mac": row["mac"],
                    "first_seen": row["first_seen"],
                    "last_seen": row["last_seen"],
                    "trusted": False,
                    "last_router_id": row["last_router_id"],
                    "last_ip": row["last_ip"],
                    "last_hostname": row["last_hostname"] or "",
                    "vendor": row["vendor"],
                }
                for row in rows
            ]


def set_device_trust(
    mac: str,
    *,
    trusted: bool = True,
    vendor: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Mark a MAC address trusted or untrusted (creating a row if not yet seen)."""
    init_registry(data_dir)
    norm_mac = mac.strip().upper()
    ts = datetime.now(timezone.utc).isoformat()
    trust_int = 1 if trusted else 0
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            row = conn.execute("SELECT * FROM known_devices WHERE mac = ?", (norm_mac,)).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO known_devices (mac, first_seen, last_seen, trusted, vendor)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (norm_mac, ts, ts, trust_int, vendor),
                )
            else:
                conn.execute(
                    "UPDATE known_devices SET trusted = ?, vendor = COALESCE(vendor, ?) WHERE mac = ?",
                    (trust_int, vendor, norm_mac),
                )
            conn.commit()
            updated = conn.execute("SELECT * FROM known_devices WHERE mac = ?", (norm_mac,)).fetchone()
            assert updated is not None
            return {
                "mac": updated["mac"],
                "first_seen": updated["first_seen"],
                "last_seen": updated["last_seen"],
                "trusted": bool(updated["trusted"]),
                "last_router_id": updated["last_router_id"],
                "last_ip": updated["last_ip"],
                "last_hostname": updated["last_hostname"] or "",
                "vendor": updated["vendor"],
            }


def upsert_guest_timer(
    *,
    router_id: str,
    ssid_index: int,
    ssid: str,
    enabled_at: datetime,
    expires_at: datetime,
    security_mode: str | None = None,
    hidden: bool = False,
    wifi_qr_payload: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist an active timed Guest Wi-Fi entry."""
    init_registry(data_dir)
    timer_id = f"{router_id}:{ssid_index}"
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            conn.execute(
                """
                INSERT INTO guest_wifi_timers (
                    id, router_id, ssid_index, ssid, enabled_at, expires_at, security_mode, hidden, wifi_qr_payload, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET
                    ssid = excluded.ssid,
                    enabled_at = excluded.enabled_at,
                    expires_at = excluded.expires_at,
                    security_mode = excluded.security_mode,
                    hidden = excluded.hidden,
                    wifi_qr_payload = excluded.wifi_qr_payload,
                    active = 1
                """,
                (
                    timer_id,
                    router_id,
                    ssid_index,
                    ssid,
                    enabled_at.isoformat(),
                    expires_at.isoformat(),
                    security_mode,
                    1 if hidden else 0,
                    wifi_qr_payload,
                ),
            )
            conn.commit()
    return {
        "id": timer_id,
        "router_id": router_id,
        "ssid_index": ssid_index,
        "ssid": ssid,
        "enabled_at": enabled_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "security_mode": security_mode,
        "hidden": hidden,
        "wifi_qr_payload": wifi_qr_payload,
        "active": True,
    }


def list_guest_timers(
    *,
    active_only: bool = True,
    data_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Return persisted Guest Wi-Fi timers."""
    init_registry(data_dir)
    query = "SELECT * FROM guest_wifi_timers"
    if active_only:
        query += " WHERE active = 1"
    query += " ORDER BY expires_at ASC"
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            rows = conn.execute(query).fetchall()
            return [
                {
                    "id": row["id"],
                    "router_id": row["router_id"],
                    "ssid_index": int(row["ssid_index"]),
                    "ssid": row["ssid"],
                    "enabled_at": row["enabled_at"],
                    "expires_at": row["expires_at"],
                    "security_mode": row["security_mode"],
                    "hidden": bool(row["hidden"]),
                    "wifi_qr_payload": row["wifi_qr_payload"],
                    "active": bool(row["active"]),
                }
                for row in rows
            ]


def deactivate_guest_timer(
    router_id: str,
    ssid_index: int,
    *,
    data_dir: Path | None = None,
) -> None:
    """Mark a Guest Wi-Fi timer inactive."""
    init_registry(data_dir)
    timer_id = f"{router_id}:{ssid_index}"
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            conn.execute("UPDATE guest_wifi_timers SET active = 0 WHERE id = ?", (timer_id,))
            conn.commit()


def upsert_idle_reboot_job(
    *,
    router_id: str,
    status: str,
    threshold_kbps: float,
    sustain_seconds: int,
    max_wait_minutes: int,
    created_at: datetime,
    expires_at: datetime,
    idle_since: datetime | None = None,
    current_kbps: float | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Create or replace a Smart Idle Reboot job for router_id."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            conn.execute(
                """
                INSERT INTO idle_reboot_jobs (
                    router_id, status, threshold_kbps, sustain_seconds, max_wait_minutes,
                    created_at, expires_at, idle_since, current_kbps
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(router_id) DO UPDATE SET
                    status = excluded.status,
                    threshold_kbps = excluded.threshold_kbps,
                    sustain_seconds = excluded.sustain_seconds,
                    max_wait_minutes = excluded.max_wait_minutes,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at,
                    idle_since = excluded.idle_since,
                    current_kbps = excluded.current_kbps
                """,
                (
                    router_id,
                    status,
                    threshold_kbps,
                    sustain_seconds,
                    max_wait_minutes,
                    created_at.isoformat(),
                    expires_at.isoformat(),
                    idle_since.isoformat() if idle_since else None,
                    current_kbps,
                ),
            )
            conn.commit()
    return get_idle_reboot_job(router_id, data_dir=data_dir) or {}


def update_idle_reboot_state(
    router_id: str,
    *,
    status: str | None = None,
    idle_since: datetime | None = None,
    clear_idle_since: bool = False,
    current_kbps: float | None = None,
    data_dir: Path | None = None,
) -> None:
    """Update runtime status/idle tracking fields for an idle reboot job."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            row = conn.execute("SELECT * FROM idle_reboot_jobs WHERE router_id = ?", (router_id,)).fetchone()
            if row is None:
                return
            next_status = status if status is not None else row["status"]
            next_idle_since = None if clear_idle_since else (idle_since.isoformat() if idle_since else row["idle_since"])
            next_kbps = current_kbps if current_kbps is not None else row["current_kbps"]
            conn.execute(
                "UPDATE idle_reboot_jobs SET status = ?, idle_since = ?, current_kbps = ? WHERE router_id = ?",
                (next_status, next_idle_since, next_kbps, router_id),
            )
            conn.commit()


def get_idle_reboot_job(router_id: str, *, data_dir: Path | None = None) -> dict[str, Any] | None:
    """Fetch a single idle reboot job row."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            row = conn.execute("SELECT * FROM idle_reboot_jobs WHERE router_id = ?", (router_id,)).fetchone()
            if row is None:
                return None
            return {
                "router_id": row["router_id"],
                "status": row["status"],
                "threshold_kbps": float(row["threshold_kbps"]),
                "sustain_seconds": int(row["sustain_seconds"]),
                "max_wait_minutes": int(row["max_wait_minutes"]),
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "idle_since": row["idle_since"],
                "current_kbps": row["current_kbps"],
            }


def list_idle_reboot_jobs(*, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return all idle reboot jobs."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            rows = conn.execute("SELECT * FROM idle_reboot_jobs ORDER BY created_at DESC").fetchall()
            return [
                {
                    "router_id": row["router_id"],
                    "status": row["status"],
                    "threshold_kbps": float(row["threshold_kbps"]),
                    "sustain_seconds": int(row["sustain_seconds"]),
                    "max_wait_minutes": int(row["max_wait_minutes"]),
                    "created_at": row["created_at"],
                    "expires_at": row["expires_at"],
                    "idle_since": row["idle_since"],
                    "current_kbps": row["current_kbps"],
                }
                for row in rows
            ]


def get_last_scheduled_backups(*, data_dir: Path | None = None) -> dict[str, str]:
    """Return {router_id: last_backup_at_iso} for scheduled backups."""
    init_registry(data_dir)
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            rows = conn.execute("SELECT router_id, last_backup_at FROM scheduled_backup_runs").fetchall()
            return {row["router_id"]: row["last_backup_at"] for row in rows}


def record_scheduled_backup(
    router_id: str,
    backup_id: str | None,
    *,
    when: datetime | None = None,
    data_dir: Path | None = None,
) -> None:
    """Record the completion timestamp of a scheduled config backup."""
    init_registry(data_dir)
    ts = (when or datetime.now(timezone.utc)).isoformat()
    with _DB_LOCK:
        with _connect(data_dir) as conn:
            conn.execute(
                """
                INSERT INTO scheduled_backup_runs (router_id, last_backup_at, last_backup_id)
                VALUES (?, ?, ?)
                ON CONFLICT(router_id) DO UPDATE SET
                    last_backup_at = excluded.last_backup_at,
                    last_backup_id = excluded.last_backup_id
                """,
                (router_id, ts, backup_id),
            )
            conn.commit()
