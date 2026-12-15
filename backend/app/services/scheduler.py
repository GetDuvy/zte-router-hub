"""Background automation scheduler for Guest Wi-Fi timers, Smart Idle Reboot, and weekly backups."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import TYPE_CHECKING

from app.core.device_registry import (
    deactivate_guest_timer,
    get_last_scheduled_backups,
    list_guest_timers,
    list_idle_reboot_jobs,
    record_scheduled_backup,
    update_idle_reboot_state,
)
from app.schemas import WifiUpdateRequest
from app.services.config_backup import prune_router_backups, save_backup_file

if TYPE_CHECKING:
    from app.services.router_manager import RouterManager

logger = logging.getLogger(__name__)


class HubScheduler:
    """Periodic background task handling persisted Guest Wi-Fi expiry, idle reboots, and weekly backups."""

    def __init__(self, manager: RouterManager, tick_seconds: float = 10.0) -> None:
        self._manager = manager
        self.tick_seconds = max(1.0, float(tick_seconds))
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._stop_event.clear()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop(), name="zte-hub-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.tick_seconds)
                break
            except asyncio.TimeoutError:
                await self.run_once()

    async def run_once(self, now: datetime | None = None) -> None:
        """Execute one scheduler pass for guest Wi-Fi expiry, idle reboots, and weekly backups."""
        current_time = now or datetime.now(timezone.utc)
        await self._process_guest_wifi_timers(current_time)
        await self._process_idle_reboots(current_time)
        await self._process_weekly_backups(current_time)

    async def _process_guest_wifi_timers(self, now: datetime) -> None:
        data_dir = self._manager.settings.data_dir
        timers = list_guest_timers(active_only=True, data_dir=data_dir)
        for timer in timers:
            try:
                expires_at = datetime.fromisoformat(timer["expires_at"])
            except ValueError:
                continue
            if expires_at > now:
                continue

            rid = timer["router_id"]
            ssid_idx = int(timer["ssid_index"])
            try:
                if self._manager.poller.get_state(rid).paused:
                    continue
                client = self._manager.get_client(rid)
                updated_wifi = await client.update_wifi_config(
                    WifiUpdateRequest(ssid_index=ssid_idx, ssid_enabled=False, confirm=True)
                )
                self._manager.poller.get_state(rid).wifi = updated_wifi
                deactivate_guest_timer(rid, ssid_idx, data_dir=data_dir)
                self._manager._write_audit(
                    actor="system",
                    router_id=rid,
                    action="guest_wifi.auto_disabled",
                    status="ok",
                    after={"ssid_index": ssid_idx, "ssid": timer["ssid"], "ssid_enabled": False},
                    message=f"Guest Wi-Fi '{timer['ssid']}' (SSID {ssid_idx}) auto-disabled after timer expiry",
                )
            except Exception as exc:
                logger.warning("Failed to auto-disable guest Wi-Fi %s:%s: %s", rid, ssid_idx, exc)
                self._manager._write_audit(
                    actor="system",
                    router_id=rid,
                    action="guest_wifi.auto_disabled",
                    status="error",
                    message=f"Failed to auto-disable guest Wi-Fi {rid}:{ssid_idx}: {exc}",
                )

    async def _process_idle_reboots(self, now: datetime) -> None:
        data_dir = self._manager.settings.data_dir
        jobs = list_idle_reboot_jobs(data_dir=data_dir)
        for job in jobs:
            if job["status"] != "waiting":
                continue
            rid = job["router_id"]
            try:
                expires_at = datetime.fromisoformat(job["expires_at"])
            except ValueError:
                expires_at = now

            if now > expires_at:
                update_idle_reboot_state(rid, status="timed_out", clear_idle_since=True, data_dir=data_dir)
                self._manager._write_audit(
                    actor="system",
                    router_id=rid,
                    action="reboot.idle_timed_out",
                    status="error",
                    message=f"Smart idle reboot timed out on {rid} after {job['max_wait_minutes']}m",
                )
                continue

            state = self._manager.poller.get_state(rid)
            if state.paused or state.status is None or not state.status.online:
                continue

            total_kbps = round(((state.status.rx_bps + state.status.tx_bps) / 8.0) / 1024.0, 2)
            threshold_kbps = float(job["threshold_kbps"])
            sustain_seconds = int(job["sustain_seconds"])

            if total_kbps <= threshold_kbps:
                idle_since_raw = job.get("idle_since")
                if idle_since_raw:
                    idle_since = datetime.fromisoformat(idle_since_raw)
                else:
                    idle_since = now
                    update_idle_reboot_state(rid, idle_since=idle_since, current_kbps=total_kbps, data_dir=data_dir)

                elapsed = (now - idle_since).total_seconds()
                if elapsed >= sustain_seconds:
                    update_idle_reboot_state(rid, status="rebooting", current_kbps=total_kbps, data_dir=data_dir)
                    try:
                        await self._manager.get_client(rid).reboot()
                        update_idle_reboot_state(rid, status="completed", current_kbps=total_kbps, data_dir=data_dir)
                        self._manager._write_audit(
                            actor="system",
                            router_id=rid,
                            action="reboot.idle_triggered",
                            status="ok",
                            after={"traffic_kbps": total_kbps, "threshold_kbps": threshold_kbps},
                            message=f"Smart idle reboot executed on {rid} (traffic {total_kbps} KB/s <= {threshold_kbps} KB/s)",
                        )
                    except Exception as exc:
                        update_idle_reboot_state(rid, status="waiting", current_kbps=total_kbps, data_dir=data_dir)
                        logger.warning("Smart idle reboot execution failed on %s: %s", rid, exc)
                else:
                    update_idle_reboot_state(rid, current_kbps=total_kbps, data_dir=data_dir)
            else:
                update_idle_reboot_state(rid, clear_idle_since=True, current_kbps=total_kbps, data_dir=data_dir)

    async def _process_weekly_backups(self, now: datetime) -> None:
        cfg_backups = self._manager.settings.backups
        if not cfg_backups.auto_weekly_enabled:
            return

        data_dir = self._manager.settings.data_dir
        last_runs = get_last_scheduled_backups(data_dir=data_dir)
        interval = timedelta(days=max(1, int(cfg_backups.interval_days)))
        retention = max(1, int(cfg_backups.retention_per_router))

        for cfg in self._manager.get_router_configs():
            if not cfg.enabled:
                continue
            if self._manager.poller.get_state(cfg.id).paused:
                continue
            last_iso = last_runs.get(cfg.id)
            if last_iso:
                try:
                    last_dt = datetime.fromisoformat(last_iso)
                    if (now - last_dt) < interval:
                        continue
                except ValueError:
                    pass
            try:
                client = self._manager.get_client(cfg.id)
                filename, raw_bytes = await client.download_config_backup()
                saved = save_backup_file(
                    router_id=cfg.id,
                    filename=filename,
                    data=raw_bytes,
                    data_dir=data_dir,
                    decrypt_xml=False,
                )
                pruned = prune_router_backups(cfg.id, keep=retention, data_dir=data_dir)
                record_scheduled_backup(cfg.id, saved.backup_id, when=now, data_dir=data_dir)
                self._manager._write_audit(
                    actor="system",
                    router_id=cfg.id,
                    action="backup.scheduled",
                    status="ok",
                    after={"backup_id": saved.backup_id, "pruned": pruned, "retention": retention},
                    message=f"Scheduled config backup saved for {cfg.id} ({saved.backup_id})",
                )
            except Exception as exc:
                logger.warning("Scheduled backup failed for %s: %s", cfg.id, exc)
