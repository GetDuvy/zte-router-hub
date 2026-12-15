"""Fixture-backed mock ZTE client exercising real XML parsing and session management."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from app.config import RouterEntry
from app.errors import ErrorCode, ZteHubError
from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
    DhcpLease,
    DhcpUpdateRequest,
    DmzConfig,
    DmzUpdateRequest,
    DnsConfig,
    DnsUpdateRequest,
    ParentalControlRequest,
    ParentalControlRule,
    PonMetrics,
    PortForwardRequest,
    PortForwardRule,
    SessionState,
    StaticLeaseRequest,
    WanSummary,
    WifiConfig,
    WifiQrResponse,
    WifiUpdateRequest,
)
from app.zte.client import BaseZteClient
from app.zte.session import RouterSessionManager
from app.zte.tags import get_tag, is_tag_supported, normalize_model
from app.zte.xml_parser import (
    ZteXmlParseError,
    build_wifi_qr_payload,
    normalize_mac,
    parse_accessdev,
    parse_dhcp,
    parse_mac_filter,
    parse_pon,
    parse_status,
    parse_wan,
    parse_wifi,
    parse_wifi_qr,
    parse_xml_objects,
)

DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def default_mock_routers() -> list[RouterEntry]:
    """Return synthetic default routers used when ZTE_MOCK=true without config.yaml."""
    return [
        RouterEntry(
            id="router-1",
            name="Primary ONT",
            model="F6600P",
            role="primary_ont",
            base_url="http://192.168.1.1",
            username="admin",
            enabled=True,
        ),
        RouterEntry(
            id="router-2",
            name="Secondary AP",
            model="F670L",
            role="secondary_ap",
            base_url="http://192.168.1.2",
            username="admin",
            enabled=True,
        ),
    ]


class MockZteClient(BaseZteClient):
    """Mock ZTE router client backed by real F6600P/F670L XML fixtures."""

    def __init__(
        self,
        router_id: str,
        router_name: str = "",
        model: str = "F6600P",
        base_url: str = "http://192.168.1.1",
        username: str = "admin",
        session_manager: RouterSessionManager | None = None,
        fixtures_dir: Path | None = None,
    ) -> None:
        self.router_id = router_id
        self.router_name = router_name or router_id
        self.model = normalize_model(model)
        self.base_url = base_url.rstrip("/")
        self.username = username

        base_dir = fixtures_dir or DEFAULT_FIXTURES_DIR
        self._model_dir = base_dir / self.model.lower()
        if not self._model_dir.is_dir():
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message=f"Mock fixtures directory not found for model '{self.model}'.",
                status_code=501,
                router_id=router_id,
            )
        self.logout_count = 0
        self.login_count = 0
        self.reboot_count = 0
        self._poll_count = 0
        self._extra_rx_bytes = 0
        self._extra_tx_bytes = 0

        self._wifi_config: WifiConfig | None = None
        self._wifi_passwords: dict[int, str] = {}
        self._blocked_macs: list[str] | None = None
        self._dhcp_config: DhcpConfig | None = None
        self._port_forwards: list[PortForwardRule] = [
            PortForwardRule(
                id="pf-1",
                name="Demo-WebUI",
                protocol="TCP",
                external_port=8443,
                internal_ip="192.168.1.105",
                internal_port=443,
                enabled=False,
            )
        ]
        self._dmz_config: DmzConfig = DmzConfig(
            router_id=router_id,
            enabled=False,
            internal_ip=None,
        )
        self._dns_config: DnsConfig | None = None
        self._parental_controls: list[ParentalControlRule] = [
            ParentalControlRule(
                id="pc-1",
                name="Demo-Bedtime",
                mac="AA:BB:CC:DD:EE:03",
                enabled=False,
                schedule="22:00-06:00",
                days=["Mon", "Tue", "Wed", "Thu", "Fri"],
            )
        ]

        self.session_manager = session_manager or RouterSessionManager(router_id=router_id)
        self.session_manager.set_logout_callback(self._mock_logout)

    async def _mock_login(self) -> None:
        self.login_count += 1

    async def _mock_logout(self) -> None:
        self.logout_count += 1

    def _read_fixture(self, filename: str) -> str:
        path = self._model_dir / filename
        if not path.is_file():
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message=f"Fixture '{filename}' not found for model '{self.model}'",
                status_code=501,
                router_id=self.router_id,
            )
        return path.read_text(encoding="utf-8")

    async def get_status(self) -> dict[str, Any]:
        get_tag(self.model, "status", router_id=self.router_id)

        async def _action() -> dict[str, Any]:
            xml_text = self._read_fixture("status.xml")
            status = parse_status(xml_text)

            self._poll_count += 1
            wave = 0.5 + 0.5 * math.sin(self._poll_count * 0.65)
            # Simulate ~1.2-3.6 MB RX and ~0.3-1.0 MB TX per 10s poll for smooth UI sparklines.
            self._extra_rx_bytes += int(1_200_000 + wave * 2_400_000)
            self._extra_tx_bytes += int(300_000 + (1.0 - wave) * 700_000)

            status["rx_bytes"] = int(status.get("rx_bytes", 0)) + self._extra_rx_bytes
            status["tx_bytes"] = int(status.get("tx_bytes", 0)) + self._extra_tx_bytes
            status["uptime_seconds"] = int(status.get("uptime_seconds", 0)) + (self._poll_count - 1) * 10
            base_cpu = float(status.get("cpu_percent", 0.0))
            status["cpu_percent"] = round(max(1.0, min(95.0, base_cpu + 1.8 * math.sin(self._poll_count * 0.5))), 1)

            merged_caps = self.default_capabilities()
            merged_caps.update(status.get("capabilities", {}))
            status["capabilities"] = merged_caps
            return status

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_pon_metrics(self) -> PonMetrics:
        if not is_tag_supported(self.model, "pon"):
            async def _unsupported() -> PonMetrics:
                return PonMetrics(supported=False, signal_health="unavailable")

            return await self.session_manager.run_authenticated(self._mock_login, _unsupported)

        get_tag(self.model, "pon", router_id=self.router_id)

        async def _action() -> PonMetrics:
            xml_text = self._read_fixture("pon.xml")
            return parse_pon(xml_text, supported=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    def _ensure_wifi_state(self) -> WifiConfig:
        if self._wifi_config is None:
            xml_text = self._read_fixture("wifi.xml")
            self._wifi_config = parse_wifi(
                xml_text, router_id=self.router_id, router_name=self.router_name, model=self.model
            )
            objects = parse_xml_objects(xml_text)
            for idx, inst in enumerate(objects.get("OBJ_WLAN_AP_ID", []), start=1):
                raw_idx = inst.get("SsidIndex") or inst.get("Index") or str(idx)
                try:
                    ssid_idx = int(raw_idx)
                except ValueError:
                    ssid_idx = idx
                pw = inst.get("KeyPassphrase") or inst.get("PreSharedKey") or ""
                self._wifi_passwords.setdefault(ssid_idx, pw)
        return self._wifi_config

    def _ensure_dhcp_state(self) -> DhcpConfig:
        if self._dhcp_config is None:
            xml_text = self._read_fixture("dhcp.xml")
            self._dhcp_config = parse_dhcp(xml_text, router_id=self.router_id)
        return self._dhcp_config

    def _ensure_blocked_macs_state(self) -> list[str]:
        if self._blocked_macs is None:
            xml_text = self._read_fixture("mac_filter.xml")
            self._blocked_macs = parse_mac_filter(xml_text)
        return self._blocked_macs

    def _ensure_dns_state(self) -> DnsConfig:
        if self._dns_config is None:
            dhcp = self._ensure_dhcp_state()
            servers = list(dhcp.dns_servers) if dhcp.dns_servers else ["192.168.1.1", "1.1.1.1"]
            self._dns_config = DnsConfig(
                router_id=self.router_id,
                dns_servers=servers,
                domain_name="home.arpa",
                dns_server_source="custom" if servers else "isp",
            )
        return self._dns_config

    async def get_wifi_config(self) -> WifiConfig:
        get_tag(self.model, "wifi", router_id=self.router_id)

        async def _action() -> WifiConfig:
            return self._ensure_wifi_state().model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_wifi_qr_secret(self, ssid_index: int) -> WifiQrResponse:
        get_tag(self.model, "wifi", router_id=self.router_id)

        async def _action() -> WifiQrResponse:
            wifi = self._ensure_wifi_state()
            target_ssid = next((s for s in wifi.ssids if s.index == ssid_index), None)
            if target_ssid is not None and ssid_index in self._wifi_passwords:
                pw = self._wifi_passwords[ssid_index]
                payload = build_wifi_qr_payload(target_ssid.ssid, pw, target_ssid.security_mode, target_ssid.hidden)
                return WifiQrResponse(
                    router_id=self.router_id,
                    ssid_index=ssid_index,
                    ssid=target_ssid.ssid,
                    security_mode=target_ssid.security_mode,
                    hidden=target_ssid.hidden,
                    wifi_qr_payload=payload,
                )

            xml_text = self._read_fixture("wifi.xml")
            try:
                return parse_wifi_qr(xml_text, router_id=self.router_id, ssid_index=ssid_index)
            except ZteXmlParseError as exc:
                raise ZteHubError(
                    code=ErrorCode.UNSUPPORTED_TAG,
                    message=str(exc),
                    status_code=404,
                    router_id=self.router_id,
                ) from exc

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_connected_devices(self) -> list[ConnectedDevice]:
        get_tag(self.model, "devices", router_id=self.router_id)

        async def _action() -> list[ConnectedDevice]:
            xml_text = self._read_fixture("accessdev.xml")
            return parse_accessdev(xml_text, router_id=self.router_id, router_name=self.router_name)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_dhcp_config(self) -> DhcpConfig:
        get_tag(self.model, "dhcp", router_id=self.router_id)

        async def _action() -> DhcpConfig:
            return self._ensure_dhcp_state().model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_wan_summary(self, danger_zone_unlocked: bool = False) -> WanSummary:
        get_tag(self.model, "wan", router_id=self.router_id)

        async def _action() -> WanSummary:
            xml_text = self._read_fixture("wan.xml")
            return parse_wan(xml_text, router_id=self.router_id, danger_zone_unlocked=danger_zone_unlocked)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_blocked_macs(self) -> list[str]:
        get_tag(self.model, "mac_filter", router_id=self.router_id)

        async def _action() -> list[str]:
            return list(self._ensure_blocked_macs_state())

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_session_state(self) -> SessionState:
        return self.session_manager.get_state()

    async def pause(self) -> SessionState:
        return await self.session_manager.pause()

    async def resume(self) -> SessionState:
        return await self.session_manager.resume()

    async def logout(self) -> None:
        await self.session_manager.logout()

    async def close(self) -> None:
        await self.session_manager.logout()

    async def update_wifi_config(self, req: WifiUpdateRequest) -> WifiConfig:
        get_tag(self.model, "wifi", router_id=self.router_id)

        async def _action() -> WifiConfig:
            wifi = self._ensure_wifi_state()
            if req.band_steering_enabled is not None:
                wifi.band_steering_enabled = req.band_steering_enabled

            if req.band is not None:
                for radio in wifi.radios:
                    if radio.band == req.band:
                        if req.radio_enabled is not None:
                            radio.enabled = req.radio_enabled
                        if req.channel is not None:
                            radio.channel = req.channel
                        if req.channel_width_mhz is not None:
                            radio.channel_width_mhz = req.channel_width_mhz
                        if req.tx_power_percent is not None:
                            radio.tx_power_percent = req.tx_power_percent
                        break

            has_ssid_changes = any(
                v is not None for v in (req.ssid, req.password, req.ssid_enabled, req.hidden)
            )
            if req.ssid_index is not None or has_ssid_changes:
                target_ssid = None
                if req.ssid_index is not None:
                    target_ssid = next((s for s in wifi.ssids if s.index == req.ssid_index), None)
                elif req.band is not None:
                    target_ssid = next((s for s in wifi.ssids if s.band == req.band), None)
                elif wifi.ssids:
                    target_ssid = wifi.ssids[0]

                if target_ssid is not None:
                    if req.ssid is not None:
                        target_ssid.ssid = req.ssid
                    if req.ssid_enabled is not None:
                        target_ssid.enabled = req.ssid_enabled
                    if req.hidden is not None:
                        target_ssid.hidden = req.hidden
                    if req.password is not None:
                        self._wifi_passwords[target_ssid.index] = req.password
                        target_ssid.password_masked = "••••••••" if req.password else ""
                        target_ssid.password_available = bool(req.password)

            return wifi.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def block_mac(self, mac: str) -> list[str]:
        get_tag(self.model, "mac_filter", router_id=self.router_id)
        norm_mac = normalize_mac(mac)

        async def _action() -> list[str]:
            macs = self._ensure_blocked_macs_state()
            if norm_mac and norm_mac not in macs:
                macs.append(norm_mac)
            return list(macs)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def unblock_mac(self, mac: str) -> list[str]:
        get_tag(self.model, "mac_filter", router_id=self.router_id)
        norm_mac = normalize_mac(mac)

        async def _action() -> list[str]:
            macs = self._ensure_blocked_macs_state()
            self._blocked_macs = [m for m in macs if m != norm_mac]
            return list(self._blocked_macs)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def set_static_lease(self, req: StaticLeaseRequest) -> DhcpConfig:
        get_tag(self.model, "dhcp", router_id=self.router_id)
        norm_mac = normalize_mac(req.mac)

        async def _action() -> DhcpConfig:
            dhcp = self._ensure_dhcp_state()
            if req.action == "add":
                existing = next((l for l in dhcp.leases if l.mac == norm_mac), None)
                if existing is not None:
                    existing.ip = req.ip
                    if req.hostname:
                        existing.hostname = req.hostname
                    existing.is_static = True
                else:
                    dhcp.leases.append(
                        DhcpLease(
                            mac=norm_mac,
                            ip=req.ip,
                            hostname=req.hostname,
                            expires_seconds=None,
                            is_static=True,
                        )
                    )
            else:
                dhcp.leases = [l for l in dhcp.leases if l.mac != norm_mac]
            return dhcp.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def update_dhcp_config(self, req: DhcpUpdateRequest) -> DhcpConfig:
        get_tag(self.model, "dhcp", router_id=self.router_id)

        async def _action() -> DhcpConfig:
            dhcp = self._ensure_dhcp_state()
            if req.enabled is not None:
                dhcp.enabled = req.enabled
            if req.start_ip is not None:
                dhcp.start_ip = req.start_ip
            if req.end_ip is not None:
                dhcp.end_ip = req.end_ip
            if req.lease_time_seconds is not None:
                dhcp.lease_time_seconds = req.lease_time_seconds
            if req.dns_servers is not None:
                cleaned = [s.strip() for s in req.dns_servers if s and s.strip() and s.strip() != "0.0.0.0"]
                dhcp.dns_servers = cleaned
                dns_state = self._ensure_dns_state()
                dns_state.dns_servers = list(cleaned)
                dns_state.dns_server_source = "custom" if cleaned else "isp"
            if req.domain_name is not None:
                dns_state = self._ensure_dns_state()
                dns_state.domain_name = req.domain_name or None
            return dhcp.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_port_forwards(self) -> list[PortForwardRule]:
        async def _action() -> list[PortForwardRule]:
            return [rule.model_copy(deep=True) for rule in self._port_forwards]

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def set_port_forward(self, req: PortForwardRequest) -> list[PortForwardRule]:
        async def _action() -> list[PortForwardRule]:
            if req.action == "add":
                existing = next(
                    (
                        r
                        for r in self._port_forwards
                        if r.name == req.name or (r.protocol == req.protocol and r.external_port == req.external_port)
                    ),
                    None,
                )
                if existing is not None:
                    existing.name = req.name
                    existing.protocol = req.protocol
                    existing.external_port = req.external_port
                    existing.internal_ip = req.internal_ip
                    existing.internal_port = req.internal_port
                    existing.enabled = req.enabled
                else:
                    next_num = len(self._port_forwards) + 1
                    existing_ids = {r.id for r in self._port_forwards}
                    while f"pf-{next_num}" in existing_ids:
                        next_num += 1
                    self._port_forwards.append(
                        PortForwardRule(
                            id=f"pf-{next_num}",
                            name=req.name,
                            protocol=req.protocol,
                            external_port=req.external_port,
                            internal_ip=req.internal_ip,
                            internal_port=req.internal_port,
                            enabled=req.enabled,
                        )
                    )
            else:
                self._port_forwards = [
                    r
                    for r in self._port_forwards
                    if not (
                        r.name == req.name or (r.protocol == req.protocol and r.external_port == req.external_port)
                    )
                ]
            return [rule.model_copy(deep=True) for rule in self._port_forwards]

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_dmz_config(self) -> DmzConfig:
        async def _action() -> DmzConfig:
            return self._dmz_config.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def set_dmz_config(self, req: DmzUpdateRequest) -> DmzConfig:
        async def _action() -> DmzConfig:
            self._dmz_config = DmzConfig(
                router_id=self.router_id,
                enabled=req.enabled,
                internal_ip=req.internal_ip if req.internal_ip else None,
            )
            return self._dmz_config.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_dns_config(self) -> DnsConfig:
        async def _action() -> DnsConfig:
            return self._ensure_dns_state().model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def set_dns_config(self, req: DnsUpdateRequest) -> DnsConfig:
        async def _action() -> DnsConfig:
            cleaned = [s.strip() for s in req.dns_servers if s and s.strip() and s.strip() != "0.0.0.0"]
            dhcp = self._ensure_dhcp_state()
            dhcp.dns_servers = list(cleaned)
            self._dns_config = DnsConfig(
                router_id=self.router_id,
                dns_servers=list(cleaned),
                domain_name=req.domain_name,
                dns_server_source="custom" if cleaned else "isp",
            )
            return self._dns_config.model_copy(deep=True)

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def get_parental_controls(self) -> list[ParentalControlRule]:
        async def _action() -> list[ParentalControlRule]:
            return [rule.model_copy(deep=True) for rule in self._parental_controls]

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def set_parental_control(self, req: ParentalControlRequest) -> list[ParentalControlRule]:
        norm_mac = normalize_mac(req.mac)

        async def _action() -> list[ParentalControlRule]:
            if req.action == "add":
                existing = next(
                    (r for r in self._parental_controls if r.mac == norm_mac or r.name == req.name),
                    None,
                )
                if existing is not None:
                    existing.name = req.name
                    existing.mac = norm_mac
                    existing.enabled = req.enabled
                    existing.schedule = req.schedule
                    existing.days = list(req.days)
                else:
                    next_num = len(self._parental_controls) + 1
                    existing_ids = {r.id for r in self._parental_controls}
                    while f"pc-{next_num}" in existing_ids:
                        next_num += 1
                    self._parental_controls.append(
                        ParentalControlRule(
                            id=f"pc-{next_num}",
                            name=req.name,
                            mac=norm_mac,
                            enabled=req.enabled,
                            schedule=req.schedule,
                            days=list(req.days),
                        )
                    )
            else:
                self._parental_controls = [
                    r for r in self._parental_controls if not (r.mac == norm_mac or r.name == req.name)
                ]
            return [rule.model_copy(deep=True) for rule in self._parental_controls]

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def reboot(self) -> dict[str, Any]:
        async def _action() -> dict[str, Any]:
            self.reboot_count += 1
            return {
                "router_id": self.router_id,
                "rebooting": True,
                "reboot_count": self.reboot_count,
            }

        return await self.session_manager.run_authenticated(self._mock_login, _action)

    async def download_config_backup(self) -> tuple[str, bytes]:
        async def _action() -> tuple[str, bytes]:
            wifi = self._ensure_wifi_state()
            dhcp = self._ensure_dhcp_state()
            dns = self._ensure_dns_state()
            ssid_lines = "\n".join(
                f'      <Ssid index="{s.index}" band="{xml_escape(s.band)}" '
                f'name="{xml_escape(s.ssid)}" enabled="{int(s.enabled)}" hidden="{int(s.hidden)}" />'
                for s in wifi.ssids
            )
            dns_lines = "\n".join(
                f'      <Server>{xml_escape(srv)}</Server>' for srv in dns.dns_servers
            )
            xml_doc = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                "<ZteMockBackup>\n"
                f'  <Router id="{xml_escape(self.router_id)}" model="{xml_escape(self.model)}" '
                f'name="{xml_escape(self.router_name)}" />\n'
                "  <Wifi>\n"
                f"    <BandSteering>{int(wifi.band_steering_enabled)}</BandSteering>\n"
                "    <Ssids>\n"
                f"{ssid_lines}\n"
                "    </Ssids>\n"
                "  </Wifi>\n"
                "  <Dhcp>\n"
                f"    <Enabled>{int(dhcp.enabled)}</Enabled>\n"
                f"    <StaticLeasesCount>{sum(1 for l in dhcp.leases if l.is_static)}</StaticLeasesCount>\n"
                "  </Dhcp>\n"
                "  <Dns>\n"
                f'    <Domain>{xml_escape(dns.domain_name or "")}</Domain>\n'
                f"{dns_lines}\n"
                "  </Dns>\n"
                "  <Dmz>\n"
                f"    <Enabled>{int(self._dmz_config.enabled)}</Enabled>\n"
                f'    <InternalIp>{xml_escape(self._dmz_config.internal_ip or "")}</InternalIp>\n'
                "  </Dmz>\n"
                "</ZteMockBackup>\n"
            )
            filename = f"{self.router_id}_{self.model.lower()}_config.bin"
            return filename, xml_doc.encode("utf-8")

        return await self.session_manager.run_authenticated(self._mock_login, _action)
