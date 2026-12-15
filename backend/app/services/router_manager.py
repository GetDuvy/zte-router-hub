"""Central coordinator for router clients, polling, deduplication, and metadata."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import logging
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.config import HubConfig, RouterEntry, load_config, save_automation_config, save_router_update
from app.core.audit import read_audit_entries, write_audit_entry
from app.core.credentials import get_password, has_credentials, redact_secrets, set_password
from app.core.device_registry import (
    deactivate_guest_timer,
    get_idle_reboot_job,
    get_known_devices_map,
    get_last_scheduled_backups,
    init_registry,
    list_guest_timers,
    list_idle_reboot_jobs,
    list_unknown_devices as registry_list_unknown,
    record_seen_devices,
    set_device_trust,
    update_idle_reboot_state,
    upsert_guest_timer,
    upsert_idle_reboot_job,
)
from app.core.oui import lookup_oui_vendor
from app.core.safety import check_write_guard
from app.core.snapshots import compute_diff_lines, list_snapshots, load_snapshot, save_snapshot
from app.errors import ErrorCode, ZteHubError
from app.schemas import (
    AuditEntry,
    AutomationConfig,
    AutomationConfigUpdate,
    BackupRequest,
    ConnectedDevice,
    DeviceNicknameUpdate,
    DhcpConfig,
    DhcpLease,
    DhcpUpdateRequest,
    DmzConfig,
    DmzUpdateRequest,
    DnsConfig,
    DnsUpdateRequest,
    GuestWifiEnableRequest,
    GuestWifiTimer,
    HealthResponse,
    IdleRebootJob,
    IdleRebootRequest,
    MacFilterRequest,
    MergedDeviceList,
    NetworkHealthAuditResponse,
    NetworkTopologyResponse,
    ParentalControlRequest,
    ParentalControlRule,
    PonMetrics,
    PortForwardRequest,
    PortForwardRule,
    RebootRequest,
    RouterConfigItem,
    RouterConfigUpdate,
    RouterStatus,
    SnapshotDiffResponse,
    SnapshotMeta,
    StaticLeaseRequest,
    StoredBackupItem,
    TopologyEdge,
    TopologyNode,
    UnknownDeviceRecord,
    WanSummary,
    WifiChannelRecommendationsResponse,
    WifiConfig,
    WifiQrResponse,
    WifiScanResponse,
    WifiUpdateRequest,
    WriteGuard,
    WriteResult,
)
from app.services.config_backup import get_capabilities, list_backups as list_stored_backups, save_backup_file
from app.services.health_auditor import audit_network_health as compute_network_health_audit
from app.services.poller import RouterPoller
from app.services.scheduler import HubScheduler
from app.services.wifi_scanner import (
    WifiScannerService,
    extract_channel_number,
    load_bssid_labels,
    save_bssid_label,
    score_and_recommend_channels,
)
from app.zte.client import BaseZteClient, LiveZteClient
from app.zte.xml_parser import is_generic_interface_placeholder

logger = logging.getLogger(__name__)


class RouterManager:
    """Manages router clients, background polling, device merging, and config."""

    def __init__(self, settings: HubConfig | None = None) -> None:
        self.settings = settings or load_config()
        self.clients: dict[str, BaseZteClient] = {}
        self._devices_file: Path = self.settings.data_dir / "devices.json"
        self._started = False
        self._webhook_tasks: set[asyncio.Task[None]] = set()
        init_registry(self.settings.data_dir)

        self._init_clients()
        self.poller = RouterPoller(
            get_router_configs=self.get_router_configs,
            get_client=self.get_client,
            is_danger_zone_unlocked=lambda: bool(self.settings.safety.allow_danger_zone_writes),
            poll_interval_seconds=self.settings.poll_interval_seconds,
            on_devices_polled=self._on_poller_devices_updated,
        )
        self.scheduler = HubScheduler(self)
        self.wifi_scanner = WifiScannerService(mock_mode=self.settings.mock_mode)

    def _init_clients(self) -> None:
        """Instantiate MockZteClient or LiveZteClient for each configured router."""
        for router_cfg in self.settings.routers:
            if router_cfg.id not in self.clients:
                self.clients[router_cfg.id] = self._build_client(router_cfg)

    def _make_password_provider(self, router_id: str) -> Callable[[], str]:
        data_dir = self.settings.data_dir

        def _provider() -> str:
            return get_password(router_id, data_dir=data_dir) or ""

        return _provider

    def _build_client(self, router_cfg: RouterEntry | RouterConfigItem) -> BaseZteClient:
        if self.settings.mock_mode:
            try:
                from app.zte.mock_client import MockZteClient
            except ModuleNotFoundError as exc:
                raise ZteHubError(
                    code=ErrorCode.UNSUPPORTED_TAG,
                    message="Mock mode is unavailable because mock_client has been stripped.",
                    status_code=501,
                    router_id=router_cfg.id,
                ) from exc
            return MockZteClient(
                router_id=router_cfg.id,
                router_name=router_cfg.name,
                model=router_cfg.model,
                base_url=router_cfg.base_url,
                username=router_cfg.username,
            )
        return LiveZteClient(
            router_id=router_cfg.id,
            router_name=router_cfg.name,
            model=router_cfg.model,
            base_url=router_cfg.base_url,
            username=router_cfg.username,
            password_provider=self._make_password_provider(router_cfg.id),
            timeout_seconds=10.0,
        )

    def get_router_configs(self) -> list[RouterConfigItem]:
        """Return configured routers with live credential availability."""
        items: list[RouterConfigItem] = []
        for router_cfg in self.settings.routers:
            has_creds = (
                True
                if self.settings.mock_mode
                else has_credentials(router_cfg.id, data_dir=self.settings.data_dir)
            )
            items.append(
                RouterConfigItem(
                    id=router_cfg.id,
                    name=router_cfg.name,
                    model=router_cfg.model,
                    role=router_cfg.role,
                    base_url=router_cfg.base_url,
                    username=router_cfg.username,
                    enabled=router_cfg.enabled,
                    has_credentials=has_creds,
                )
            )
        return items

    def get_router_config(self, router_id: str) -> RouterConfigItem:
        """Return a single RouterConfigItem or raise ROUTER_NOT_FOUND."""
        for cfg in self.get_router_configs():
            if cfg.id == router_id:
                return cfg
        raise ZteHubError(
            code=ErrorCode.ROUTER_NOT_FOUND,
            message=f"Router '{router_id}' is not configured.",
            status_code=404,
            router_id=router_id,
        )

    def get_client(self, router_id: str) -> BaseZteClient:
        """Return the active client for router_id or raise ROUTER_NOT_FOUND."""
        if router_id not in self.clients:
            cfg = self.get_router_config(router_id)
            self.clients[router_id] = self._build_client(cfg)
        return self.clients[router_id]

    async def start(self) -> None:
        """Start background polling and automation scheduler when not already started."""
        if self._started:
            return
        self._started = True
        await self.poller.start()
        await self.scheduler.start()

    async def stop(self) -> None:
        """Stop scheduler, background polling, and cleanly log out / close all router clients."""
        await self.scheduler.stop()
        await self.poller.stop()
        for task in list(self._webhook_tasks):
            if not task.done():
                task.cancel()
        self._webhook_tasks.clear()
        for client in self.clients.values():
            try:
                await client.logout()
            except Exception as exc:
                logger.debug("Ignoring logout error on shutdown: %s", exc)
            try:
                await client.close()
            except Exception as exc:
                logger.debug("Ignoring close error on shutdown: %s", exc)
        self._started = False

    def get_health(self) -> HealthResponse:
        """Return current service health and safety status."""
        return HealthResponse(
            status="ok",
            mock_mode=self.settings.mock_mode,
            polling_paused=self.poller.is_any_paused(),
            poll_interval_seconds=self.settings.poll_interval_seconds,
            version="0.1.0",
            danger_zone_writes_allowed=bool(self.settings.safety.allow_danger_zone_writes),
        )

    async def list_routers(self) -> list[RouterStatus]:
        """Return latest status for all enabled routers."""
        results: list[RouterStatus] = []
        for cfg in self.get_router_configs():
            if not cfg.enabled:
                continue
            status = await self.get_router_status(cfg.id, fresh=False)
            results.append(status)
        return results

    async def get_router_status(self, router_id: str, fresh: bool = False) -> RouterStatus:
        """Return cached or fresh RouterStatus."""
        cfg = self.get_router_config(router_id)
        state = self.poller.get_state(router_id)
        if fresh:
            if state.paused:
                raise ZteHubError(
                    code=ErrorCode.POLLING_PAUSED,
                    message=f"Polling is paused for router '{router_id}'. Resume polling first.",
                    status_code=409,
                    router_id=router_id,
                )
            status = await self.poller.poll_router(cfg, force=True, raise_on_error=True)
            return self._reconcile_status_client_count(status)

        if state.status is not None:
            reconciled = state.status.model_copy(update={"has_credentials": cfg.has_credentials})
            return self._reconcile_status_client_count(reconciled)

        if state.paused:
            raise ZteHubError(
                code=ErrorCode.POLLING_PAUSED,
                message=f"Polling is paused for router '{router_id}' and no cached data exists.",
                status_code=409,
                router_id=router_id,
            )
        status = await self.poller.poll_router(cfg, raise_on_error=True)
        return self._reconcile_status_client_count(status)

    async def get_pon_metrics(self, router_id: str, fresh: bool = False) -> PonMetrics:
        """Return cached or fresh GPON optical metrics."""
        cfg = self.get_router_config(router_id)
        state = self.poller.get_state(router_id)
        if fresh:
            self._ensure_not_paused(router_id)
            pon = await self.get_client(cfg.id).get_pon_metrics()
            state.pon = pon
            return pon
        if state.pon is not None:
            return state.pon
        self._ensure_not_paused(router_id)
        pon = await self.get_client(cfg.id).get_pon_metrics()
        state.pon = pon
        return pon

    async def get_wifi_config(self, router_id: str, fresh: bool = False) -> WifiConfig:
        """Return cached or fresh Wi-Fi configuration with reconciled SSID client counts."""
        cfg = self.get_router_config(router_id)
        state = self.poller.get_state(router_id)
        if fresh:
            self._ensure_not_paused(router_id)
            wifi = await self.get_client(cfg.id).get_wifi_config()
            state.wifi = wifi
        elif state.wifi is not None:
            wifi = state.wifi
        else:
            self._ensure_not_paused(router_id)
            wifi = await self.get_client(cfg.id).get_wifi_config()
            state.wifi = wifi

        merged_for_router = await self.get_merged_devices(router_id=router_id, include_uplinks=False)
        reconciled = self.poller._reconcile_wifi_client_counts(wifi, merged_for_router.devices)
        state.wifi = reconciled
        return reconciled

    async def get_wifi_qr(self, router_id: str, ssid_index: int) -> WifiQrResponse:
        """Fetch Wi-Fi QR payload for an SSID index."""
        cfg = self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        return await self.get_client(cfg.id).get_wifi_qr_secret(ssid_index)

    async def get_dhcp_config(self, router_id: str, fresh: bool = False) -> DhcpConfig:
        """Return cached or fresh DHCP configuration and leases."""
        cfg = self.get_router_config(router_id)
        state = self.poller.get_state(router_id)
        if fresh:
            self._ensure_not_paused(router_id)
            dhcp = await self.get_client(cfg.id).get_dhcp_config()
            state.dhcp = dhcp
            return dhcp
        if state.dhcp is not None:
            return state.dhcp
        self._ensure_not_paused(router_id)
        dhcp = await self.get_client(cfg.id).get_dhcp_config()
        state.dhcp = dhcp
        return dhcp

    async def get_wan_summary(self, router_id: str, fresh: bool = False) -> WanSummary:
        """Return cached or fresh read-only WAN Danger Zone summary."""
        cfg = self.get_router_config(router_id)
        state = self.poller.get_state(router_id)
        unlocked = bool(self.settings.safety.allow_danger_zone_writes)
        if fresh:
            self._ensure_not_paused(router_id)
            wan = await self.get_client(cfg.id).get_wan_summary(danger_zone_unlocked=unlocked)
            state.wan = wan
            return wan
        if state.wan is not None:
            return state.wan
        self._ensure_not_paused(router_id)
        wan = await self.get_client(cfg.id).get_wan_summary(danger_zone_unlocked=unlocked)
        state.wan = wan
        return wan

    async def pause_polling(
        self,
        router_id: str | None = None,
        actor: str = "ui",
    ) -> dict[str, Any]:
        """Pause background polling and cleanly log out active router sessions."""
        target_ids = self._resolve_target_ids(router_id)
        self.poller.set_paused(target_ids, True)

        for rid in target_ids:
            client = self.get_client(rid)
            session = await client.pause()
            state = self.poller.get_state(rid)
            if state.status is not None:
                state.status = state.status.model_copy(update={"session": session})

        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="polling.pause",
            status="ok",
            after={"paused": True, "routers": target_ids},
            message=f"Paused polling and logged out sessions for {', '.join(target_ids)}",
        )
        return {"paused": True, "routers": target_ids}

    async def resume_polling(
        self,
        router_id: str | None = None,
        actor: str = "ui",
    ) -> dict[str, Any]:
        """Resume background polling and perform an immediate refresh poll."""
        target_ids = self._resolve_target_ids(router_id)
        self.poller.set_paused(target_ids, False)

        for rid in target_ids:
            cfg = self.get_router_config(rid)
            client = self.get_client(rid)
            await client.resume()
            await self.poller.poll_router(cfg, force=True)

        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="polling.resume",
            status="ok",
            after={"paused": False, "routers": target_ids},
            message=f"Resumed polling for {', '.join(target_ids)}",
        )
        return {"paused": False, "routers": target_ids}

    async def get_merged_devices(
        self,
        search: str | None = None,
        router_id: str | None = None,
        band: str | None = None,
        status: str | None = None,
        include_uplinks: bool = False,
    ) -> MergedDeviceList:
        """Deduplicate clients across routers, enrich from primary DHCP, and label uplinks."""
        enabled_configs = [c for c in self.get_router_configs() if c.enabled]
        for cfg in enabled_configs:
            state = self.poller.get_state(cfg.id)
            if state.status is None and not state.paused:
                await self.poller.poll_router(cfg)

        ip_to_peer, mac_to_peer = self._build_peer_lookup(enabled_configs)

        dhcp_by_mac: dict[str, DhcpLease] = {}
        ordered_for_dhcp = sorted(
            enabled_configs,
            key=lambda c: 0 if c.role == "primary_ont" else 1,
        )
        for cfg in ordered_for_dhcp:
            dhcp_cfg = self.poller.get_state(cfg.id).dhcp
            if dhcp_cfg and (dhcp_cfg.enabled or cfg.role == "primary_ont"):
                for lease in dhcp_cfg.leases:
                    norm_mac = lease.mac.strip().upper()
                    if norm_mac and norm_mac not in dhcp_by_mac:
                        dhcp_by_mac[norm_mac] = lease

        blocked_by_mac: dict[str, list[str]] = {}
        sightings: dict[str, list[tuple[RouterConfigItem, ConnectedDevice]]] = {}

        for cfg in enabled_configs:
            state = self.poller.get_state(cfg.id)
            for b_mac in state.blocked_macs:
                norm_mac = b_mac.strip().upper()
                if norm_mac:
                    blocked_by_mac.setdefault(norm_mac, [])
                    if cfg.id not in blocked_by_mac[norm_mac]:
                        blocked_by_mac[norm_mac].append(cfg.id)

            for dev in state.devices:
                norm_mac = dev.mac.strip().upper()
                if not norm_mac:
                    continue
                sightings.setdefault(norm_mac, []).append((cfg, dev))

        metadata_map = self._load_device_metadata()
        merged: list[ConnectedDevice] = []

        for norm_mac, entries in sightings.items():
            seen_on: list[str] = []
            for cfg_item, _ in entries:
                if cfg_item.id not in seen_on:
                    seen_on.append(cfg_item.id)

            best_cfg, best_dev = max(entries, key=self._device_preference_key)
            lease = dhcp_by_mac.get(norm_mac)
            meta = metadata_map.get(norm_mac, {})

            resolved_ip = (lease.ip if lease and lease.ip else None) or best_dev.ip
            if not resolved_ip:
                for _, cand_dev in entries:
                    if cand_dev.ip:
                        resolved_ip = cand_dev.ip
                        break

            resolved_lease_exp = (
                lease.expires_seconds
                if lease and lease.expires_seconds is not None
                else best_dev.lease_expires_seconds
            )

            # Collect interface_label from best sighting or any sighting that has one
            interface_label = best_dev.interface_label
            if not interface_label:
                for _, cand_dev in entries:
                    if cand_dev.interface_label:
                        interface_label = cand_dev.interface_label
                        break
                    if is_generic_interface_placeholder(cand_dev.hostname):
                        interface_label = cand_dev.hostname.strip()
                        break

            # Detect peer router uplink (matched by configured router IP or router MAC)
            peer_match = mac_to_peer.get(norm_mac) or (ip_to_peer.get(resolved_ip) if resolved_ip else None)
            if peer_match is None:
                for _, cand_dev in entries:
                    if cand_dev.ip and cand_dev.ip in ip_to_peer:
                        peer_match = ip_to_peer[cand_dev.ip]
                        break

            if peer_match is not None and peer_match.id != best_cfg.id:
                device_role: str = "router_uplink"
                resolved_hostname = f"Uplink: {peer_match.name}"
            else:
                device_role = "client"
                resolved_hostname = self._resolve_clean_hostname(best_dev, lease, entries)

            merged.append(
                ConnectedDevice(
                    mac=norm_mac,
                    ip=resolved_ip,
                    hostname=resolved_hostname,
                    interface_label=interface_label,
                    device_role=device_role,  # type: ignore[arg-type]
                    vendor=lookup_oui_vendor(norm_mac),
                    nickname=meta.get("nickname"),
                    tags=list(meta.get("tags", [])),
                    router_id=best_cfg.id,
                    router_name=best_cfg.name,
                    connection_type=best_dev.connection_type,
                    ssid=best_dev.ssid,
                    rssi_dbm=best_dev.rssi_dbm,
                    link_rate_mbps=best_dev.link_rate_mbps,
                    active=best_dev.active,
                    blocked_on_routers=blocked_by_mac.get(norm_mac, []),
                    seen_on_routers=seen_on,
                    lease_expires_seconds=resolved_lease_exp,
                )
            )

        config_by_id = {c.id: c for c in enabled_configs}
        for norm_mac, blocking_routers in blocked_by_mac.items():
            if norm_mac in sightings:
                continue
            owner_id = blocking_routers[0]
            owner_cfg = config_by_id.get(owner_id)
            lease = dhcp_by_mac.get(norm_mac)
            meta = metadata_map.get(norm_mac, {})
            merged.append(
                ConnectedDevice(
                    mac=norm_mac,
                    ip=lease.ip if lease else None,
                    hostname=(lease.hostname if lease and not is_generic_interface_placeholder(lease.hostname) else ""),
                    vendor=lookup_oui_vendor(norm_mac),
                    nickname=meta.get("nickname"),
                    tags=list(meta.get("tags", [])),
                    router_id=owner_id,
                    router_name=owner_cfg.name if owner_cfg else owner_id,
                    connection_type="lan",
                    active=False,
                    blocked_on_routers=list(blocking_routers),
                    seen_on_routers=list(blocking_routers),
                    lease_expires_seconds=lease.expires_seconds if lease else None,
                )
            )

        records_by_mac = self._sync_registry_for_merged(merged)
        for dev in merged:
            rec = records_by_mac.get(dev.mac)
            if rec:
                dev.trusted = bool(rec.get("trusted", False))
                if not dev.vendor and rec.get("vendor"):
                    dev.vendor = rec["vendor"]
                try:
                    dev.first_seen = datetime.fromisoformat(rec["first_seen"])
                    dev.last_seen = datetime.fromisoformat(rec["last_seen"])
                except (KeyError, ValueError, TypeError):
                    pass

        filtered = self._filter_devices(
            merged,
            search=search,
            router_id=router_id,
            band=band,
            status=status,
        )
        uplink_count = sum(1 for d in filtered if d.device_role == "router_uplink")
        if not include_uplinks:
            filtered = [d for d in filtered if d.device_role != "router_uplink"]

        filtered.sort(
            key=lambda d: (
                d.device_role == "router_uplink",
                not d.active,
                d.router_id,
                (d.nickname or d.hostname or d.mac).lower(),
            )
        )

        client_rows = [d for d in filtered if d.device_role != "router_uplink"]
        return MergedDeviceList(
            total=len(filtered),
            online_count=sum(1 for d in client_rows if d.active),
            blocked_count=sum(1 for d in client_rows if d.blocked_on_routers),
            uplink_count=uplink_count,
            unknown_count=sum(1 for d in client_rows if not d.trusted),
            devices=filtered,
        )

    async def update_device_metadata(
        self,
        mac: str,
        payload: DeviceNicknameUpdate,
        actor: str = "ui",
    ) -> ConnectedDevice | dict[str, Any]:
        """Persist custom nickname and tags for a MAC address in data/devices.json."""
        norm_mac = mac.strip().upper()
        metadata = self._load_device_metadata()
        before = dict(metadata.get(norm_mac, {}))

        cleaned_tags = [t.strip() for t in payload.tags if t and t.strip()]
        cleaned_nickname = payload.nickname.strip() if payload.nickname else None
        after = {"nickname": cleaned_nickname, "tags": cleaned_tags}
        metadata[norm_mac] = after
        self._save_device_metadata(metadata)

        self._write_audit(
            actor=actor,
            router_id=None,
            action="device.metadata.update",
            status="ok",
            before={"mac": norm_mac, **before},
            after={"mac": norm_mac, **after},
            message=f"Updated metadata for {norm_mac}",
        )

        merged = await self.get_merged_devices()
        for dev in merged.devices:
            if dev.mac == norm_mac:
                return dev
        return {"mac": norm_mac, "nickname": cleaned_nickname, "tags": cleaned_tags}

    def update_router_config(
        self,
        router_id: str,
        update: RouterConfigUpdate,
        actor: str = "ui",
    ) -> RouterConfigItem:
        """Update non-secret router settings while preserving safety.allow_danger_zone_writes."""
        existing = self.get_router_config(router_id)
        updated_entry = save_router_update(
            router_id=router_id,
            update=update,
            data_dir=self.settings.data_dir,
        )
        self.settings = load_config(self.settings.data_dir)
        self.clients[router_id] = self._build_client(updated_entry)
        updated_item = self.get_router_config(router_id)

        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="config.router.update",
            status="ok",
            before=existing.model_dump(),
            after=updated_item.model_dump(),
            message=f"Updated configuration for {router_id}",
        )
        return updated_item

    def update_router_credentials(
        self,
        router_id: str,
        username: str | None,
        password: str,
        actor: str = "ui",
    ) -> dict[str, Any]:
        """Store router password securely in keyring/encrypted store and update username if given."""
        existing = self.get_router_config(router_id)
        resolved_username = username.strip() if username else existing.username
        if username and username.strip() != existing.username:
            save_router_update(
                router_id=router_id,
                update=RouterConfigUpdate(username=resolved_username),
                data_dir=self.settings.data_dir,
            )
            self.settings = load_config(self.settings.data_dir)

        backend_name = set_password(
            router_id=router_id,
            password=password,
            data_dir=self.settings.data_dir,
        )
        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="config.credentials.update",
            status="ok",
            after={"router_id": router_id, "username": resolved_username, "backend": backend_name},
            message=f"Updated credentials for {router_id} via {backend_name}",
        )
        return {
            "router_id": router_id,
            "has_credentials": True,
            "backend": backend_name,
        }

    def list_audit_entries(
        self,
        limit: int = 50,
        router_id: str | None = None,
        actor: str | None = None,
    ) -> list[AuditEntry]:
        """Return filtered audit entries from data/audit.jsonl."""
        return read_audit_entries(
            limit=limit,
            router_id=router_id,
            actor=actor,
            data_dir=self.settings.data_dir,
        )

    def list_snapshots(self, router_id: str | None = None) -> list[SnapshotMeta]:
        """Return saved module snapshot metadata."""
        return list_snapshots(router_id=router_id, data_dir=self.settings.data_dir)

    def get_backup_capabilities(self) -> dict[str, bool]:
        """Return backup capabilities including zcu availability."""
        return get_capabilities()

    async def get_port_forwards(self, router_id: str) -> list[PortForwardRule]:
        """Fetch active port forwarding rules for a router."""
        cfg = self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        return await self.get_client(cfg.id).get_port_forwards()

    async def get_dmz(self, router_id: str) -> DmzConfig:
        """Fetch DMZ host settings for a router."""
        cfg = self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        return await self.get_client(cfg.id).get_dmz_config()

    async def get_dns(self, router_id: str) -> DnsConfig:
        """Fetch local DNS server settings for a router."""
        cfg = self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        return await self.get_client(cfg.id).get_dns_config()

    async def get_parental_controls(self, router_id: str) -> list[ParentalControlRule]:
        """Fetch parental control schedule rules for a router."""
        cfg = self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        return await self.get_client(cfg.id).get_parental_controls()

    async def update_wifi_config(
        self,
        router_id: str,
        req: WifiUpdateRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Preview or apply Wi-Fi radio, band steering, and SSID changes."""

        async def _fetch_before() -> dict[str, Any]:
            current = await self.get_wifi_config(router_id, fresh=True)
            return current.model_dump(mode="json")

        def _preview_after(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            preview = WifiConfig.model_validate(before)
            warnings: list[str] = []
            if req.band_steering_enabled is not None:
                preview.band_steering_enabled = req.band_steering_enabled
            if req.band is not None:
                for radio in preview.radios:
                    if radio.band == req.band:
                        if req.radio_enabled is not None:
                            radio.enabled = req.radio_enabled
                            if not req.radio_enabled:
                                warnings.append(f"Disabling {req.band} radio will disconnect wireless clients.")
                        if req.channel is not None:
                            radio.channel = req.channel
                        if req.channel_width_mhz is not None:
                            radio.channel_width_mhz = req.channel_width_mhz
                        if req.tx_power_percent is not None:
                            radio.tx_power_percent = req.tx_power_percent
            if req.ssid_index is not None:
                for ssid_item in preview.ssids:
                    if ssid_item.index == req.ssid_index:
                        if req.ssid is not None:
                            ssid_item.ssid = req.ssid
                        if req.ssid_enabled is not None:
                            ssid_item.enabled = req.ssid_enabled
                        if req.hidden is not None:
                            ssid_item.hidden = req.hidden
                        if req.password is not None:
                            ssid_item.password_available = True
                            ssid_item.password_masked = "••••••••"
                            if len(req.password) < 8:
                                warnings.append("WPA passphrase is shorter than 8 characters.")
            return preview.model_dump(mode="json"), warnings

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).update_wifi_config(req)
            self.poller.get_state(router_id).wifi = updated
            return updated.model_dump(mode="json")

        def _verify_after(after: dict[str, Any]) -> list[str]:
            actual = WifiConfig.model_validate(after)
            mismatches: list[str] = []
            if req.band_steering_enabled is not None and actual.band_steering_enabled != req.band_steering_enabled:
                mismatches.append(
                    f"band_steering_enabled expected {req.band_steering_enabled} but router returned {actual.band_steering_enabled}"
                )
            if req.band is not None:
                actual_radio = next((r for r in actual.radios if r.band == req.band), None)
                if actual_radio is None:
                    mismatches.append(f"radio '{req.band}' missing from router read-back")
                else:
                    if req.radio_enabled is not None and actual_radio.enabled != req.radio_enabled:
                        mismatches.append(
                            f"{req.band} radio_enabled expected {req.radio_enabled} got {actual_radio.enabled}"
                        )
                    if req.channel is not None:
                        exp_ch = req.channel.strip()
                        if exp_ch.lower() == "auto":
                            if "auto" not in actual_radio.channel.lower():
                                mismatches.append(
                                    f"{req.band} channel expected Auto got '{actual_radio.channel}'"
                                )
                        else:
                            exp_num = extract_channel_number(exp_ch)
                            act_num = extract_channel_number(actual_radio.channel)
                            if exp_num is not None and act_num != exp_num:
                                mismatches.append(
                                    f"{req.band} channel expected {exp_num} got '{actual_radio.channel}'"
                                )
                    if req.channel_width_mhz is not None and actual_radio.channel_width_mhz != req.channel_width_mhz:
                        mismatches.append(
                            f"{req.band} channel_width_mhz expected {req.channel_width_mhz} got {actual_radio.channel_width_mhz}"
                        )
                    if req.tx_power_percent is not None and actual_radio.tx_power_percent != req.tx_power_percent:
                        mismatches.append(
                            f"{req.band} tx_power_percent expected {req.tx_power_percent} got {actual_radio.tx_power_percent}"
                        )
            if req.ssid_index is not None:
                actual_ssid = next((s for s in actual.ssids if s.index == req.ssid_index), None)
                if actual_ssid is None:
                    if req.ssid_enabled is not False:
                        mismatches.append(f"ssid_index {req.ssid_index} missing from router read-back")
                else:
                    if req.ssid is not None and actual_ssid.ssid != req.ssid:
                        mismatches.append(f"ssid expected '{req.ssid}' got '{actual_ssid.ssid}'")
                    if req.ssid_enabled is not None and actual_ssid.enabled != req.ssid_enabled:
                        mismatches.append(
                            f"ssid_enabled expected {req.ssid_enabled} got {actual_ssid.enabled}"
                        )
                    if req.hidden is not None and actual_ssid.hidden != req.hidden:
                        mismatches.append(f"hidden expected {req.hidden} got {actual_ssid.hidden}")
            return mismatches

        result = await self._guarded_single_router_write(
            router_id=router_id,
            module="wifi",
            action="wifi.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"Updated Wi-Fi configuration on {router_id}",
        )
        if result.applied:
            self.wifi_scanner.invalidate_cache()
        return result

    async def block_device(
        self,
        mac: str,
        req: MacFilterRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Block a MAC address on one or all enabled routers with guarded dry-run/snapshot."""
        return await self._execute_mac_filter(mac=mac, block=True, req=req, actor=actor)

    async def unblock_device(
        self,
        mac: str,
        req: MacFilterRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Unblock a MAC address on one or all enabled routers with guarded dry-run/snapshot."""
        return await self._execute_mac_filter(mac=mac, block=False, req=req, actor=actor)

    async def set_static_lease(
        self,
        router_id: str,
        req: StaticLeaseRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Add or delete a DHCP static IP reservation on a router."""
        norm_mac = req.mac.strip().upper()

        async def _fetch_before() -> dict[str, Any]:
            current = await self.get_dhcp_config(router_id, fresh=True)
            return current.model_dump(mode="json")

        def _preview_after(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            preview = DhcpConfig.model_validate(before)
            if req.action == "add":
                filtered = [lease for lease in preview.leases if lease.mac.strip().upper() != norm_mac]
                filtered.append(
                    DhcpLease(
                        mac=norm_mac,
                        ip=req.ip,
                        hostname=req.hostname,
                        expires_seconds=None,
                        is_static=True,
                    )
                )
                preview.leases = filtered
            else:
                preview.leases = [
                    lease
                    for lease in preview.leases
                    if not (lease.is_static and lease.mac.strip().upper() == norm_mac)
                    and lease.mac.strip().upper() != norm_mac
                ]
            return preview.model_dump(mode="json"), []

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).set_static_lease(req)
            self.poller.get_state(router_id).dhcp = updated
            return updated.model_dump(mode="json")

        def _verify_after(after: dict[str, Any]) -> list[str]:
            actual = DhcpConfig.model_validate(after)
            match = next((l for l in actual.leases if l.mac.strip().upper() == norm_mac), None)
            if req.action == "add":
                if match is None or not match.is_static or match.ip != req.ip:
                    actual_desc = (
                        f"ip={match.ip}, is_static={match.is_static}" if match else "not present"
                    )
                    return [
                        f"static lease {norm_mac} -> {req.ip} (is_static=True) not found after write ({actual_desc})"
                    ]
            else:
                if match is not None and match.is_static:
                    return [f"static lease {norm_mac} still present as static after delete"]
            return []

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="dhcp",
            action="dhcp.static_lease",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"{req.action.title()} static DHCP lease {norm_mac} -> {req.ip} on {router_id}",
        )

    async def update_dhcp_config(
        self,
        router_id: str,
        req: DhcpUpdateRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Preview or update DHCP pool range, lease time, and LAN DNS with peer-IP overlap validation."""
        for label, raw_ip in (("start_ip", req.start_ip), ("end_ip", req.end_ip)):
            if raw_ip is not None:
                try:
                    ipaddress.IPv4Address(raw_ip.strip())
                except ipaddress.AddressValueError as exc:
                    raise ZteHubError(
                        code=ErrorCode.CONFIRMATION_REQUIRED,
                        message=f"Invalid IPv4 address for {label}: '{raw_ip}'.",
                        status_code=400,
                        router_id=router_id,
                    ) from exc

        if req.lease_time_seconds is not None and req.lease_time_seconds < 60:
            raise ZteHubError(
                code=ErrorCode.CONFIRMATION_REQUIRED,
                message="lease_time_seconds must be at least 60 seconds.",
                status_code=400,
                router_id=router_id,
            )

        cleaned_dns: list[str] | None = None
        if req.dns_servers is not None:
            cleaned_dns = []
            for raw_srv in req.dns_servers:
                srv = raw_srv.strip()
                if not srv or srv == "0.0.0.0":
                    continue
                try:
                    ipaddress.IPv4Address(srv)
                except ipaddress.AddressValueError as exc:
                    raise ZteHubError(
                        code=ErrorCode.CONFIRMATION_REQUIRED,
                        message=f"Invalid DNS IPv4 address: '{raw_srv}'.",
                        status_code=400,
                        router_id=router_id,
                    ) from exc
                if srv not in cleaned_dns:
                    cleaned_dns.append(srv)

        async def _fetch_before() -> dict[str, Any]:
            current = await self.get_dhcp_config(router_id, fresh=True)
            return current.model_dump(mode="json")

        def _preview_after(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            preview = DhcpConfig.model_validate(before)
            warnings: list[str] = []
            if req.enabled is not None:
                preview.enabled = req.enabled
            if req.start_ip is not None:
                preview.start_ip = req.start_ip.strip()
            if req.end_ip is not None:
                preview.end_ip = req.end_ip.strip()
            if req.lease_time_seconds is not None:
                preview.lease_time_seconds = req.lease_time_seconds
            if cleaned_dns is not None:
                preview.dns_servers = list(cleaned_dns)

            if preview.start_ip and preview.end_ip:
                try:
                    start_addr = ipaddress.IPv4Address(preview.start_ip)
                    end_addr = ipaddress.IPv4Address(preview.end_ip)
                except ipaddress.AddressValueError:
                    start_addr = end_addr = None  # type: ignore[assignment]
                if start_addr is not None and end_addr is not None:
                    if start_addr > end_addr:
                        raise ZteHubError(
                            code=ErrorCode.CONFIRMATION_REQUIRED,
                            message=f"DHCP start_ip ({preview.start_ip}) must be <= end_ip ({preview.end_ip}).",
                            status_code=400,
                            router_id=router_id,
                        )
                    reserved_ips = {l.ip for l in preview.leases if l.is_static}
                    for peer in self.get_router_configs():
                        if not peer.enabled or peer.id == router_id:
                            continue
                        peer_host = (urlparse(peer.base_url).hostname or "").strip()
                        try:
                            peer_addr = ipaddress.IPv4Address(peer_host)
                        except ipaddress.AddressValueError:
                            continue
                        if start_addr <= peer_addr <= end_addr and peer_host not in reserved_ips:
                            msg = (
                                f"DHCP pool {preview.start_ip}–{preview.end_ip} overlaps peer router "
                                f"{peer.name} ({peer.id}) static LAN IP {peer_host} without a static reservation."
                            )
                            warnings.append(msg)
                            if not req.dry_run and not req.allow_peer_ip_overlap:
                                raise ZteHubError(
                                    code=ErrorCode.CONFIRMATION_REQUIRED,
                                    message=(
                                        f"{msg} Narrow the DHCP pool (e.g., start after {peer_host}), "
                                        "reserve the IP, or set allow_peer_ip_overlap=true."
                                    ),
                                    status_code=400,
                                    router_id=router_id,
                                )
            return preview.model_dump(mode="json"), warnings

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).update_dhcp_config(req)
            self.poller.get_state(router_id).dhcp = updated
            return updated.model_dump(mode="json")

        def _verify_after(after: dict[str, Any]) -> list[str]:
            actual = DhcpConfig.model_validate(after)
            mismatches: list[str] = []
            if req.enabled is not None and actual.enabled != req.enabled:
                mismatches.append(f"enabled expected {req.enabled} got {actual.enabled}")
            if req.start_ip is not None and actual.start_ip != req.start_ip.strip():
                mismatches.append(f"start_ip expected '{req.start_ip.strip()}' got '{actual.start_ip}'")
            if req.end_ip is not None and actual.end_ip != req.end_ip.strip():
                mismatches.append(f"end_ip expected '{req.end_ip.strip()}' got '{actual.end_ip}'")
            if req.lease_time_seconds is not None and actual.lease_time_seconds != req.lease_time_seconds:
                mismatches.append(
                    f"lease_time_seconds expected {req.lease_time_seconds} got {actual.lease_time_seconds}"
                )
            if cleaned_dns is not None and actual.dns_servers != cleaned_dns:
                mismatches.append(f"dns_servers expected {cleaned_dns} got {actual.dns_servers}")
            return mismatches

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="dhcp",
            action="dhcp.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"Updated DHCP configuration on {router_id}",
        )

    async def set_port_forward(
        self,
        router_id: str,
        req: PortForwardRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Add or delete a firewall port forwarding rule on a router."""

        async def _fetch_before() -> dict[str, Any]:
            rules = await self.get_client(router_id).get_port_forwards()
            return {"rules": [r.model_dump(mode="json") for r in rules]}

        def _preview_after(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            rules = [PortForwardRule.model_validate(item) for item in before.get("rules", [])]
            if req.action == "add":
                filtered = [
                    r
                    for r in rules
                    if not (
                        r.name == req.name
                        or (r.external_port == req.external_port and r.protocol == req.protocol)
                    )
                ]
                filtered.append(
                    PortForwardRule(
                        id=f"preview-{req.external_port}-{req.protocol.lower()}",
                        name=req.name,
                        protocol=req.protocol,
                        external_port=req.external_port,
                        internal_ip=req.internal_ip,
                        internal_port=req.internal_port,
                        enabled=req.enabled,
                    )
                )
                rules = filtered
            else:
                rules = [
                    r
                    for r in rules
                    if not (
                        (r.name == req.name and r.external_port == req.external_port)
                        or (r.external_port == req.external_port and r.protocol == req.protocol)
                    )
                ]
            return {"rules": [r.model_dump(mode="json") for r in rules]}, []

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).set_port_forward(req)
            return {"rules": [r.model_dump(mode="json") for r in updated]}

        def _verify_after(after: dict[str, Any]) -> list[str]:
            rules = [PortForwardRule.model_validate(item) for item in after.get("rules", [])]
            found = next(
                (
                    r
                    for r in rules
                    if r.name == req.name or (r.external_port == req.external_port and r.protocol == req.protocol)
                ),
                None,
            )
            if req.action == "add":
                if found is None or found.internal_ip != req.internal_ip or found.enabled != req.enabled:
                    return [f"port forward '{req.name}' ({req.protocol}:{req.external_port}) did not persist"]
            elif found is not None:
                return [f"port forward '{req.name}' still present after delete"]
            return []

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="port_forwarding",
            action="port_forwarding.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"{req.action.title()} port forward '{req.name}' on {router_id}",
        )

    async def set_dmz(
        self,
        router_id: str,
        req: DmzUpdateRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Update DMZ host configuration on a router."""

        async def _fetch_before() -> dict[str, Any]:
            current = await self.get_client(router_id).get_dmz_config()
            return current.model_dump(mode="json")

        def _preview_after(_before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            warnings = (
                ["Enabling DMZ exposes the target internal IP to unsolicited inbound WAN traffic."]
                if req.enabled
                else []
            )
            preview = DmzConfig(
                router_id=router_id,
                enabled=req.enabled,
                internal_ip=req.internal_ip if req.enabled else None,
            )
            return preview.model_dump(mode="json"), warnings

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).set_dmz_config(req)
            return updated.model_dump(mode="json")

        def _verify_after(after: dict[str, Any]) -> list[str]:
            actual = DmzConfig.model_validate(after)
            mismatches: list[str] = []
            if actual.enabled != req.enabled:
                mismatches.append(f"dmz enabled expected {req.enabled} got {actual.enabled}")
            if req.enabled and req.internal_ip and actual.internal_ip != req.internal_ip:
                mismatches.append(f"dmz internal_ip expected '{req.internal_ip}' got '{actual.internal_ip}'")
            return mismatches

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="dmz",
            action="dmz.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"Updated DMZ configuration on {router_id}",
        )

    async def set_dns(
        self,
        router_id: str,
        req: DnsUpdateRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Update local DNS servers and domain name on a router."""
        expected_servers = [s.strip() for s in req.dns_servers if s and s.strip() and s.strip() != "0.0.0.0"]

        async def _fetch_before() -> dict[str, Any]:
            current = await self.get_client(router_id).get_dns_config()
            return current.model_dump(mode="json")

        def _preview_after(_before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            preview = DnsConfig(
                router_id=router_id,
                dns_servers=list(expected_servers),
                domain_name=req.domain_name,
                dns_server_source="custom" if expected_servers else "isp",
            )
            return preview.model_dump(mode="json"), []

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).set_dns_config(req)
            try:
                self.poller.get_state(router_id).dhcp = await self.get_client(router_id).get_dhcp_config()
            except Exception as exc:
                logger.debug("Post-DNS DHCP cache sync skipped for %s: %s", router_id, exc)
            return updated.model_dump(mode="json")

        def _verify_after(after: dict[str, Any]) -> list[str]:
            actual = DnsConfig.model_validate(after)
            mismatches: list[str] = []
            if actual.dns_servers != expected_servers:
                mismatches.append(f"dns_servers expected {expected_servers} got {actual.dns_servers}")
            if req.domain_name is not None and (actual.domain_name or "") != req.domain_name:
                mismatches.append(f"domain_name expected '{req.domain_name}' got '{actual.domain_name or ''}'")
            return mismatches

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="dns",
            action="dns.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"Updated DNS configuration on {router_id}",
        )

    async def set_parental_control(
        self,
        router_id: str,
        req: ParentalControlRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Add or delete a parental control MAC schedule on a router."""
        norm_mac = req.mac.strip().upper()

        async def _fetch_before() -> dict[str, Any]:
            rules = await self.get_client(router_id).get_parental_controls()
            return {"rules": [r.model_dump(mode="json") for r in rules]}

        def _preview_after(before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            rules = [ParentalControlRule.model_validate(item) for item in before.get("rules", [])]
            if req.action == "add":
                filtered = [
                    r
                    for r in rules
                    if not (r.mac.strip().upper() == norm_mac and r.name == req.name)
                ]
                filtered.append(
                    ParentalControlRule(
                        id=f"preview-{norm_mac.replace(':', '')}",
                        name=req.name,
                        mac=norm_mac,
                        enabled=req.enabled,
                        schedule=req.schedule,
                        days=list(req.days),
                    )
                )
                rules = filtered
            else:
                rules = [
                    r
                    for r in rules
                    if not (
                        r.mac.strip().upper() == norm_mac
                        and (not req.name or r.name == req.name)
                    )
                ]
            return {"rules": [r.model_dump(mode="json") for r in rules]}, []

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            updated = await self.get_client(router_id).set_parental_control(req)
            return {"rules": [r.model_dump(mode="json") for r in updated]}

        def _verify_after(after: dict[str, Any]) -> list[str]:
            rules = [ParentalControlRule.model_validate(item) for item in after.get("rules", [])]
            found = next(
                (r for r in rules if r.mac.strip().upper() == norm_mac and (not req.name or r.name == req.name)),
                None,
            )
            if req.action == "add":
                if found is None or found.enabled != req.enabled:
                    return [f"parental control rule '{req.name}' ({norm_mac}) did not persist"]
            elif found is not None:
                return [f"parental control rule '{req.name}' ({norm_mac}) still present after delete"]
            return []

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="parental_control",
            action="parental_control.update",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            verify_after=_verify_after,
            message_ok=f"{req.action.title()} parental control rule '{req.name}' on {router_id}",
        )

    async def reboot_router(
        self,
        router_id_or_all: str | None,
        req: RebootRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Preview or execute reboot for one router or all enabled routers."""
        raw_target = router_id_or_all if router_id_or_all not in (None, "", "all") else req.router_id
        effective_id = None if raw_target in (None, "", "all") else raw_target

        self._enforce_write_guard(
            module="reboot",
            req=req,
            router_id=effective_id,
            action="router.reboot",
            actor=actor,
        )
        target_ids = self._resolve_target_ids(effective_id)
        warnings = ["Rebooting drops active LAN, Wi-Fi, and GPON sessions until restart completes."]
        if len(target_ids) > 1:
            warnings.append(f"Reboot scope targets all enabled routers: {', '.join(target_ids)}.")

        target_payload = {"target_routers": target_ids}
        before_by_router: dict[str, Any] = {}
        after_by_router: dict[str, Any] = {}
        per_router_results: list[dict[str, Any]] = []
        first_snapshot_id: str | None = None

        for rid in target_ids:
            try:
                status = await self.get_router_status(rid, fresh=False)
                before_doc: dict[str, Any] = {
                    "router_id": rid,
                    "online": status.online,
                    "uptime_seconds": status.uptime_seconds,
                    "session_state": status.session.state,
                }
            except ZteHubError as exc:
                if effective_id is not None:
                    raise
                before_doc = {"router_id": rid, "status_unavailable": str(exc)}

            before_by_router[rid] = before_doc
            if req.dry_run:
                preview_doc = {"router_id": rid, "reboot_scheduled": False, "would_reboot": True}
                after_by_router[rid] = preview_doc
                per_router_results.append(
                    {"router_id": rid, "ok": True, "dry_run": True, "before": before_doc, "after": preview_doc}
                )
                continue

            try:
                snap = save_snapshot(
                    router_id=rid,
                    module="reboot",
                    payload=before_doc,
                    data_dir=self.settings.data_dir,
                )
                if first_snapshot_id is None:
                    first_snapshot_id = snap.id
                result_doc = await self.get_client(rid).reboot()
                after_by_router[rid] = result_doc
                per_router_results.append(
                    {
                        "router_id": rid,
                        "ok": True,
                        "applied": True,
                        "snapshot_id": snap.id,
                        "before": before_doc,
                        "after": result_doc,
                    }
                )
            except Exception as exc:
                if effective_id is not None:
                    raise
                err_code = exc.code.value if isinstance(exc, ZteHubError) else None
                warnings.append(f"{rid}: {exc}")
                per_router_results.append(
                    {
                        "router_id": rid,
                        "ok": False,
                        "applied": False,
                        "error": str(exc),
                        "error_code": err_code,
                    }
                )

        before = {"routers": before_by_router}
        after = {"routers": after_by_router}

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=effective_id,
                action="router.reboot",
                status="dry_run",
                dry_run=True,
                before=before,
                after=after,
                message=f"Dry-run preview for rebooting {', '.join(target_ids)}",
            )
            return WriteResult(
                router_id=effective_id,
                module="reboot",
                action="router.reboot",
                dry_run=True,
                applied=False,
                before=before,
                after=after,
                target_payload=target_payload,
                warnings=warnings,
                per_router_results=per_router_results,
            )

        any_applied = any(item.get("applied") for item in per_router_results)
        self._write_audit(
            actor=actor,
            router_id=effective_id,
            action="router.reboot",
            status="ok" if any_applied else "error",
            dry_run=False,
            before=before,
            after=after,
            message=f"Rebooted {', '.join(target_ids)}",
        )
        return WriteResult(
            router_id=effective_id,
            module="reboot",
            action="router.reboot",
            dry_run=False,
            applied=any_applied,
            snapshot_id=first_snapshot_id,
            before=before,
            after=after,
            target_payload=target_payload,
            warnings=warnings,
            per_router_results=per_router_results,
        )

    async def backup_config(
        self,
        router_id: str,
        req: BackupRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Preview or download and store a router configuration backup."""

        async def _fetch_before() -> dict[str, Any]:
            return {
                "router_id": router_id,
                "capabilities": self.get_backup_capabilities(),
            }

        def _preview_after(_before: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            warnings: list[str] = []
            caps = self.get_backup_capabilities()
            if req.decrypt_xml and not caps.get("zcu_available") and not self.settings.mock_mode:
                warnings.append("zcu is not installed; encrypted live .bin backups cannot be decrypted for XML preview.")
            preview = {
                "backup_id": "dry-run-preview",
                "router_id": router_id,
                "filename": f"{router_id}_config.bin",
                "size_bytes": 0,
                "download_url": "",
                "decrypted_xml_available": False,
                "xml_preview": None,
            }
            return preview, warnings

        async def _apply_write(_before: dict[str, Any]) -> dict[str, Any]:
            filename, raw_bytes = await self.get_client(router_id).download_config_backup()
            backup_result = save_backup_file(
                router_id=router_id,
                filename=filename,
                data=raw_bytes,
                data_dir=self.settings.data_dir,
                decrypt_xml=req.decrypt_xml,
            )
            return backup_result.model_dump(mode="json")

        return await self._guarded_single_router_write(
            router_id=router_id,
            module="backup",
            action="config.backup",
            req=req,
            actor=actor,
            fetch_before=_fetch_before,
            preview_after=_preview_after,
            apply_write=_apply_write,
            message_ok=f"Saved configuration backup for {router_id}",
        )

    async def get_snapshot_diff(self, snapshot_id: str) -> SnapshotDiffResponse:
        """Load a saved snapshot and compute unified diff against current router module state."""
        doc = load_snapshot(snapshot_id, data_dir=self.settings.data_dir)
        router_id = str(doc["router_id"])
        module = str(doc["module"])
        raw_ts = doc.get("timestamp")
        timestamp = (
            datetime.fromisoformat(raw_ts)
            if isinstance(raw_ts, str)
            else datetime.now(timezone.utc)
        )
        raw_payload = doc.get("payload")
        snapshot_payload: dict[str, Any] = (
            dict(raw_payload) if isinstance(raw_payload, dict) else {"value": raw_payload}
        )
        current_payload = await self._fetch_module_state_for_diff(router_id, module)
        diff_lines = compute_diff_lines(snapshot_payload, current_payload)
        return SnapshotDiffResponse(
            snapshot_id=str(doc.get("id") or snapshot_id),
            router_id=router_id,
            module=module,
            timestamp=timestamp,
            snapshot_payload=redact_secrets(snapshot_payload),
            current_payload=redact_secrets(current_payload),
            diff_lines=diff_lines,
        )

    async def guard_danger_zone_write(
        self,
        router_id: str,
        module: str,
        guard: WriteGuard,
        actor: str = "ui",
    ) -> WriteResult:
        """Enforce Danger Zone write lock (raises 403 DANGER_ZONE_BLOCKED by default)."""
        self.get_router_config(router_id)
        norm_module = module.strip().lower()
        self._enforce_write_guard(
            module=norm_module,
            req=guard,
            router_id=router_id,
            action=f"danger_zone.{norm_module}",
            actor=actor,
        )
        before = (await self.get_wan_summary(router_id, fresh=False)).model_dump(mode="json")
        target_payload = {"router_id": router_id, "module": norm_module}
        if guard.dry_run:
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action=f"danger_zone.{norm_module}",
                status="dry_run",
                dry_run=True,
                before=before,
                after=before,
                message=f"Danger Zone dry-run for {norm_module} on {router_id}",
            )
            return WriteResult(
                router_id=router_id,
                module=norm_module,
                action=f"danger_zone.{norm_module}",
                dry_run=True,
                applied=False,
                before=before,
                after=before,
                target_payload=target_payload,
                warnings=["Danger Zone writes are unlocked in config.yaml; review carefully before applying."],
            )

        snap = save_snapshot(
            router_id=router_id,
            module=norm_module,
            payload=before,
            data_dir=self.settings.data_dir,
        )
        self._write_audit(
            actor=actor,
            router_id=router_id,
            action=f"danger_zone.{norm_module}",
            status="ok",
            dry_run=False,
            before=before,
            after=before,
            message=f"Danger Zone guard passed for {norm_module} on {router_id} (snapshot {snap.id})",
        )
        return WriteResult(
            router_id=router_id,
            module=norm_module,
            action=f"danger_zone.{norm_module}",
            dry_run=False,
            applied=True,
            snapshot_id=snap.id,
            before=before,
            after=before,
            target_payload=target_payload,
        )

    def _enforce_write_guard(
        self,
        *,
        module: str,
        req: WriteGuard,
        router_id: str | None,
        action: str,
        actor: str,
    ) -> None:
        try:
            check_write_guard(
                module,
                dry_run=req.dry_run,
                confirm=req.confirm,
                config=self.settings,
                router_id=router_id,
            )
        except ZteHubError as exc:
            if exc.code in (ErrorCode.DANGER_ZONE_BLOCKED, ErrorCode.CONFIRMATION_REQUIRED):
                self._write_audit(
                    actor=actor,
                    router_id=router_id,
                    action=action,
                    status="denied",
                    dry_run=req.dry_run,
                    error_code=exc.code.value,
                    message=exc.message,
                )
            raise

    async def _guarded_single_router_write(
        self,
        *,
        router_id: str,
        module: str,
        action: str,
        req: WriteGuard,
        actor: str,
        fetch_before: Callable[[], Awaitable[dict[str, Any]]],
        preview_after: Callable[[dict[str, Any]], tuple[dict[str, Any], list[str]]],
        apply_write: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
        message_ok: str,
        target_payload: dict[str, Any] | None = None,
        verify_after: Callable[[dict[str, Any]], list[str]] | None = None,
    ) -> WriteResult:
        self.get_router_config(router_id)
        scrubbed_target = redact_secrets(
            target_payload
            if target_payload is not None
            else req.model_dump(mode="json", exclude_none=True, exclude={"dry_run", "confirm"})
        )
        self._enforce_write_guard(
            module=module,
            req=req,
            router_id=router_id,
            action=action,
            actor=actor,
        )

        before = await fetch_before()
        after_preview, warnings = preview_after(before)

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action=action,
                status="dry_run",
                dry_run=True,
                before=before,
                after=after_preview,
                message=f"Dry-run preview for {action} on {router_id}",
            )
            return WriteResult(
                router_id=router_id,
                module=module,
                action=action,
                dry_run=True,
                applied=False,
                before=redact_secrets(before),
                after=redact_secrets(after_preview),
                target_payload=scrubbed_target,
                warnings=warnings,
            )

        snap = save_snapshot(
            router_id=router_id,
            module=module,
            payload=before,
            data_dir=self.settings.data_dir,
        )
        after = await apply_write(before)
        mismatches = verify_after(after) if verify_after is not None else []
        if mismatches:
            for m in mismatches:
                warnings.append(f"WRITE_NOT_PERSISTED: {m}")
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action=action,
                status="error",
                dry_run=False,
                before=before,
                after=after,
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                message=f"Read-back verification failed on {router_id} for {action}: {'; '.join(mismatches)}",
            )
            return WriteResult(
                router_id=router_id,
                module=module,
                action=action,
                dry_run=False,
                applied=False,
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                snapshot_id=snap.id,
                before=redact_secrets(before),
                after=redact_secrets(after),
                target_payload=scrubbed_target,
                warnings=warnings,
            )

        self._write_audit(
            actor=actor,
            router_id=router_id,
            action=action,
            status="ok",
            dry_run=False,
            before=before,
            after=after,
            message=f"{message_ok} (snapshot {snap.id})",
        )
        return WriteResult(
            router_id=router_id,
            module=module,
            action=action,
            dry_run=False,
            applied=True,
            snapshot_id=snap.id,
            before=redact_secrets(before),
            after=redact_secrets(after),
            target_payload=scrubbed_target,
            warnings=warnings,
        )

    async def _execute_mac_filter(
        self,
        *,
        mac: str,
        block: bool,
        req: MacFilterRequest,
        actor: str,
    ) -> WriteResult:
        norm_mac = mac.strip().upper()
        action = "device.block" if block else "device.unblock"

        self._enforce_write_guard(
            module="mac_filter",
            req=req,
            router_id=req.router_id,
            action=action,
            actor=actor,
        )
        target_ids = self._resolve_target_ids(req.router_id)
        warnings: list[str] = []
        if req.router_id is None and len(target_ids) > 1:
            warnings.append(
                f"Cross-router MAC filter scope: applying to all enabled routers ({', '.join(target_ids)})."
            )

        target_payload = redact_secrets(
            {
                "mac": norm_mac,
                "action": "block" if block else "unblock",
                "router_id": req.router_id,
                "target_routers": target_ids,
                "reason": req.reason,
            }
        )
        before_by_router: dict[str, list[str]] = {}
        after_by_router: dict[str, list[str]] = {}
        per_router_results: list[dict[str, Any]] = []
        first_snapshot_id: str | None = None

        for rid in target_ids:
            if req.dry_run:
                try:
                    self._ensure_not_paused(rid)
                    current_blocked = [
                        m.strip().upper() for m in await self.get_client(rid).get_blocked_macs()
                    ]
                    before_by_router[rid] = current_blocked
                    if block:
                        preview_list = (
                            current_blocked if norm_mac in current_blocked else [*current_blocked, norm_mac]
                        )
                    else:
                        preview_list = [m for m in current_blocked if m != norm_mac]
                    after_by_router[rid] = preview_list
                    per_router_results.append(
                        {
                            "router_id": rid,
                            "ok": True,
                            "dry_run": True,
                            "before": current_blocked,
                            "after": preview_list,
                        }
                    )
                except Exception as exc:
                    if req.router_id is not None:
                        raise
                    err_code = exc.code.value if isinstance(exc, ZteHubError) else None
                    warnings.append(f"{rid}: {exc}")
                    per_router_results.append(
                        {
                            "router_id": rid,
                            "ok": False,
                            "dry_run": True,
                            "error": str(exc),
                            "error_code": err_code,
                        }
                    )
                continue

            try:
                self._ensure_not_paused(rid)
                client = self.get_client(rid)
                current_blocked = [m.strip().upper() for m in await client.get_blocked_macs()]
                before_by_router[rid] = current_blocked
                snap = save_snapshot(
                    router_id=rid,
                    module="mac_filter",
                    payload={"router_id": rid, "blocked_macs": current_blocked},
                    data_dir=self.settings.data_dir,
                )
                if first_snapshot_id is None:
                    first_snapshot_id = snap.id
                updated = (
                    await client.block_mac(norm_mac)
                    if block
                    else await client.unblock_mac(norm_mac)
                )
                updated_norm = [m.strip().upper() for m in updated]
                self.poller.get_state(rid).blocked_macs = updated_norm
                after_by_router[rid] = updated_norm
                persisted = (norm_mac in updated_norm) if block else (norm_mac not in updated_norm)
                if not persisted:
                    warnings.append(
                        f"WRITE_NOT_PERSISTED: {rid} did not persist {'block' if block else 'unblock'} for {norm_mac}"
                    )
                per_router_results.append(
                    {
                        "router_id": rid,
                        "ok": persisted,
                        "applied": persisted,
                        "error_code": None if persisted else ErrorCode.WRITE_NOT_PERSISTED.value,
                        "snapshot_id": snap.id,
                        "before": current_blocked,
                        "after": updated_norm,
                    }
                )
            except Exception as exc:
                if req.router_id is not None:
                    raise
                err_code = exc.code.value if isinstance(exc, ZteHubError) else None
                warnings.append(f"{rid}: {exc}")
                per_router_results.append(
                    {
                        "router_id": rid,
                        "ok": False,
                        "applied": False,
                        "error": str(exc),
                        "error_code": err_code,
                    }
                )

        before = {"blocked_macs_by_router": before_by_router}
        after = {"blocked_macs_by_router": after_by_router}

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=req.router_id,
                action=action,
                status="dry_run",
                dry_run=True,
                before=before,
                after=after,
                message=f"Dry-run preview for {action} on {norm_mac}",
            )
            return WriteResult(
                router_id=req.router_id,
                module="mac_filter",
                action=action,
                dry_run=True,
                applied=False,
                before=before,
                after=after,
                target_payload=target_payload,
                warnings=warnings,
                per_router_results=per_router_results,
            )

        any_applied = any(item.get("applied") for item in per_router_results)
        has_not_persisted = any(item.get("error_code") == ErrorCode.WRITE_NOT_PERSISTED.value for item in per_router_results)
        err_code_out = ErrorCode.WRITE_NOT_PERSISTED.value if (not any_applied and has_not_persisted) else None
        self._write_audit(
            actor=actor,
            router_id=req.router_id,
            action=action,
            status="ok" if any_applied else "error",
            dry_run=False,
            before=before,
            after=after,
            error_code=err_code_out,
            message=f"{'Blocked' if block else 'Unblocked'} {norm_mac} across {', '.join(target_ids)}",
        )
        return WriteResult(
            router_id=req.router_id,
            module="mac_filter",
            action=action,
            dry_run=False,
            applied=any_applied,
            error_code=err_code_out,
            snapshot_id=first_snapshot_id,
            before=before,
            after=after,
            target_payload=target_payload,
            warnings=warnings,
            per_router_results=per_router_results,
        )

    async def _fetch_module_state_for_diff(self, router_id: str, module: str) -> dict[str, Any]:
        norm_module = module.strip().lower()
        try:
            self.get_router_config(router_id)
            state = self.poller.get_state(router_id)
            if norm_module == "wifi":
                return (await self.get_wifi_config(router_id, fresh=False)).model_dump(mode="json")
            if norm_module == "mac_filter":
                if state.paused and state.status is not None:
                    macs = list(state.blocked_macs)
                else:
                    macs = [m.strip().upper() for m in await self.get_client(router_id).get_blocked_macs()]
                return {"router_id": router_id, "blocked_macs": macs}
            if norm_module == "dhcp":
                return (await self.get_dhcp_config(router_id, fresh=False)).model_dump(mode="json")
            if norm_module == "port_forwarding":
                rules = await self.get_client(router_id).get_port_forwards()
                return {"rules": [r.model_dump(mode="json") for r in rules]}
            if norm_module == "dmz":
                return (await self.get_client(router_id).get_dmz_config()).model_dump(mode="json")
            if norm_module == "dns":
                return (await self.get_client(router_id).get_dns_config()).model_dump(mode="json")
            if norm_module == "parental_control":
                rules = await self.get_client(router_id).get_parental_controls()
                return {"rules": [r.model_dump(mode="json") for r in rules]}
            if norm_module == "reboot":
                status = await self.get_router_status(router_id, fresh=False)
                return {
                    "router_id": router_id,
                    "online": status.online,
                    "uptime_seconds": status.uptime_seconds,
                    "session_state": status.session.state,
                }
            if norm_module == "backup":
                return {"router_id": router_id, "capabilities": self.get_backup_capabilities()}
            return (await self.get_wan_summary(router_id, fresh=False)).model_dump(mode="json")
        except ZteHubError as exc:
            return {"unavailable": True, "error_code": exc.code.value, "message": exc.message}

    def _resolve_target_ids(self, router_id: str | None) -> list[str]:
        if router_id is not None:
            self.get_router_config(router_id)
            return [router_id]
        return [c.id for c in self.get_router_configs() if c.enabled]

    def _ensure_not_paused(self, router_id: str) -> None:
        if self.poller.get_state(router_id).paused:
            raise ZteHubError(
                code=ErrorCode.POLLING_PAUSED,
                message=f"Polling is paused for router '{router_id}'. Resume polling to fetch live data.",
                status_code=409,
                router_id=router_id,
            )

    def _build_peer_lookup(
        self,
        configs: list[RouterConfigItem] | None = None,
    ) -> tuple[dict[str, RouterConfigItem], dict[str, RouterConfigItem]]:
        cfgs = configs if configs is not None else [c for c in self.get_router_configs() if c.enabled]
        ip_to_peer: dict[str, RouterConfigItem] = {}
        mac_to_peer: dict[str, RouterConfigItem] = {}
        for cfg in cfgs:
            host = (urlparse(cfg.base_url).hostname or "").strip()
            if host:
                ip_to_peer[host] = cfg
            state = self.poller.get_state(cfg.id)
            for mac in state.router_macs:
                norm = mac.strip().upper()
                if norm:
                    mac_to_peer[norm] = cfg
        return ip_to_peer, mac_to_peer

    def _reconcile_status_client_count(self, status: RouterStatus) -> RouterStatus:
        state = self.poller.get_state(status.router_id)
        if not state.devices:
            return status
        filtered = self.poller._filter_non_uplink_devices(status.router_id, state.devices)
        if len(filtered) != status.connected_clients_count:
            return status.model_copy(update={"connected_clients_count": len(filtered)})
        return status

    @staticmethod
    def _resolve_clean_hostname(
        best_dev: ConnectedDevice,
        lease: DhcpLease | None,
        entries: list[tuple[RouterConfigItem, ConnectedDevice]],
    ) -> str:
        candidates: list[str] = []
        if best_dev.hostname:
            candidates.append(best_dev.hostname)
        if lease and lease.hostname:
            candidates.append(lease.hostname)
        for _, dev in entries:
            if dev.hostname:
                candidates.append(dev.hostname)
        for cand in candidates:
            cleaned = cand.strip()
            if cleaned and not is_generic_interface_placeholder(cleaned):
                return cleaned
        return ""

    @staticmethod
    def _device_preference_key(
        item: tuple[RouterConfigItem, ConnectedDevice],
    ) -> tuple[int, int, int, int]:
        cfg_item, dev = item
        is_active = 1 if dev.active else 0
        is_wifi = 1 if dev.connection_type in ("wifi_5", "wifi_24") else 0
        is_secondary_wifi = 1 if (is_wifi and cfg_item.role == "secondary_ap") else 0
        has_rssi = 1 if dev.rssi_dbm is not None else 0
        return (is_active, is_wifi, is_secondary_wifi, has_rssi)

    @staticmethod
    def _filter_devices(
        devices: list[ConnectedDevice],
        *,
        search: str | None,
        router_id: str | None,
        band: str | None,
        status: str | None,
    ) -> list[ConnectedDevice]:
        result = devices
        if router_id:
            result = [d for d in result if d.router_id == router_id]

        if band:
            norm_band = band.strip().lower()
            band_map = {
                "5ghz": "wifi_5",
                "5g": "wifi_5",
                "wifi_5": "wifi_5",
                "2.4ghz": "wifi_24",
                "24ghz": "wifi_24",
                "2.4g": "wifi_24",
                "wifi_24": "wifi_24",
                "lan": "lan",
                "ethernet": "lan",
            }
            target_conn = band_map.get(norm_band, norm_band)
            if target_conn == "wifi":
                result = [d for d in result if d.connection_type in ("wifi_5", "wifi_24")]
            else:
                result = [d for d in result if d.connection_type == target_conn]

        if status:
            norm_status = status.strip().lower()
            if norm_status in ("online", "active"):
                result = [d for d in result if d.active]
            elif norm_status in ("offline", "inactive"):
                result = [d for d in result if not d.active]
            elif norm_status == "blocked":
                result = [d for d in result if d.blocked_on_routers]

        if search and search.strip():
            q = search.strip().lower()
            result = [
                d
                for d in result
                if q in d.mac.lower()
                or (d.ip and q in d.ip.lower())
                or (d.hostname and q in d.hostname.lower())
                or (d.nickname and q in d.nickname.lower())
                or (d.vendor and q in d.vendor.lower())
                or (d.ssid and q in d.ssid.lower())
                or any(q in tag.lower() for tag in d.tags)
            ]

        return result

    def _load_device_metadata(self) -> dict[str, dict[str, Any]]:
        if not self._devices_file.exists():
            return {}
        try:
            raw = json.loads(self._devices_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k).upper(): v for k, v in raw.items() if isinstance(v, dict)}
        except Exception as exc:
            logger.warning("Failed to read %s: %s", self._devices_file, exc)
        return {}

    def _save_device_metadata(self, data: dict[str, dict[str, Any]]) -> None:
        self._devices_file.parent.mkdir(parents=True, exist_ok=True)
        self._devices_file.write_text(
            json.dumps(data, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    async def _on_poller_devices_updated(self) -> None:
        """Sync device registry and emit new-device alerts after a full poll cycle."""
        try:
            await self.get_merged_devices(include_uplinks=False)
        except Exception as exc:
            logger.debug("Ignoring post-poll registry sync error: %s", exc)

    def _sync_registry_for_merged(self, merged: list[ConnectedDevice]) -> dict[str, dict[str, Any]]:
        observations = [
            {
                "mac": d.mac,
                "router_id": d.router_id,
                "ip": d.ip,
                "hostname": d.nickname or d.hostname,
                "vendor": d.vendor,
            }
            for d in merged
            if d.device_role != "router_uplink" and d.active
        ]
        if not observations:
            return get_known_devices_map(self.settings.data_dir)

        all_records, newly_detected = record_seen_devices(
            observations,
            data_dir=self.settings.data_dir,
        )
        for new_dev in newly_detected:
            self._write_audit(
                actor="system",
                router_id=new_dev.get("last_router_id"),
                action="device.unknown_detected",
                status="ok",
                after=new_dev,
                message=(
                    f"New unknown device detected: {new_dev['mac']} "
                    f"({new_dev.get('vendor') or 'Unknown vendor'}) on {new_dev.get('last_router_id') or '-'}"
                ),
            )
            self._schedule_unknown_webhook(new_dev)
        return all_records

    def _schedule_unknown_webhook(self, device_payload: dict[str, Any]) -> None:
        url = (self.settings.alerts.webhook_url or "").strip()
        if not url or not url.lower().startswith(("http://", "https://")):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _send() -> None:
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.post(
                        url,
                        json={
                            "event": "device.unknown_detected",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "device": device_payload,
                        },
                    )
            except Exception as exc:
                logger.warning("Unknown-device webhook delivery failed: %s", exc)

        task = loop.create_task(_send(), name="zte-unknown-device-webhook")
        self._webhook_tasks.add(task)
        task.add_done_callback(self._webhook_tasks.discard)

    def list_unknown_devices(self) -> list[UnknownDeviceRecord]:
        """Return untrusted/newly detected devices from SQLite registry."""
        rows = registry_list_unknown(self.settings.data_dir)
        return [UnknownDeviceRecord.model_validate(row) for row in rows]

    def trust_device(
        self,
        mac: str,
        *,
        trusted: bool = True,
        actor: str = "ui",
    ) -> UnknownDeviceRecord:
        """Mark a device MAC trusted or untrusted in the local SQLite registry."""
        norm_mac = mac.strip().upper()
        vendor = lookup_oui_vendor(norm_mac)
        updated = set_device_trust(
            norm_mac,
            trusted=trusted,
            vendor=vendor,
            data_dir=self.settings.data_dir,
        )
        self._write_audit(
            actor=actor,
            router_id=updated.get("last_router_id"),
            action="device.trust.update",
            status="ok",
            after={"mac": norm_mac, "trusted": trusted, "vendor": updated.get("vendor")},
            message=f"Marked device {norm_mac} as {'trusted' if trusted else 'untrusted'}",
        )
        return UnknownDeviceRecord.model_validate(updated)

    async def _collect_wifi_context(
        self,
    ) -> tuple[list[RouterConfigItem], dict[str, WifiConfig], dict[str, list[str]]]:
        """Collect router configs, Wi-Fi configurations, and known router MACs."""
        router_configs = [c for c in self.get_router_configs() if c.enabled]
        wifi_by_router: dict[str, WifiConfig] = {}
        router_macs_by_id: dict[str, list[str]] = {}
        for cfg in router_configs:
            state = self.poller.get_state(cfg.id)
            if state.router_macs:
                router_macs_by_id[cfg.id] = list(state.router_macs)
            if state.wifi is not None:
                wifi_by_router[cfg.id] = state.wifi
            elif not state.paused:
                try:
                    wifi = await self.get_client(cfg.id).get_wifi_config()
                    state.wifi = wifi
                    wifi_by_router[cfg.id] = wifi
                except ZteHubError as exc:
                    logger.debug("Skipping Wi-Fi context fetch for %s: %s", cfg.id, exc)
        return (router_configs, wifi_by_router, router_macs_by_id)

    async def _collect_connected_devices_safe(self) -> list[ConnectedDevice] | None:
        try:
            merged = await self.get_merged_devices(include_uplinks=False)
            return merged.devices
        except ZteHubError as exc:
            logger.debug("Skipping connected device correlation for Wi-Fi scan: %s", exc)
            return None

    async def scan_wifi_environment(
        self,
        band: Literal["all", "2.4GHz", "5GHz"] = "all",
        refresh: bool = False,
    ) -> WifiScanResponse:
        """Run a read-only Wi-Fi spectrum & neighbor BSSID scan tagged with router ownership."""
        router_configs, wifi_by_router, router_macs_by_id = await self._collect_wifi_context()
        connected_devices = await self._collect_connected_devices_safe()
        bssid_labels = load_bssid_labels(self.settings.data_dir)
        return await self.wifi_scanner.scan(
            band=band,
            refresh=refresh,
            router_configs=router_configs,
            wifi_by_router=wifi_by_router,
            router_macs_by_id=router_macs_by_id,
            connected_devices=connected_devices,
            bssid_labels=bssid_labels,
        )

    async def recommend_best_wifi_channels(
        self,
        allow_dfs: bool = False,
    ) -> WifiChannelRecommendationsResponse:
        """Score 2.4 GHz & 5 GHz channels and compute optimal non-overlapping router pairs."""
        router_configs, wifi_by_router, router_macs_by_id = await self._collect_wifi_context()
        connected_devices = await self._collect_connected_devices_safe()
        bssid_labels = load_bssid_labels(self.settings.data_dir)
        scan = await self.wifi_scanner.scan(
            band="all",
            refresh=False,
            router_configs=router_configs,
            wifi_by_router=wifi_by_router,
            router_macs_by_id=router_macs_by_id,
            connected_devices=connected_devices,
            bssid_labels=bssid_labels,
        )
        return score_and_recommend_channels(
            access_points=scan.access_points,
            router_configs=router_configs,
            wifi_by_router=wifi_by_router,
            allow_dfs=allow_dfs,
            scanner_backend=scan.scanner_backend,
        )

    async def classify_wifi_bssid(
        self,
        bssid: str,
        classification: Literal["owned_repeater", "neighbor"],
        label: str | None = None,
        actor: str = "ui",
    ) -> dict[str, Any]:
        """Persist manual classification for a detected BSSID (owned_repeater vs neighbor)."""
        saved = save_bssid_label(
            bssid,
            classification,
            label=label,
            data_dir=self.settings.data_dir,
        )
        self.wifi_scanner.invalidate_cache()
        self._write_audit(
            actor=actor,
            router_id=None,
            action="wifi.bssid_classify",
            status="ok",
            after=saved,
            message=f"Classified Wi-Fi BSSID {saved['bssid']} as {classification}",
        )
        return saved

    async def audit_network_health(self) -> NetworkHealthAuditResponse:
        """Analyze Wi-Fi channels/SSIDs, neighbor overlap, Band Steering, DHCP/DNS, client RSSI, and optical PON."""
        routers = await self.list_routers()
        wifi_by_router: dict[str, WifiConfig] = {}
        dhcp_by_router: dict[str, DhcpConfig] = {}
        dns_by_router: dict[str, DnsConfig] = {}

        for r in routers:
            if not r.online:
                continue
            try:
                wifi_by_router[r.router_id] = await self.get_wifi_config(r.router_id, fresh=False)
            except ZteHubError as exc:
                logger.debug("Skipping Wi-Fi audit for %s: %s", r.router_id, exc)
            try:
                dhcp_by_router[r.router_id] = await self.get_dhcp_config(r.router_id, fresh=False)
            except ZteHubError as exc:
                logger.debug("Skipping DHCP audit for %s: %s", r.router_id, exc)
            try:
                dns_by_router[r.router_id] = await self.get_dns(r.router_id)
            except ZteHubError as exc:
                logger.debug("Skipping DNS audit for %s: %s", r.router_id, exc)

        wifi_scan: WifiScanResponse | None = None
        try:
            wifi_scan = await self.scan_wifi_environment(band="all", refresh=False)
        except ZteHubError as exc:
            logger.debug("Skipping neighbor Wi-Fi overlap audit: %s", exc)

        merged = await self.get_merged_devices(include_uplinks=False)
        return compute_network_health_audit(
            routers=routers,
            wifi_by_router=wifi_by_router,
            dhcp_by_router=dhcp_by_router,
            dns_by_router=dns_by_router,
            devices=merged.devices,
            wifi_scan=wifi_scan,
        )

    async def get_network_topology(self) -> NetworkTopologyResponse:
        """Build Fiber WAN -> Primary ONT -> Secondary AP -> Connected Clients graph."""
        routers = await self.list_routers()
        merged = await self.get_merged_devices(include_uplinks=True)

        nodes: list[TopologyNode] = []
        edges: list[TopologyEdge] = []

        primary = next((r for r in routers if r.role == "primary_ont"), routers[0] if routers else None)
        wan_subtitle_parts: list[str] = []
        if primary and primary.wan_ip:
            wan_subtitle_parts.append(f"WAN {primary.wan_ip}")
        if primary and primary.pon.supported and primary.pon.rx_power_dbm is not None:
            wan_subtitle_parts.append(f"RX {primary.pon.rx_power_dbm:.2f} dBm")

        wan_node_id = "wan:fiber"
        nodes.append(
            TopologyNode(
                id=wan_node_id,
                kind="fiber_wan",
                label="Fiber WAN",
                subtitle=" · ".join(wan_subtitle_parts) or "GPON Uplink",
                online=bool(primary and primary.online),
                ip=primary.wan_ip if primary else None,
                connection_type="fiber",
                signal_quality="optical",
                metadata={
                    "pon_health": primary.pon.signal_health if primary else "unavailable",
                    "rx_power_dbm": primary.pon.rx_power_dbm if primary else None,
                },
            )
        )

        primary_node_id: str | None = None
        for r in routers:
            r_node_id = f"router:{r.router_id}"
            r_host = (urlparse(r.base_url).hostname or "").strip() or None
            node_kind = "primary_ont" if r.role == "primary_ont" else "secondary_ap"
            dhcp_label = "DHCP ON" if r.dhcp_server_enabled else "DHCP OFF"
            nodes.append(
                TopologyNode(
                    id=r_node_id,
                    kind=node_kind,  # type: ignore[arg-type]
                    label=r.name,
                    subtitle=f"{r.model} · {dhcp_label}",
                    router_id=r.router_id,
                    model=r.model,
                    online=r.online,
                    ip=r_host,
                    connection_type="fiber" if node_kind == "primary_ont" else "uplink",
                    signal_quality="optical" if node_kind == "primary_ont" else "wired",
                    metadata={
                        "role": r.role,
                        "clients_count": r.connected_clients_count,
                        "rx_bps": r.rx_bps,
                        "tx_bps": r.tx_bps,
                        "cpu_percent": r.cpu_percent,
                        "ram_percent": r.ram_percent,
                    },
                )
            )
            if node_kind == "primary_ont":
                primary_node_id = r_node_id
                edges.append(
                    TopologyEdge(
                        id=f"edge:{wan_node_id}->{r_node_id}",
                        source=wan_node_id,
                        target=r_node_id,
                        link_type="fiber",
                        signal_quality="optical",
                        label=f"GPON ({r.pon.rx_power_dbm:.2f} dBm)" if r.pon.supported and r.pon.rx_power_dbm is not None else "GPON",
                    )
                )

        for r in routers:
            if r.role != "primary_ont":
                r_node_id = f"router:{r.router_id}"
                parent_id = primary_node_id or wan_node_id
                edges.append(
                    TopologyEdge(
                        id=f"edge:{parent_id}->{r_node_id}",
                        source=parent_id,
                        target=r_node_id,
                        link_type="lan_uplink",
                        signal_quality="wired",
                        label="LAN Uplink",
                    )
                )

        client_devices = [d for d in merged.devices if d.device_role != "router_uplink"]
        for dev in client_devices:
            c_node_id = f"client:{dev.mac}"
            parent_router_node = f"router:{dev.router_id}"
            band_label = (
                "5 GHz"
                if dev.connection_type == "wifi_5"
                else ("2.4 GHz" if dev.connection_type == "wifi_24" else "LAN")
            )
            if dev.connection_type == "lan" or dev.rssi_dbm is None:
                quality: str = "wired"
            elif dev.rssi_dbm >= -60:
                quality = "good"
            elif dev.rssi_dbm >= -72:
                quality = "fair"
            else:
                quality = "weak"

            display_name = dev.nickname or dev.hostname or dev.vendor or dev.mac
            subtitle_parts = [band_label]
            if dev.ssid:
                subtitle_parts.append(dev.ssid)
            if dev.rssi_dbm is not None:
                subtitle_parts.append(f"{dev.rssi_dbm} dBm")
            if dev.vendor:
                subtitle_parts.append(dev.vendor)

            nodes.append(
                TopologyNode(
                    id=c_node_id,
                    kind="client",
                    label=display_name,
                    subtitle=" · ".join(subtitle_parts),
                    router_id=dev.router_id,
                    online=dev.active,
                    ip=dev.ip,
                    mac=dev.mac,
                    vendor=dev.vendor,
                    trusted=dev.trusted,
                    connection_type=dev.connection_type,
                    band=band_label,
                    ssid=dev.ssid,
                    rssi_dbm=dev.rssi_dbm,
                    signal_quality=quality,  # type: ignore[arg-type]
                    metadata={
                        "interface_label": dev.interface_label,
                        "link_rate_mbps": dev.link_rate_mbps,
                        "blocked": bool(dev.blocked_on_routers),
                    },
                )
            )
            edges.append(
                TopologyEdge(
                    id=f"edge:{parent_router_node}->{c_node_id}",
                    source=parent_router_node,
                    target=c_node_id,
                    link_type=dev.connection_type,
                    band=band_label,
                    ssid=dev.ssid,
                    rssi_dbm=dev.rssi_dbm,
                    signal_quality=quality,  # type: ignore[arg-type]
                    label=f"{band_label} ({dev.rssi_dbm} dBm)" if dev.rssi_dbm is not None else band_label,
                )
            )

        return NetworkTopologyResponse(
            nodes=nodes,
            edges=edges,
            summary={
                "routers": len(routers),
                "clients": len(client_devices),
                "wifi_5": sum(1 for d in client_devices if d.connection_type == "wifi_5"),
                "wifi_24": sum(1 for d in client_devices if d.connection_type == "wifi_24"),
                "lan": sum(1 for d in client_devices if d.connection_type == "lan"),
                "weak_signals": sum(1 for n in nodes if n.kind == "client" and n.signal_quality == "weak"),
            },
        )

    @staticmethod
    def _resolve_guest_duration_minutes(req: GuestWifiEnableRequest) -> int:
        if req.duration_minutes is not None:
            return max(5, min(1440, int(req.duration_minutes)))
        mapping = {"1h": 60, "2h": 120, "4h": 240, "8h": 480}
        return mapping.get(req.duration or "2h", 120)

    @staticmethod
    def _pick_guest_ssid(wifi: WifiConfig, requested_index: int | None):
        if requested_index is not None:
            match = next((s for s in wifi.ssids if s.index == requested_index), None)
            if match is not None:
                return match
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message=f"SSID index {requested_index} not found on router '{wifi.router_id}'.",
                status_code=404,
                router_id=wifi.router_id,
            )
        guest = next((s for s in wifi.ssids if s.is_guest), None)
        if guest is not None:
            return guest
        secondary = next((s for s in wifi.ssids if s.index in (2, 3, 6)), None)
        if secondary is not None:
            return secondary
        if wifi.ssids:
            return wifi.ssids[-1]
        raise ZteHubError(
            code=ErrorCode.UNSUPPORTED_TAG,
            message=f"No Wi-Fi SSIDs available for Guest Wi-Fi on '{wifi.router_id}'.",
            status_code=404,
            router_id=wifi.router_id,
        )

    async def enable_guest_wifi(
        self,
        router_id: str,
        req: GuestWifiEnableRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Enable a designated Guest SSID for a fixed duration and persist its expiry timer."""
        self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        check_write_guard("wifi", dry_run=req.dry_run, confirm=req.confirm, config=self.settings, router_id=router_id)

        wifi_before = await self.get_wifi_config(router_id, fresh=True)
        target_ssid = self._pick_guest_ssid(wifi_before, req.ssid_index)
        duration_minutes = self._resolve_guest_duration_minutes(req)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=duration_minutes)

        before_dict = wifi_before.model_dump(mode="json")
        preview_timer = GuestWifiTimer(
            router_id=router_id,
            ssid_index=target_ssid.index,
            ssid=req.ssid or target_ssid.ssid,
            enabled_at=now,
            expires_at=expires_at,
            remaining_seconds=duration_minutes * 60,
            security_mode=target_ssid.security_mode,
            hidden=target_ssid.hidden,
            active=True,
        )
        target_payload = {
            "ssid_index": target_ssid.index,
            "ssid": preview_timer.ssid,
            "duration_minutes": duration_minutes,
            "expires_at": expires_at.isoformat(),
        }

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action="guest_wifi.enable",
                status="dry_run",
                dry_run=True,
                before=before_dict,
                after=preview_timer.model_dump(mode="json"),
                message=f"Dry-run preview for timed Guest Wi-Fi on {router_id} SSID #{target_ssid.index} ({duration_minutes}m)",
            )
            return WriteResult(
                router_id=router_id,
                module="wifi",
                action="guest_wifi.enable",
                dry_run=True,
                applied=False,
                before=before_dict,
                after=preview_timer.model_dump(mode="json"),
                target_payload=target_payload,
            )

        snap = save_snapshot(router_id=router_id, module="wifi", payload=before_dict, data_dir=self.settings.data_dir)
        client = self.get_client(router_id)
        updated_wifi = await client.update_wifi_config(
            WifiUpdateRequest(
                ssid_index=target_ssid.index,
                ssid=req.ssid,
                password=req.password,
                ssid_enabled=True,
                confirm=True,
            )
        )
        merged_for_router = await self.get_merged_devices(router_id=router_id, include_uplinks=False)
        self.poller.get_state(router_id).wifi = self.poller._reconcile_wifi_client_counts(
            updated_wifi, merged_for_router.devices
        )
        post_ssid = next((s for s in updated_wifi.ssids if s.index == target_ssid.index), None)
        if post_ssid is None or not post_ssid.enabled or (req.ssid is not None and post_ssid.ssid != req.ssid):
            warn_msg = f"WRITE_NOT_PERSISTED: Guest SSID #{target_ssid.index} did not report enabled on {router_id} after write."
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action="guest_wifi.enable",
                status="error",
                dry_run=False,
                before=before_dict,
                after=updated_wifi.model_dump(mode="json"),
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                message=warn_msg,
            )
            return WriteResult(
                router_id=router_id,
                module="wifi",
                action="guest_wifi.enable",
                dry_run=False,
                applied=False,
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                snapshot_id=snap.id,
                before=before_dict,
                after=updated_wifi.model_dump(mode="json"),
                target_payload=target_payload,
                warnings=[warn_msg],
            )

        qr_payload: str | None = None
        sec_mode = target_ssid.security_mode
        hidden_flag = target_ssid.hidden
        try:
            qr = await client.get_wifi_qr_secret(target_ssid.index)
            qr_payload = qr.wifi_qr_payload
            sec_mode = qr.security_mode
            hidden_flag = qr.hidden
        except Exception as exc:
            logger.debug("Optional QR fetch failed for guest Wi-Fi %s:%s: %s", router_id, target_ssid.index, exc)

        upsert_guest_timer(
            router_id=router_id,
            ssid_index=target_ssid.index,
            ssid=preview_timer.ssid,
            enabled_at=now,
            expires_at=expires_at,
            security_mode=sec_mode,
            hidden=hidden_flag,
            wifi_qr_payload=qr_payload,
            data_dir=self.settings.data_dir,
        )
        after_timer = GuestWifiTimer(
            router_id=router_id,
            ssid_index=target_ssid.index,
            ssid=preview_timer.ssid,
            enabled_at=now,
            expires_at=expires_at,
            remaining_seconds=duration_minutes * 60,
            security_mode=sec_mode,
            hidden=hidden_flag,
            wifi_qr_payload=qr_payload,
            active=True,
        ).model_dump(mode="json")

        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="guest_wifi.enable",
            status="ok",
            dry_run=False,
            before=before_dict,
            after=after_timer,
            message=f"Enabled Guest Wi-Fi '{preview_timer.ssid}' on {router_id} for {duration_minutes}m",
        )
        return WriteResult(
            router_id=router_id,
            module="wifi",
            action="guest_wifi.enable",
            dry_run=False,
            applied=True,
            snapshot_id=snap.id,
            before=before_dict,
            after=after_timer,
            target_payload=target_payload,
        )

    async def disable_guest_wifi(
        self,
        router_id: str,
        ssid_index: int,
        req: WriteGuard,
        actor: str = "ui",
    ) -> WriteResult:
        """Disable a Guest Wi-Fi SSID early and clear its auto-disable timer."""
        self.get_router_config(router_id)
        self._ensure_not_paused(router_id)
        check_write_guard("wifi", dry_run=req.dry_run, confirm=req.confirm, config=self.settings, router_id=router_id)

        wifi_before = await self.get_wifi_config(router_id, fresh=True)
        before_dict = wifi_before.model_dump(mode="json")
        after_preview = {"router_id": router_id, "ssid_index": ssid_index, "ssid_enabled": False}

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action="guest_wifi.disable",
                status="dry_run",
                dry_run=True,
                before=before_dict,
                after=after_preview,
                message=f"Dry-run preview for disabling Guest Wi-Fi SSID #{ssid_index} on {router_id}",
            )
            return WriteResult(
                router_id=router_id,
                module="wifi",
                action="guest_wifi.disable",
                dry_run=True,
                applied=False,
                before=before_dict,
                after=after_preview,
                target_payload=after_preview,
            )

        snap = save_snapshot(router_id=router_id, module="wifi", payload=before_dict, data_dir=self.settings.data_dir)
        updated_wifi = await self.get_client(router_id).update_wifi_config(
            WifiUpdateRequest(ssid_index=ssid_index, ssid_enabled=False, confirm=True)
        )
        self.poller.get_state(router_id).wifi = updated_wifi
        post_ssid = next((s for s in updated_wifi.ssids if s.index == ssid_index), None)
        if post_ssid is not None and post_ssid.enabled:
            warn_msg = f"WRITE_NOT_PERSISTED: Guest SSID #{ssid_index} is still enabled on {router_id} after disable."
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action="guest_wifi.disable",
                status="error",
                dry_run=False,
                before=before_dict,
                after=updated_wifi.model_dump(mode="json"),
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                message=warn_msg,
            )
            return WriteResult(
                router_id=router_id,
                module="wifi",
                action="guest_wifi.disable",
                dry_run=False,
                applied=False,
                error_code=ErrorCode.WRITE_NOT_PERSISTED.value,
                snapshot_id=snap.id,
                before=before_dict,
                after=updated_wifi.model_dump(mode="json"),
                target_payload=after_preview,
                warnings=[warn_msg],
            )
        deactivate_guest_timer(router_id, ssid_index, data_dir=self.settings.data_dir)
        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="guest_wifi.disable",
            status="ok",
            dry_run=False,
            before=before_dict,
            after=after_preview,
            message=f"Disabled Guest Wi-Fi SSID #{ssid_index} on {router_id}",
        )
        return WriteResult(
            router_id=router_id,
            module="wifi",
            action="guest_wifi.disable",
            dry_run=False,
            applied=True,
            snapshot_id=snap.id,
            before=before_dict,
            after=after_preview,
            target_payload=after_preview,
        )

    def list_guest_wifi_timers(self) -> list[GuestWifiTimer]:
        """Return active persisted Guest Wi-Fi timers with live remaining_seconds."""
        now = datetime.now(timezone.utc)
        rows = list_guest_timers(active_only=True, data_dir=self.settings.data_dir)
        timers: list[GuestWifiTimer] = []
        for row in rows:
            try:
                enabled_at = datetime.fromisoformat(row["enabled_at"])
                expires_at = datetime.fromisoformat(row["expires_at"])
            except ValueError:
                continue
            rem = max(0, int((expires_at - now).total_seconds()))
            timers.append(
                GuestWifiTimer(
                    router_id=row["router_id"],
                    ssid_index=row["ssid_index"],
                    ssid=row["ssid"],
                    enabled_at=enabled_at,
                    expires_at=expires_at,
                    remaining_seconds=rem,
                    security_mode=row.get("security_mode"),
                    hidden=bool(row.get("hidden")),
                    wifi_qr_payload=row.get("wifi_qr_payload"),
                    active=bool(row.get("active")),
                )
            )
        return timers

    async def schedule_idle_reboot(
        self,
        router_id: str,
        req: IdleRebootRequest,
        actor: str = "ui",
    ) -> WriteResult:
        """Schedule a Smart Idle Reboot guarded by traffic threshold & sustain window."""
        self.get_router_config(router_id)
        check_write_guard("reboot", dry_run=req.dry_run, confirm=req.confirm, config=self.settings, router_id=router_id)

        now = datetime.now(timezone.utc)
        threshold = max(1.0, float(req.threshold_kbps))
        sustain = max(5, int(req.sustain_seconds))
        max_wait = max(1, int(req.max_wait_minutes))
        expires_at = now + timedelta(minutes=max_wait)
        state = self.poller.get_state(router_id)
        current_kbps = (
            round(((state.status.rx_bps + state.status.tx_bps) / 8.0) / 1024.0, 2)
            if state.status is not None
            else None
        )

        existing = get_idle_reboot_job(router_id, data_dir=self.settings.data_dir) or {}
        preview_job = IdleRebootJob(
            router_id=router_id,
            status="waiting",
            threshold_kbps=threshold,
            sustain_seconds=sustain,
            max_wait_minutes=max_wait,
            created_at=now,
            expires_at=expires_at,
            idle_since=None,
            idle_elapsed_seconds=0,
            current_kbps=current_kbps,
        ).model_dump(mode="json")

        if req.dry_run:
            self._write_audit(
                actor=actor,
                router_id=router_id,
                action="reboot.idle_schedule",
                status="dry_run",
                dry_run=True,
                before=existing,
                after=preview_job,
                message=f"Dry-run preview for Smart Idle Reboot on {router_id} (< {threshold} KB/s for {sustain}s)",
            )
            return WriteResult(
                router_id=router_id,
                module="reboot",
                action="reboot.idle_schedule",
                dry_run=True,
                applied=False,
                before=existing,
                after=preview_job,
                target_payload={"threshold_kbps": threshold, "sustain_seconds": sustain, "max_wait_minutes": max_wait},
            )

        saved_row = upsert_idle_reboot_job(
            router_id=router_id,
            status="waiting",
            threshold_kbps=threshold,
            sustain_seconds=sustain,
            max_wait_minutes=max_wait,
            created_at=now,
            expires_at=expires_at,
            current_kbps=current_kbps,
            data_dir=self.settings.data_dir,
        )
        job_out = self._row_to_idle_reboot_job(saved_row, now=now).model_dump(mode="json")
        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="reboot.idle_schedule",
            status="ok",
            dry_run=False,
            before=existing,
            after=job_out,
            message=f"Scheduled Smart Idle Reboot on {router_id} (< {threshold} KB/s for {sustain}s)",
        )
        return WriteResult(
            router_id=router_id,
            module="reboot",
            action="reboot.idle_schedule",
            dry_run=False,
            applied=True,
            before=existing,
            after=job_out,
            target_payload={"threshold_kbps": threshold, "sustain_seconds": sustain, "max_wait_minutes": max_wait},
        )

    def cancel_idle_reboot(self, router_id: str, actor: str = "ui") -> IdleRebootJob:
        """Cancel a pending Smart Idle Reboot job."""
        self.get_router_config(router_id)
        existing = get_idle_reboot_job(router_id, data_dir=self.settings.data_dir)
        if existing is None:
            raise ZteHubError(
                code=ErrorCode.ROUTER_NOT_FOUND,
                message=f"No idle reboot job found for '{router_id}'.",
                status_code=404,
                router_id=router_id,
            )
        update_idle_reboot_state(router_id, status="cancelled", clear_idle_since=True, data_dir=self.settings.data_dir)
        updated = get_idle_reboot_job(router_id, data_dir=self.settings.data_dir) or existing
        self._write_audit(
            actor=actor,
            router_id=router_id,
            action="reboot.idle_cancel",
            status="ok",
            before=existing,
            after=updated,
            message=f"Cancelled Smart Idle Reboot for {router_id}",
        )
        return self._row_to_idle_reboot_job(updated)

    def list_idle_reboots(self) -> list[IdleRebootJob]:
        """Return persisted Smart Idle Reboot jobs."""
        now = datetime.now(timezone.utc)
        return [
            self._row_to_idle_reboot_job(row, now=now)
            for row in list_idle_reboot_jobs(data_dir=self.settings.data_dir)
        ]

    @staticmethod
    def _row_to_idle_reboot_job(row: dict[str, Any], *, now: datetime | None = None) -> IdleRebootJob:
        cur = now or datetime.now(timezone.utc)
        idle_since_dt = datetime.fromisoformat(row["idle_since"]) if row.get("idle_since") else None
        elapsed = max(0, int((cur - idle_since_dt).total_seconds())) if idle_since_dt else 0
        return IdleRebootJob(
            router_id=row["router_id"],
            status=row["status"],
            threshold_kbps=float(row["threshold_kbps"]),
            sustain_seconds=int(row["sustain_seconds"]),
            max_wait_minutes=int(row["max_wait_minutes"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            idle_since=idle_since_dt,
            idle_elapsed_seconds=elapsed,
            current_kbps=row.get("current_kbps"),
        )

    def get_automation_config(self) -> AutomationConfig:
        """Return webhook alert and weekly backup schedule configuration."""
        last_raw = get_last_scheduled_backups(data_dir=self.settings.data_dir)
        last_dt: dict[str, datetime | None] = {}
        for cfg in self.get_router_configs():
            iso = last_raw.get(cfg.id)
            try:
                last_dt[cfg.id] = datetime.fromisoformat(iso) if iso else None
            except ValueError:
                last_dt[cfg.id] = None
        return AutomationConfig(
            webhook_url=self.settings.alerts.webhook_url,
            auto_weekly_backup_enabled=bool(self.settings.backups.auto_weekly_enabled),
            backup_retention_per_router=int(self.settings.backups.retention_per_router),
            backup_interval_days=int(self.settings.backups.interval_days),
            last_backup_by_router=last_dt,
        )

    def update_automation_config(
        self,
        payload: AutomationConfigUpdate,
        actor: str = "ui",
    ) -> AutomationConfig:
        """Persist webhook URL and weekly config backup settings cleanly."""
        before = self.get_automation_config().model_dump(mode="json")
        if payload.webhook_url and payload.webhook_url.strip():
            candidate = payload.webhook_url.strip()
            if not candidate.lower().startswith(("http://", "https://")):
                raise ZteHubError(
                    code=ErrorCode.CONFIRMATION_REQUIRED,
                    message="Webhook URL must start with http:// or https://",
                    status_code=400,
                )
        updated_cfg = save_automation_config(
            webhook_url=payload.webhook_url,
            clear_webhook=payload.clear_webhook,
            auto_weekly_enabled=payload.auto_weekly_backup_enabled,
            retention_per_router=payload.backup_retention_per_router,
            interval_days=payload.backup_interval_days,
            data_dir=self.settings.data_dir,
        )
        self.settings = updated_cfg
        after_model = self.get_automation_config()
        self._write_audit(
            actor=actor,
            router_id=None,
            action="config.automation.update",
            status="ok",
            before=before,
            after=after_model.model_dump(mode="json"),
            message="Updated automation & alert settings",
        )
        return after_model

    def list_backups(self, router_id: str | None = None) -> list[StoredBackupItem]:
        """List stored local configuration backups."""
        return list_stored_backups(router_id=router_id, data_dir=self.settings.data_dir)

    def _write_audit(
        self,
        *,
        actor: str,
        router_id: str | None,
        action: str,
        status: str,
        dry_run: bool = False,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        error_code: str | None = None,
        message: str | None = None,
    ) -> None:
        valid_actor = actor if actor in ("ui", "mcp", "cli", "system") else "ui"
        valid_status = status if status in ("ok", "dry_run", "denied", "error") else "ok"
        write_audit_entry(
            actor=valid_actor,  # type: ignore[arg-type]
            router_id=router_id,
            action=action,
            status=valid_status,  # type: ignore[arg-type]
            dry_run=dry_run,
            before=before,
            after=after,
            error_code=error_code,
            message=message,
            data_dir=self.settings.data_dir,
        )
