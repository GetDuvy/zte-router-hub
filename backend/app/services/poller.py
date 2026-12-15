"""Background poller and 60-sample rolling telemetry ring buffer."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any, Callable
from urllib.parse import urlparse

from app.errors import ErrorCode, ZteHubError
from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
    PonMetrics,
    RouterConfigItem,
    RouterStatus,
    SessionState,
    ThroughputSample,
    WanSummary,
    WifiConfig,
)
from app.zte.client import BaseZteClient

logger = logging.getLogger(__name__)


@dataclass
class RouterCacheState:
    """Cached telemetry, module snapshots, and rolling history for a router."""

    history: deque[ThroughputSample] = field(default_factory=lambda: deque(maxlen=60))
    prev_rx_bytes: int | None = None
    prev_tx_bytes: int | None = None
    prev_poll_at: datetime | None = None
    status: RouterStatus | None = None
    pon: PonMetrics | None = None
    wifi: WifiConfig | None = None
    devices: list[ConnectedDevice] = field(default_factory=list)
    dhcp: DhcpConfig | None = None
    wan: WanSummary | None = None
    blocked_macs: list[str] = field(default_factory=list)
    router_macs: list[str] = field(default_factory=list)
    paused: bool = False


class RouterPoller:
    """Manages periodic background polling and per-router ring buffers."""

    def __init__(
        self,
        get_router_configs: Callable[[], list[RouterConfigItem]],
        get_client: Callable[[str], BaseZteClient],
        is_danger_zone_unlocked: Callable[[], bool],
        poll_interval_seconds: int = 10,
        on_devices_polled: Callable[[], Any] | None = None,
    ) -> None:
        self._get_router_configs = get_router_configs
        self._get_client = get_client
        self._is_danger_zone_unlocked = is_danger_zone_unlocked
        self.poll_interval_seconds = max(1, int(poll_interval_seconds))
        self._on_devices_polled = on_devices_polled
        self._states: dict[str, RouterCacheState] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._poll_locks: dict[str, asyncio.Lock] = {}

    def get_state(self, router_id: str) -> RouterCacheState:
        """Return or initialize cache state for a router."""
        if router_id not in self._states:
            self._states[router_id] = RouterCacheState()
        return self._states[router_id]

    def _get_lock(self, router_id: str) -> asyncio.Lock:
        if router_id not in self._poll_locks:
            self._poll_locks[router_id] = asyncio.Lock()
        return self._poll_locks[router_id]

    def is_any_paused(self) -> bool:
        """Return True when at least one enabled router has polling paused."""
        configs = self._get_router_configs()
        enabled_ids = [c.id for c in configs if c.enabled]
        if not enabled_ids:
            return False
        return any(self.get_state(rid).paused for rid in enabled_ids)

    def set_paused(self, router_ids: list[str], paused: bool) -> None:
        """Update pause flag on target routers and sync cached SessionState."""
        for rid in router_ids:
            state = self.get_state(rid)
            state.paused = paused
            if state.status is not None:
                session = state.status.session.model_copy(
                    update={
                        "paused": paused,
                        "state": "paused" if paused else "idle",
                    }
                )
                state.status = state.status.model_copy(update={"session": session})

    async def start(self) -> None:
        """Perform an immediate initial poll and start the periodic loop."""
        self._stop_event.clear()
        await self.poll_all()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop(), name="zte-router-poller")

    async def stop(self) -> None:
        """Cancel the background poller task cleanly."""
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _run_loop(self) -> None:
        """Sleep for poll_interval_seconds and poll all active routers."""
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.poll_interval_seconds,
                )
                break
            except asyncio.TimeoutError:
                await self.poll_all()

    async def poll_all(self, force: bool = False) -> None:
        """Poll all enabled, unpaused routers concurrently."""
        configs = [c for c in self._get_router_configs() if c.enabled]
        if not configs:
            return
        tasks = [
            self.poll_router(cfg, force=force)
            for cfg in configs
            if force or not self.get_state(cfg.id).paused
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
            if self._on_devices_polled is not None:
                try:
                    res = self._on_devices_polled()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as exc:
                    logger.debug("Post-poll hook error ignored: %s", exc)

    async def poll_router(
        self,
        cfg: RouterConfigItem,
        *,
        force: bool = False,
        raise_on_error: bool = False,
    ) -> RouterStatus:
        """Poll a single router, update caches, and append a ThroughputSample."""
        state = self.get_state(cfg.id)
        if state.paused and not force:
            if state.status is not None:
                return state.status
            raise ZteHubError(
                code=ErrorCode.POLLING_PAUSED,
                message=f"Polling is paused for router '{cfg.id}'.",
                status_code=409,
                router_id=cfg.id,
            )

        lock = self._get_lock(cfg.id)
        async with lock:
            client = self._get_client(cfg.id)
            now = datetime.now(timezone.utc)
            try:
                raw_status = await client.get_status()
                pon = await client.get_pon_metrics()
                wifi = await client.get_wifi_config()
                devices = await client.get_connected_devices()
                dhcp = await client.get_dhcp_config()
                wan = await client.get_wan_summary(
                    danger_zone_unlocked=self._is_danger_zone_unlocked()
                )
                blocked_macs = [m.strip().upper() for m in await client.get_blocked_macs()]
                session = await client.get_session_state()

                rx_bytes = int(raw_status.get("rx_bytes", 0) or 0)
                tx_bytes = int(raw_status.get("tx_bytes", 0) or 0)
                rx_bps, tx_bps = self._compute_rates(state, rx_bytes, tx_bytes, now)

                cpu_percent = float(raw_status.get("cpu_percent", 0.0) or 0.0)
                ram_percent = float(raw_status.get("ram_percent", 0.0) or 0.0)

                state.history.append(
                    ThroughputSample(
                        timestamp=now,
                        rx_bps=rx_bps,
                        tx_bps=tx_bps,
                        cpu_percent=cpu_percent,
                        ram_percent=ram_percent,
                        pon_rx_dbm=pon.rx_power_dbm if pon.supported else None,
                    )
                )

                topology_warning: str | None = None
                if cfg.role == "secondary_ap" and dhcp.enabled:
                    topology_warning = (
                        f"Secondary AP '{cfg.name}' ({cfg.id}) has DHCP server enabled; "
                        "disable DHCP on secondary AP to prevent subnet conflicts."
                    )

                capabilities: dict[str, bool] = dict(raw_status.get("capabilities", {}))
                capabilities.setdefault("pon", pon.supported)
                state.router_macs = [
                    str(m).strip().upper()
                    for m in (raw_status.get("router_macs") or [])
                    if str(m).strip()
                ]

                non_uplink_devices = self._filter_non_uplink_devices(cfg.id, devices)
                wifi = self._reconcile_wifi_client_counts(wifi, non_uplink_devices)

                status = RouterStatus(
                    router_id=cfg.id,
                    name=cfg.name,
                    model=cfg.model,
                    role=cfg.role,
                    base_url=cfg.base_url,
                    online=bool(raw_status.get("online", True)),
                    firmware_version=str(raw_status.get("firmware_version", "") or ""),
                    hardware_version=raw_status.get("hardware_version"),
                    serial_number=raw_status.get("serial_number"),
                    uptime_seconds=int(raw_status.get("uptime_seconds", 0) or 0),
                    cpu_percent=cpu_percent,
                    ram_percent=ram_percent,
                    wan_ip=raw_status.get("wan_ip") or wan.wan_ip,
                    wan_status=raw_status.get("wan_status"),
                    rx_bytes=rx_bytes,
                    tx_bytes=tx_bytes,
                    rx_bps=rx_bps,
                    tx_bps=tx_bps,
                    connected_clients_count=len(non_uplink_devices),
                    dhcp_server_enabled=dhcp.enabled,
                    topology_warning=topology_warning,
                    has_credentials=cfg.has_credentials,
                    pon=pon,
                    session=session,
                    history=list(state.history),
                    capabilities=capabilities,
                )

                state.status = status
                state.pon = pon
                state.wifi = wifi
                state.devices = devices
                state.dhcp = dhcp
                state.wan = wan
                state.blocked_macs = blocked_macs
                return status

            except Exception as exc:
                logger.warning("Polling failed for router %s: %s", cfg.id, exc)
                if raise_on_error:
                    if isinstance(exc, ZteHubError):
                        raise
                    raise ZteHubError(
                        code=ErrorCode.ROUTER_UNREACHABLE,
                        message=f"Failed to poll router '{cfg.id}': {exc}",
                        status_code=503,
                        router_id=cfg.id,
                    ) from exc

                try:
                    session = await client.get_session_state()
                except Exception:
                    session = SessionState(
                        state="error",
                        paused=state.paused,
                        last_error_code=(
                            exc.code.value
                            if isinstance(exc, ZteHubError)
                            else ErrorCode.ROUTER_UNREACHABLE.value
                        ),
                    )

                fallback_pon = state.pon or PonMetrics(supported=(cfg.role == "primary_ont"))
                offline_status = RouterStatus(
                    router_id=cfg.id,
                    name=cfg.name,
                    model=cfg.model,
                    role=cfg.role,
                    base_url=cfg.base_url,
                    online=False,
                    has_credentials=cfg.has_credentials,
                    pon=fallback_pon,
                    session=session,
                    history=list(state.history),
                )
                state.status = offline_status
                return offline_status

    @staticmethod
    def _compute_rates(
        state: RouterCacheState,
        rx_bytes: int,
        tx_bytes: int,
        now: datetime,
    ) -> tuple[float, float]:
        """Calculate rx_bps and tx_bps from consecutive counter readings."""
        if state.prev_rx_bytes is not None and state.prev_tx_bytes is not None and state.prev_poll_at is not None:
            elapsed = max((now - state.prev_poll_at).total_seconds(), 0.1)
            delta_rx = max(0, rx_bytes - state.prev_rx_bytes)
            delta_tx = max(0, tx_bytes - state.prev_tx_bytes)
            rx_bps = round((delta_rx * 8.0) / elapsed, 2)
            tx_bps = round((delta_tx * 8.0) / elapsed, 2)
        else:
            rx_bps = 0.0
            tx_bps = 0.0

        state.prev_rx_bytes = rx_bytes
        state.prev_tx_bytes = tx_bytes
        state.prev_poll_at = now
        return rx_bps, tx_bps

    def _filter_non_uplink_devices(
        self,
        router_id: str,
        devices: list[ConnectedDevice],
    ) -> list[ConnectedDevice]:
        peer_ips: set[str] = set()
        peer_macs: set[str] = set()
        for cfg in self._get_router_configs():
            if cfg.id == router_id:
                continue
            host = (urlparse(cfg.base_url).hostname or "").strip()
            if host:
                peer_ips.add(host)
            peer_state = self._states.get(cfg.id)
            if peer_state is not None:
                peer_macs.update(peer_state.router_macs)
        return [
            d
            for d in devices
            if d.device_role != "router_uplink"
            and (not d.ip or d.ip not in peer_ips)
            and (d.mac.strip().upper() not in peer_macs)
        ]

    @staticmethod
    def _reconcile_wifi_client_counts(
        wifi: WifiConfig,
        devices: list[ConnectedDevice],
    ) -> WifiConfig:
        updated_ssids = []
        for ssid_item in wifi.ssids:
            target_conn = "wifi_5" if ssid_item.band == "5GHz" else "wifi_24"
            ap_tag = f"DEV.WIFI.AP{ssid_item.index}"
            ssid_cf = ssid_item.ssid.strip().casefold()
            count = 0
            for dev in devices:
                if not dev.active or dev.device_role == "router_uplink":
                    continue
                if dev.connection_type != target_conn:
                    continue
                dev_ssid = (dev.ssid or "").strip().casefold()
                iface = (dev.interface_label or "").strip().upper()
                if dev_ssid:
                    if dev_ssid == ssid_cf:
                        count += 1
                elif iface == ap_tag:
                    count += 1
            updated_ssids.append(ssid_item.model_copy(update={"associated_clients": count}))
        return wifi.model_copy(update={"ssids": updated_ssids})
