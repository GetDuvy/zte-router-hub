"""Abstract base client and live HTTP client for ZTE F6600P/F670L routers."""

from __future__ import annotations

import logging
import re
import secrets
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from app.errors import ErrorCode, ZteHubError
from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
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
from app.zte import auth as zte_auth
from app.zte.session import RouterSessionManager
from app.zte.tags import get_live_endpoints, is_tag_supported, normalize_model
from app.zte.xml_parser import (
    ZteXmlParseError,
    extract_encoded_fields,
    extract_zte_error,
    normalize_mac,
    parse_accessdev,
    parse_dhcp,
    parse_dmz,
    parse_dns,
    parse_mac_filter,
    parse_parental_controls,
    parse_pon,
    parse_port_forwards,
    parse_status,
    parse_wan,
    parse_wifi,
    parse_wifi_qr,
    parse_xml_objects,
)

logger = logging.getLogger(__name__)

_PERMISSION_KEYWORDS = ("permission", "privilege", "authority", "no right", "user role", "forbidden")
_SESSION_EXPIRED_KEYWORDS = ("session timeout", "sessiontimeout", "need login", "not login", "please login")


class BaseZteClient(ABC):
    """Abstract router client contract implemented by LiveZteClient and MockZteClient."""

    router_id: str
    router_name: str
    model: str
    base_url: str

    def default_capabilities(self) -> dict[str, bool]:
        """Compute baseline model capability flags."""
        norm_model = normalize_model(self.model)
        return {
            "pon": is_tag_supported(norm_model, "pon"),
            "wifi": is_tag_supported(norm_model, "wifi"),
            "wifi_6": norm_model == "F6600P",
            "devices": is_tag_supported(norm_model, "devices"),
            "dhcp": is_tag_supported(norm_model, "dhcp"),
            "wan": is_tag_supported(norm_model, "wan"),
            "mac_filter": is_tag_supported(norm_model, "mac_filter"),
        }

    @abstractmethod
    async def get_status(self) -> dict[str, Any]:
        """Fetch and parse raw router status fields."""

    @abstractmethod
    async def get_pon_metrics(self) -> PonMetrics:
        """Fetch GPON optical transceiver telemetry."""

    @abstractmethod
    async def get_wifi_config(self) -> WifiConfig:
        """Fetch Wi-Fi radios and SSIDs (with masked passphrases)."""

    @abstractmethod
    async def get_wifi_qr_secret(self, ssid_index: int) -> WifiQrResponse:
        """Fetch an SSID's on-demand Wi-Fi QR payload."""

    @abstractmethod
    async def get_connected_devices(self) -> list[ConnectedDevice]:
        """Fetch connected Wi-Fi and LAN devices reported by this router."""

    @abstractmethod
    async def get_dhcp_config(self) -> DhcpConfig:
        """Fetch DHCPv4 server state and active lease table."""

    @abstractmethod
    async def get_wan_summary(self, danger_zone_unlocked: bool = False) -> WanSummary:
        """Fetch read-only WAN / VLAN / TR-069 summary."""

    @abstractmethod
    async def get_blocked_macs(self) -> list[str]:
        """Fetch firewall MAC filter blocklist."""

    @abstractmethod
    async def get_session_state(self) -> SessionState:
        """Return current per-router session state."""

    @abstractmethod
    async def pause(self) -> SessionState:
        """Pause polling and cleanly log out of the router session."""

    @abstractmethod
    async def resume(self) -> SessionState:
        """Resume polling for this router."""

    @abstractmethod
    async def logout(self) -> None:
        """Cleanly log out of the router session."""

    @abstractmethod
    async def close(self) -> None:
        """Close underlying network/session resources cleanly."""

    @abstractmethod
    async def update_wifi_config(self, req: WifiUpdateRequest) -> WifiConfig:
        """Apply Wi-Fi radio, band steering, or SSID settings on the router."""

    @abstractmethod
    async def block_mac(self, mac: str) -> list[str]:
        """Add a MAC address to the router's MAC filter blocklist."""

    @abstractmethod
    async def unblock_mac(self, mac: str) -> list[str]:
        """Remove a MAC address from the router's MAC filter blocklist."""

    @abstractmethod
    async def set_static_lease(self, req: StaticLeaseRequest) -> DhcpConfig:
        """Add or delete a static DHCPv4 MAC-to-IP reservation."""

    @abstractmethod
    async def update_dhcp_config(self, req: DhcpUpdateRequest) -> DhcpConfig:
        """Update DHCPv4 server pool, lease duration, and LAN DNS settings."""

    @abstractmethod
    async def get_port_forwards(self) -> list[PortForwardRule]:
        """Fetch configured port forwarding rules."""

    @abstractmethod
    async def set_port_forward(self, req: PortForwardRequest) -> list[PortForwardRule]:
        """Add or delete a port forwarding rule."""

    @abstractmethod
    async def get_dmz_config(self) -> DmzConfig:
        """Fetch DMZ host configuration."""

    @abstractmethod
    async def set_dmz_config(self, req: DmzUpdateRequest) -> DmzConfig:
        """Update DMZ host configuration."""

    @abstractmethod
    async def get_dns_config(self) -> DnsConfig:
        """Fetch local DNS server and domain configuration."""

    @abstractmethod
    async def set_dns_config(self, req: DnsUpdateRequest) -> DnsConfig:
        """Update local DNS server and domain configuration."""

    @abstractmethod
    async def get_parental_controls(self) -> list[ParentalControlRule]:
        """Fetch configured parental control rules."""

    @abstractmethod
    async def set_parental_control(self, req: ParentalControlRequest) -> list[ParentalControlRule]:
        """Add or delete a parental control MAC schedule rule."""

    @abstractmethod
    async def reboot(self) -> dict[str, Any]:
        """Trigger a router reboot."""

    @abstractmethod
    async def download_config_backup(self) -> tuple[str, bytes]:
        """Download the router configuration backup file as (filename, raw_bytes)."""


class LiveZteClient(BaseZteClient):
    """Live HTTP/XML client for ZTE F6600P and F670L routers over local LAN."""

    def __init__(
        self,
        router_id: str,
        router_name: str = "",
        model: str = "F6600P",
        base_url: str = "http://192.168.1.1",
        username: str = "admin",
        password: str = "",
        password_provider: Callable[[], str] | None = None,
        session_manager: RouterSessionManager | None = None,
        timeout_seconds: float = 10.0,
        verify_ssl: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.router_id = router_id
        self.router_name = router_name or router_id
        self.model = normalize_model(model)
        self.base_url = base_url.rstrip("/")
        self.username = username
        self._password = password
        self._password_provider = password_provider
        self._sess_token: str | None = None
        self._active_menu_view: str | None = None
        self._get_encode: bool = False
        self._set_encode: bool = False
        self._integ_check: bool = False
        self._rsa_public_key_pem: str | None = None

        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            verify=verify_ssl,
            follow_redirects=True,
            transport=transport,
        )
        self.session_manager = session_manager or RouterSessionManager(router_id=router_id)
        self.session_manager.set_logout_callback(self._perform_logout)

    def _resolve_password(self) -> str:
        if self._password_provider is not None:
            return self._password_provider()
        return self._password

    async def _perform_login(self) -> None:
        password = self._resolve_password()
        if not password:
            raise ZteHubError(
                code=ErrorCode.AUTH_LOCKED,
                message=f"No credentials configured for router '{self.router_id}'",
                status_code=423,
                router_id=self.router_id,
            )
        result = await zte_auth.login(
            client=self._http,
            username=self.username,
            password=password,
            router_id=self.router_id,
            check_common_lib=True,
        )
        self._sess_token = result.sess_token
        self._get_encode = bool(result.comm_conf.get("getEncode"))
        self._set_encode = bool(result.comm_conf.get("setEncode"))
        self._integ_check = bool(result.comm_conf.get("IntegCheck"))
        self._rsa_public_key_pem = result.rsa_public_key_pem
        self._active_menu_view = None

    async def _perform_logout(self) -> None:
        token = self._sess_token
        self._sess_token = None
        self._active_menu_view = None
        await zte_auth.logout(self._http, sess_token=token, router_id=self.router_id)

    async def _ensure_menu_view(self, page_id: str, module: str) -> None:
        if not page_id or self._active_menu_view == page_id:
            return
        try:
            resp = await self._http.get(
                "/",
                params={"_type": "menuView", "_tag": page_id, "Menu3Location": "0"},
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
        except httpx.RequestError as exc:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' unreachable while loading view '{page_id}': {exc}",
                status_code=503,
                router_id=self.router_id,
            ) from exc

        if resp.status_code == 403:
            raise ZteHubError(
                code=ErrorCode.PERMISSION_DENIED_USER_ROLE,
                message=f"Router '{self.router_id}' denied view '{page_id}' for user '{self.username}'",
                status_code=403,
                router_id=self.router_id,
                details={"module": module, "page": page_id},
            )
        if resp.status_code >= 500:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' returned HTTP {resp.status_code} for view '{page_id}'",
                status_code=503,
                router_id=self.router_id,
            )
        refreshed_token = zte_auth.extract_session_tmp_token(resp.text)
        if refreshed_token:
            self._sess_token = refreshed_token
        self._active_menu_view = page_id

    def _validate_xml_response(
        self,
        resp: httpx.Response,
        *,
        tag: str,
        module: str,
        action_desc: str = "fetching",
    ) -> str:
        if resp.status_code == 403:
            raise ZteHubError(
                code=ErrorCode.PERMISSION_DENIED_USER_ROLE,
                message=f"Router '{self.router_id}' denied access to '{module}' for user '{self.username}'",
                status_code=403,
                router_id=self.router_id,
                details={"module": module, "tag": tag},
            )
        if resp.status_code >= 500:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' returned HTTP {resp.status_code} for '{module}'",
                status_code=503,
                router_id=self.router_id,
            )

        text = resp.text
        if "<ajax_response_xml_root" not in text and "login_entry" in text.lower():
            self._sess_token = None
            self._active_menu_view = None
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' returned login redirect for '{module}'",
                status_code=503,
                router_id=self.router_id,
            )

        try:
            zte_err = extract_zte_error(text)
        except ZteXmlParseError as exc:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Malformed XML response from router '{self.router_id}' for '{module}': {exc}",
                status_code=503,
                router_id=self.router_id,
            ) from exc

        if zte_err is not None:
            err_id, err_str = zte_err
            lowered = err_str.lower()
            if any(kw in lowered for kw in _PERMISSION_KEYWORDS):
                raise ZteHubError(
                    code=ErrorCode.PERMISSION_DENIED_USER_ROLE,
                    message=f"Permission denied on '{module}': {err_str}",
                    status_code=403,
                    router_id=self.router_id,
                    details={"error_id": err_id, "module": module},
                )
            if any(kw in lowered for kw in _SESSION_EXPIRED_KEYWORDS):
                self._sess_token = None
                self._active_menu_view = None
                raise ZteHubError(
                    code=ErrorCode.ROUTER_UNREACHABLE,
                    message=f"Session expired while {action_desc} '{module}': {err_str}",
                    status_code=503,
                    router_id=self.router_id,
                    details={"error_id": err_id, "module": module},
                )
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message=f"Router error on '{module}' ({tag}): {err_str}",
                status_code=501,
                router_id=self.router_id,
                details={"error_id": err_id, "module": module, "tag": tag},
            )
        return text

    async def _fetch_tag_xml_unlocked(
        self,
        page_id: str,
        tag: str,
        extra_params: dict[str, str] | None = None,
        module: str = "",
    ) -> str:
        await self._ensure_menu_view(page_id, module=module)
        params: dict[str, str] = {"_type": "menuData", "_tag": tag}
        if extra_params:
            params.update(extra_params)

        try:
            resp = await self._http.get(
                "/",
                params=params,
                headers={"X-Requested-With": "XMLHttpRequest"},
            )
        except httpx.RequestError as exc:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' unreachable while fetching '{module}': {exc}",
                status_code=503,
                router_id=self.router_id,
            ) from exc

        return self._validate_xml_response(resp, tag=tag, module=module, action_desc="fetching")

    async def _post_tag_xml_unlocked(
        self,
        page_id: str,
        tag: str,
        form_fields: dict[str, str],
        module: str = "",
        encode_fields: tuple[str, ...] = (),
    ) -> str:
        await self._ensure_menu_view(page_id, module=module)
        payload = dict(form_fields)
        headers: dict[str, str] = {
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        }

        encoded_key_iv: str | None = None
        if self._set_encode and encode_fields:
            crypto_key = "".join(str(secrets.randbelow(10)) for _ in range(16))
            crypto_iv = "".join(str(secrets.randbelow(10)) for _ in range(16))
            encoded_any = False
            if self._rsa_public_key_pem:
                for field_name in encode_fields:
                    if field_name in payload and payload[field_name]:
                        payload[field_name] = zte_auth.encode_zte_value(
                            payload[field_name], crypto_key, crypto_iv
                        )
                        encoded_any = True
                if encoded_any:
                    encoded_key_iv = zte_auth.encode_zte_key_iv(
                        crypto_key, crypto_iv, self._rsa_public_key_pem
                    )
            elif self._sess_token:
                for field_name in encode_fields:
                    if field_name in payload and payload[field_name]:
                        payload[field_name] = zte_auth.encode_zte_value(
                            payload[field_name], self._sess_token, self._sess_token[::-1]
                        )

        pairs = [(k, v) for k, v in payload.items() if k not in {"_sessionTOKEN", "encode"}]
        if encoded_key_iv is not None:
            pairs.append(("encode", encoded_key_iv))
        if self._sess_token:
            pairs.append(("_sessionTOKEN", self._sess_token))
        post_body = urlencode(pairs, quote_via=quote)

        if self._integ_check and self._rsa_public_key_pem:
            headers["Check"] = zte_auth.build_integrity_check_header(post_body, self._rsa_public_key_pem)

        try:
            resp = await self._http.post(
                "/",
                params={"_type": "menuData", "_tag": tag},
                content=post_body.encode("utf-8"),
                headers=headers,
            )
        except httpx.RequestError as exc:
            raise ZteHubError(
                code=ErrorCode.ROUTER_UNREACHABLE,
                message=f"Router '{self.router_id}' unreachable while updating '{module}': {exc}",
                status_code=503,
                router_id=self.router_id,
            ) from exc

        return self._validate_xml_response(resp, tag=tag, module=module, action_desc="updating")

    async def _fetch_module_xmls(self, module: str, *, allow_partial: bool = False) -> list[str]:
        endpoints = get_live_endpoints(self.model, module, router_id=self.router_id)

        async def _do_fetch() -> list[str]:
            payloads: list[str] = []
            for idx, (page_id, tag, extra_params) in enumerate(endpoints):
                try:
                    xml = await self._fetch_tag_xml_unlocked(
                        page_id=page_id,
                        tag=tag,
                        extra_params=extra_params,
                        module=module,
                    )
                    payloads.append(xml)
                except ZteHubError as exc:
                    if allow_partial and idx > 0 and exc.code == ErrorCode.UNSUPPORTED_TAG:
                        continue
                    raise
            return payloads

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def get_status(self) -> dict[str, Any]:
        endpoints = list(get_live_endpoints(self.model, "status", router_id=self.router_id))
        # Also include DHCP basic cfg to populate dhcp_server_enabled in RouterStatus
        endpoints.append(("lanMgrIpv4", "Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua", {}))

        async def _do_fetch() -> list[str]:
            payloads: list[str] = []
            for idx, (page_id, tag, extra_params) in enumerate(endpoints):
                try:
                    payloads.append(
                        await self._fetch_tag_xml_unlocked(
                            page_id=page_id,
                            tag=tag,
                            extra_params=extra_params,
                            module="status",
                        )
                    )
                except ZteHubError as exc:
                    if idx > 0 and exc.code in (ErrorCode.UNSUPPORTED_TAG, ErrorCode.PERMISSION_DENIED_USER_ROLE):
                        continue
                    raise
            return payloads

        xmls = await self.session_manager.run_authenticated(self._perform_login, _do_fetch)
        status = parse_status(xmls[0], extra_xmls=xmls[1:])
        merged_caps = self.default_capabilities()
        merged_caps.update(status.get("capabilities", {}))
        status["capabilities"] = merged_caps
        return status

    async def get_pon_metrics(self) -> PonMetrics:
        xmls = await self._fetch_module_xmls("pon", allow_partial=True)
        return parse_pon(xmls[0], supported=True)

    async def get_wifi_config(self) -> WifiConfig:
        xmls = await self._fetch_module_xmls("wifi", allow_partial=True)
        token = self._sess_token if self._get_encode else None
        return parse_wifi(
            xmls[0],
            router_id=self.router_id,
            router_name=self.router_name,
            model=self.model,
            extra_xmls=xmls[1:],
            sess_token=token,
        )

    async def get_wifi_qr_secret(self, ssid_index: int) -> WifiQrResponse:
        async def _do_fetch() -> str:
            return await self._fetch_tag_xml_unlocked(
                page_id="wlanBasic",
                tag="wlan_wlansssidconf_lua.lua",
                module="wifi",
            )

        xml_text = await self.session_manager.run_authenticated(self._perform_login, _do_fetch)
        token = self._sess_token if self._get_encode else None
        try:
            return parse_wifi_qr(xml_text, router_id=self.router_id, ssid_index=ssid_index, sess_token=token)
        except ZteXmlParseError as exc:
            raise ZteHubError(
                code=ErrorCode.UNSUPPORTED_TAG,
                message=str(exc),
                status_code=404,
                router_id=self.router_id,
            ) from exc

    async def get_connected_devices(self) -> list[ConnectedDevice]:
        xmls = await self._fetch_module_xmls("devices", allow_partial=True)
        return parse_accessdev(
            xmls[0],
            router_id=self.router_id,
            router_name=self.router_name,
            extra_xmls=xmls[1:],
        )

    async def get_dhcp_config(self) -> DhcpConfig:
        async def _do_fetch() -> DhcpConfig:
            endpoints = get_live_endpoints(self.model, "dhcp", router_id=self.router_id)
            xmls: list[str] = []
            for idx, (page_id, tag, extra_params) in enumerate(endpoints):
                try:
                    xmls.append(
                        await self._fetch_tag_xml_unlocked(
                            page_id=page_id,
                            tag=tag,
                            extra_params=extra_params,
                            module="dhcp",
                        )
                    )
                except ZteHubError as exc:
                    if idx > 0 and exc.code == ErrorCode.UNSUPPORTED_TAG:
                        continue
                    raise
            token = self._sess_token if self._get_encode else None
            return parse_dhcp(xmls[0], router_id=self.router_id, extra_xmls=xmls[1:], sess_token=token)

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def get_wan_summary(self, danger_zone_unlocked: bool = False) -> WanSummary:
        xmls = await self._fetch_module_xmls("wan", allow_partial=True)
        return parse_wan(xmls[0], router_id=self.router_id, danger_zone_unlocked=danger_zone_unlocked)

    async def get_blocked_macs(self) -> list[str]:
        xmls = await self._fetch_module_xmls("mac_filter", allow_partial=True)
        return parse_mac_filter(xmls[0], extra_xmls=xmls[1:])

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
        await self._http.aclose()

    async def _fetch_wifi_xmls_unlocked(self) -> list[str]:
        endpoints = get_live_endpoints(self.model, "wifi", router_id=self.router_id)
        payloads: list[str] = []
        for idx, (page_id, tag, extra_params) in enumerate(endpoints):
            try:
                payloads.append(
                    await self._fetch_tag_xml_unlocked(
                        page_id=page_id,
                        tag=tag,
                        extra_params=extra_params,
                        module="wifi",
                    )
                )
            except ZteHubError as exc:
                if idx > 0 and exc.code == ErrorCode.UNSUPPORTED_TAG:
                    continue
                raise
        return payloads

    async def _fetch_mac_filter_unlocked(self) -> list[str]:
        endpoints = get_live_endpoints(self.model, "mac_filter", router_id=self.router_id)
        payloads: list[str] = []
        for idx, (page_id, tag, extra_params) in enumerate(endpoints):
            try:
                payloads.append(
                    await self._fetch_tag_xml_unlocked(
                        page_id=page_id,
                        tag=tag,
                        extra_params=extra_params,
                        module="mac_filter",
                    )
                )
            except ZteHubError as exc:
                if idx > 0 and exc.code == ErrorCode.UNSUPPORTED_TAG:
                    continue
                raise
        return parse_mac_filter(payloads[0], extra_xmls=payloads[1:])

    async def update_wifi_config(self, req: WifiUpdateRequest) -> WifiConfig:
        async def _do_update() -> WifiConfig:
            if req.band_steering_enabled is not None:
                bs_xml = await self._fetch_tag_xml_unlocked(
                    page_id="wifibandsteer",
                    tag="wlan_BandSteering_lua.lua",
                    module="wifi",
                )
                bs_objs = parse_xml_objects(bs_xml)
                netsphere = (bs_objs.get("OBJ_NETSPHERE_MAP_ID") or [{}])[0]
                multiap = (bs_objs.get("OBJ_MULTIAP_BANDSTEER_ID") or [{}])[0]
                bs_fields: dict[str, str] = {
                    "IF_ACTION": "Apply",
                    "_InstID": "DEV.MULTIAPCFG",
                    "EnBandSteer": "1" if req.band_steering_enabled else "0",
                    # On ZTE MultiAP HTML, MeshBSEnable uses 0=On, 1=Off.
                    "MeshBSEnable": (
                        (netsphere.get("MeshBSEnable") or "1").strip()
                        if req.band_steering_enabled
                        else "1"
                    ),
                }
                for key in (
                    "BsRssiLmt24G",
                    "BsRssiLmt5G",
                    "BsBounceDwellTimeLmt",
                    "BsTPLimit",
                    "BsLoadEnable",
                ):
                    if multiap.get(key) not in (None, ""):
                        bs_fields[key] = str(multiap[key]).strip()
                await self._post_tag_xml_unlocked(
                    page_id="wifibandsteer",
                    tag="wlan_BandSteering_lua.lua",
                    form_fields=bs_fields,
                    module="wifi",
                )

            has_radio_changes = any(
                v is not None
                for v in (req.radio_enabled, req.channel, req.channel_width_mhz, req.tx_power_percent)
            )
            if req.band is not None and has_radio_changes:
                radio_xml = await self._fetch_tag_xml_unlocked(
                    page_id="wlanBasic",
                    tag="wlan_wlanbasicadconf_lua.lua",
                    module="wifi",
                )
                objs = parse_xml_objects(radio_xml)
                radio_insts = objs.get("OBJ_WLAN_RADIO_ID", []) or objs.get("OBJ_WLANSETTING_ID", [])
                target_inst_id = "DEV.WIFI.RD2" if req.band == "5GHz" else "DEV.WIFI.RD1"
                for inst in radio_insts:
                    band_val = (inst.get("Band") or "").strip().lower()
                    inst_id = (inst.get("_InstID") or "").strip()
                    if (req.band == "5GHz" and ("5" in band_val or "RD2" in inst_id.upper())) or (
                        req.band == "2.4GHz" and ("2.4" in band_val or "RD1" in inst_id.upper())
                    ):
                        if inst_id:
                            target_inst_id = inst_id
                        break

                fields: dict[str, str] = {"IF_ACTION": "Apply", "_InstID": target_inst_id}
                if req.radio_enabled is not None:
                    fields["RadioStatus"] = "1" if req.radio_enabled else "0"
                if req.channel is not None:
                    ch_clean = req.channel.strip()
                    if ch_clean.lower() == "auto":
                        fields["AutoChannelEnabled"] = "1"
                    else:
                        fields["AutoChannelEnabled"] = "0"
                        fields["Channel"] = ch_clean
                if req.channel_width_mhz is not None:
                    fields["BandWidth"] = f"{req.channel_width_mhz}MHz"
                if req.tx_power_percent is not None:
                    fields["TxPower"] = f"{req.tx_power_percent}%"

                await self._post_tag_xml_unlocked(
                    page_id="wlanBasic",
                    tag="wlan_wlanbasicadconf_lua.lua",
                    form_fields=fields,
                    module="wifi",
                )

            has_ssid_changes = any(
                v is not None for v in (req.ssid, req.password, req.ssid_enabled, req.hidden)
            )
            if req.ssid_index is not None or has_ssid_changes:
                ssid_xml = await self._fetch_tag_xml_unlocked(
                    page_id="wlanBasic",
                    tag="wlan_wlansssidconf_lua.lua",
                    module="wifi",
                )
                objs = parse_xml_objects(ssid_xml)
                ap_insts = objs.get("OBJ_WLAN_AP_ID", []) or objs.get("OBJ_WLANAP_ID", [])
                target_ap_id = f"DEV.WIFI.AP{req.ssid_index or 1}"
                for idx, inst in enumerate(ap_insts, start=1):
                    inst_id = (inst.get("_InstID") or "").strip()
                    num_match = re.search(r"AP(\d+)", inst_id, re.IGNORECASE)
                    ap_num = int(num_match.group(1)) if num_match else idx
                    if req.ssid_index is not None and ap_num == req.ssid_index:
                        if inst_id:
                            target_ap_id = inst_id
                        break
                    if req.ssid_index is None and req.band is not None:
                        view_name = (inst.get("WLANViewName") or inst.get("Band") or "").upper()
                        if (req.band == "5GHz" and ("RD2" in view_name or "5G" in view_name or ap_num >= 5)) or (
                            req.band == "2.4GHz" and ("RD1" in view_name or "2.4" in view_name or ap_num < 5)
                        ):
                            if inst_id:
                                target_ap_id = inst_id
                            break

                ssid_fields: dict[str, str] = {"IF_ACTION": "Apply", "_InstID": target_ap_id}
                if req.ssid is not None:
                    ssid_fields["ESSID"] = req.ssid
                if req.ssid_enabled is not None:
                    ssid_fields["Enable"] = "1" if req.ssid_enabled else "0"
                if req.hidden is not None:
                    ssid_fields["ESSIDHideEnable"] = "1" if req.hidden else "0"
                encode_fields: tuple[str, ...] = ()
                if req.password is not None:
                    ssid_fields["KeyPassphrase"] = req.password
                    encode_fields = ("KeyPassphrase",)

                await self._post_tag_xml_unlocked(
                    page_id="wlanBasic",
                    tag="wlan_wlansssidconf_lua.lua",
                    form_fields=ssid_fields,
                    module="wifi",
                    encode_fields=encode_fields,
                )

            xmls = await self._fetch_wifi_xmls_unlocked()
            token = self._sess_token if self._get_encode else None
            return parse_wifi(
                xmls[0],
                router_id=self.router_id,
                router_name=self.router_name,
                model=self.model,
                extra_xmls=xmls[1:],
                sess_token=token,
            )

        return await self.session_manager.run_authenticated(self._perform_login, _do_update)

    async def block_mac(self, mac: str) -> list[str]:
        norm_mac = normalize_mac(mac)

        async def _do_block() -> list[str]:
            current_xml = await self._fetch_tag_xml_unlocked(
                page_id="wlanAdvanced",
                tag="wlan_macfilterrule_lua.lua",
                module="mac_filter",
            )
            if norm_mac not in parse_mac_filter(current_xml):
                await self._post_tag_xml_unlocked(
                    page_id="wlanAdvanced",
                    tag="wlan_macfilterrule_lua.lua",
                    form_fields={
                        "IF_ACTION": "Apply",
                        "_InstID": "-1",
                        "MACAddress": norm_mac,
                        "Enable": "1",
                    },
                    module="mac_filter",
                )
            return await self._fetch_mac_filter_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_block)

    async def unblock_mac(self, mac: str) -> list[str]:
        norm_mac = normalize_mac(mac)

        async def _do_unblock() -> list[str]:
            current_xml = await self._fetch_tag_xml_unlocked(
                page_id="wlanAdvanced",
                tag="wlan_macfilterrule_lua.lua",
                module="mac_filter",
            )
            objs = parse_xml_objects(current_xml)
            for key in ("OBJ_MACFILTER_ID", "OBJ_ACLCFG_ID", "OBJ_MAC_FILTER_ID", "OBJ_FW_MAC_ID"):
                for inst in objs.get(key, []):
                    inst_mac = normalize_mac(
                        inst.get("MACAddress") or inst.get("MacAddress") or inst.get("MACAddr") or inst.get("SrcMac") or ""
                    )
                    inst_id = (inst.get("_InstID") or "").strip()
                    if inst_mac == norm_mac and inst_id:
                        await self._post_tag_xml_unlocked(
                            page_id="wlanAdvanced",
                            tag="wlan_macfilterrule_lua.lua",
                            form_fields={
                                "IF_ACTION": "Delete",
                                "_InstID": inst_id,
                                "MACAddress": norm_mac,
                            },
                            module="mac_filter",
                        )
            return await self._fetch_mac_filter_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_unblock)

    async def _fetch_dhcp_unlocked(self) -> DhcpConfig:
        endpoints = get_live_endpoints(self.model, "dhcp", router_id=self.router_id)
        payloads: list[str] = []
        for idx, (page_id, tag, extra_params) in enumerate(endpoints):
            try:
                payloads.append(
                    await self._fetch_tag_xml_unlocked(
                        page_id=page_id, tag=tag, extra_params=extra_params, module="dhcp"
                    )
                )
            except ZteHubError as exc:
                if idx > 0 and exc.code == ErrorCode.UNSUPPORTED_TAG:
                    continue
                raise
        token = self._sess_token if self._get_encode else None
        return parse_dhcp(payloads[0], router_id=self.router_id, extra_xmls=payloads[1:], sess_token=token)

    async def _post_dhcp_basic_cfg_unlocked(
        self,
        *,
        enabled: bool | None = None,
        start_ip: str | None = None,
        end_ip: str | None = None,
        lease_time_seconds: int | None = None,
        dns_servers: list[str] | None = None,
        domain_name: str | None = None,
    ) -> None:
        current_xml = await self._fetch_tag_xml_unlocked(
            page_id="lanMgrIpv4",
            tag="Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua",
            module="dhcp",
        )
        encoded_names = extract_encoded_fields(current_xml)
        objs = parse_xml_objects(current_xml)
        cfg = (objs.get("OBJ_Br0AndDhcpsHosCfg_ID") or [{}])[0]

        def _dec(field_name: str) -> str:
            raw = (cfg.get(field_name) or "").strip()
            if raw and self._get_encode and self._sess_token and field_name in encoded_names:
                dec, ok = zte_auth.try_decode_zte_value(raw, self._sess_token)
                if ok:
                    return dec
            return raw

        fields: dict[str, str] = {
            "IF_ACTION": "Apply",
            "_InstID": (cfg.get("_InstID") or "IGD").strip() or "IGD",
        }
        ip_addr = _dec("IPAddr")
        if ip_addr:
            fields["IPAddr"] = ip_addr
        if cfg.get("SubMask"):
            fields["SubMask"] = cfg["SubMask"].strip()
        if cfg.get("SubnetMask"):
            fields["SubnetMask"] = cfg["SubnetMask"].strip()
        fields["ServerEnable"] = (
            ("1" if enabled else "0")
            if enabled is not None
            else ((cfg.get("ServerEnable") or "1").strip() or "1")
        )
        min_addr = start_ip.strip() if start_ip is not None else _dec("MinAddress")
        max_addr = end_ip.strip() if end_ip is not None else _dec("MaxAddress")
        if min_addr:
            fields["MinAddress"] = min_addr
        if max_addr:
            fields["MaxAddress"] = max_addr
        fields["LeaseTime"] = (
            str(int(lease_time_seconds))
            if lease_time_seconds is not None
            else ((cfg.get("LeaseTime") or "86400").strip() or "86400")
        )

        if dns_servers is not None:
            cleaned = [s.strip() for s in dns_servers if s and s.strip() and s.strip() != "0.0.0.0"]
            if cleaned:
                fields["DnsServerSource"] = "0"
                fields["DNSServer1"] = cleaned[0]
                fields["DNSServer2"] = cleaned[1] if len(cleaned) > 1 else "0.0.0.0"
            else:
                fields["DnsServerSource"] = "1"
                fields["DNSServer1"] = "0.0.0.0"
                fields["DNSServer2"] = "0.0.0.0"
        else:
            if cfg.get("DnsServerSource") is not None:
                fields["DnsServerSource"] = (cfg.get("DnsServerSource") or "0").strip()
            d1 = _dec("DNSServer1")
            d2 = _dec("DNSServer2")
            if d1:
                fields["DNSServer1"] = d1
            if d2:
                fields["DNSServer2"] = d2

        if domain_name is not None:
            fields["DomainName"] = domain_name
        elif "DomainName" in cfg:
            fields["DomainName"] = _dec("DomainName")

        enc_candidates = tuple(
            k
            for k in fields
            if k in encoded_names
            or (
                not encoded_names
                and self._set_encode
                and k in {"IPAddr", "MinAddress", "MaxAddress", "DNSServer1", "DNSServer2"}
            )
        )
        await self._post_tag_xml_unlocked(
            page_id="lanMgrIpv4",
            tag="Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua",
            form_fields=fields,
            module="dhcp",
            encode_fields=enc_candidates,
        )

    async def set_static_lease(self, req: StaticLeaseRequest) -> DhcpConfig:
        norm_mac = normalize_mac(req.mac)
        rule_name = (req.hostname or "").strip()[:32] or f"Static-{norm_mac[-5:].replace(':', '')}"

        async def _do_static() -> DhcpConfig:
            static_xml = await self._fetch_tag_xml_unlocked(
                page_id="lanMgrIpv4",
                tag="Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua",
                module="dhcp",
            )
            objs = parse_xml_objects(static_xml)
            existing_id: str | None = None
            for inst in objs.get("OBJ_DHCPBIND_ID", []):
                inst_mac = normalize_mac(
                    inst.get("MACAddr") or inst.get("MACAddress") or inst.get("MacAddress") or ""
                )
                if inst_mac == norm_mac:
                    existing_id = (inst.get("_InstID") or "").strip() or None
                    break

            encoded_names = extract_encoded_fields(static_xml)
            static_fields = {
                "IF_ACTION": "Apply",
                "_InstID": existing_id or "-1",
                "Name": rule_name,
                "MACAddr": norm_mac,
                "IPAddr": req.ip,
                "HostName": req.hostname or rule_name,
            }
            if req.action == "add":
                enc_tuple = tuple(k for k in static_fields if k in encoded_names)
                await self._post_tag_xml_unlocked(
                    page_id="lanMgrIpv4",
                    tag="Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua",
                    form_fields=static_fields,
                    module="dhcp",
                    encode_fields=enc_tuple,
                )
                if self._set_encode and not encoded_names:
                    # When 0 bindings existed, <encode> is omitted from GET XML; verify & retry encrypted if needed.
                    verify_xml = await self._fetch_tag_xml_unlocked(
                        page_id="lanMgrIpv4",
                        tag="Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua",
                        module="dhcp",
                    )
                    verify_objs = parse_xml_objects(verify_xml)
                    found = any(
                        normalize_mac(i.get("MACAddr") or i.get("MACAddress") or i.get("MacAddress") or "") == norm_mac
                        for i in verify_objs.get("OBJ_DHCPBIND_ID", [])
                    )
                    if not found:
                        await self._post_tag_xml_unlocked(
                            page_id="lanMgrIpv4",
                            tag="Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua",
                            form_fields=static_fields,
                            module="dhcp",
                            encode_fields=("IPAddr", "MACAddr"),
                        )
            elif existing_id:
                del_fields = {
                    "IF_ACTION": "Delete",
                    "_InstID": existing_id,
                    "MACAddr": norm_mac,
                }
                await self._post_tag_xml_unlocked(
                    page_id="lanMgrIpv4",
                    tag="Localnet_LanMgrIpv4_DHCPStaticRule_lua.lua",
                    form_fields=del_fields,
                    module="dhcp",
                    encode_fields=tuple(k for k in del_fields if k in encoded_names),
                )

            return await self._fetch_dhcp_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_static)

    async def update_dhcp_config(self, req: DhcpUpdateRequest) -> DhcpConfig:
        async def _do_update_dhcp() -> DhcpConfig:
            await self._post_dhcp_basic_cfg_unlocked(
                enabled=req.enabled,
                start_ip=req.start_ip,
                end_ip=req.end_ip,
                lease_time_seconds=req.lease_time_seconds,
                dns_servers=req.dns_servers,
                domain_name=req.domain_name,
            )
            return await self._fetch_dhcp_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_update_dhcp)

    async def get_port_forwards(self) -> list[PortForwardRule]:
        async def _do_fetch() -> list[PortForwardRule]:
            xml = await self._fetch_tag_xml_unlocked(
                page_id="portForwarding",
                tag="firewall_portforwarding_lua.lua",
                module="port_forward",
            )
            return parse_port_forwards(xml)

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def set_port_forward(self, req: PortForwardRequest) -> list[PortForwardRule]:
        async def _do_set() -> list[PortForwardRule]:
            current_xml = await self._fetch_tag_xml_unlocked(
                page_id="portForwarding",
                tag="firewall_portforwarding_lua.lua",
                module="port_forward",
            )
            objs = parse_xml_objects(current_xml)
            existing_id: str | None = None
            for inst in objs.get("OBJ_FWPM_ID", []):
                inst_name = (inst.get("Name") or inst.get("Alias") or "").strip()
                inst_port = (inst.get("MinExtPort") or inst.get("ExternalPort") or "").strip()
                if inst_name == req.name or inst_port == str(req.external_port):
                    existing_id = (inst.get("_InstID") or "").strip() or None
                    break

            if req.action == "add":
                proto_map = {"TCP": "TCP", "UDP": "UDP", "TCP_UDP": "TCP AND UDP"}
                await self._post_tag_xml_unlocked(
                    page_id="portForwarding",
                    tag="firewall_portforwarding_lua.lua",
                    form_fields={
                        "IF_ACTION": "Apply",
                        "_InstID": existing_id or "-1",
                        "Name": req.name,
                        "Protocol": proto_map.get(req.protocol, "TCP"),
                        "MinExtPort": str(req.external_port),
                        "MaxExtPort": str(req.external_port),
                        "InternalClient": req.internal_ip,
                        "MinIntPort": str(req.internal_port),
                        "MaxIntPort": str(req.internal_port),
                        "Enable": "1" if req.enabled else "0",
                    },
                    module="port_forward",
                )
            elif existing_id:
                await self._post_tag_xml_unlocked(
                    page_id="portForwarding",
                    tag="firewall_portforwarding_lua.lua",
                    form_fields={"IF_ACTION": "Delete", "_InstID": existing_id},
                    module="port_forward",
                )

            updated_xml = await self._fetch_tag_xml_unlocked(
                page_id="portForwarding",
                tag="firewall_portforwarding_lua.lua",
                module="port_forward",
            )
            return parse_port_forwards(updated_xml)

        return await self.session_manager.run_authenticated(self._perform_login, _do_set)

    async def get_dmz_config(self) -> DmzConfig:
        async def _do_fetch() -> DmzConfig:
            xml = await self._fetch_tag_xml_unlocked(
                page_id="dmz",
                tag="firewall_dmz_lua.lua",
                module="dmz",
            )
            token = self._sess_token if self._get_encode else None
            return parse_dmz(xml, router_id=self.router_id, sess_token=token)

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def set_dmz_config(self, req: DmzUpdateRequest) -> DmzConfig:
        async def _do_set() -> DmzConfig:
            current_xml = await self._fetch_tag_xml_unlocked(
                page_id="dmz",
                tag="firewall_dmz_lua.lua",
                module="dmz",
            )
            encoded_names = extract_encoded_fields(current_xml)
            fields = {
                "IF_ACTION": "Apply",
                "Enable": "1" if req.enabled else "0",
                "DMZHostIPAddress": req.internal_ip or "0.0.0.0",
            }
            await self._post_tag_xml_unlocked(
                page_id="dmz",
                tag="firewall_dmz_lua.lua",
                form_fields=fields,
                module="dmz",
                encode_fields=tuple(k for k in fields if k in encoded_names),
            )
            updated_xml = await self._fetch_tag_xml_unlocked(
                page_id="dmz",
                tag="firewall_dmz_lua.lua",
                module="dmz",
            )
            token = self._sess_token if self._get_encode else None
            return parse_dmz(updated_xml, router_id=self.router_id, sess_token=token)

        return await self.session_manager.run_authenticated(self._perform_login, _do_set)

    async def _fetch_dns_unlocked(self) -> DnsConfig:
        dhcp_basic_xml = await self._fetch_tag_xml_unlocked(
            page_id="lanMgrIpv4",
            tag="Localnet_LanMgrIpv4_DHCPBasicCfg_lua.lua",
            module="dns",
        )
        dhcp_token = self._sess_token if self._get_encode else None
        dhcp_dns = parse_dns(
            dhcp_basic_xml,
            router_id=self.router_id,
            sess_token=dhcp_token,
        )

        local_dns: DnsConfig | None = None
        try:
            local_dns_xml = await self._fetch_tag_xml_unlocked(
                page_id="dns",
                tag="dns_localdns_lua.lua",
                module="dns",
            )
            local_token = self._sess_token if self._get_encode else None
            local_dns = parse_dns(
                local_dns_xml,
                router_id=self.router_id,
                sess_token=local_token,
            )
        except ZteHubError as exc:
            if exc.code != ErrorCode.UNSUPPORTED_TAG:
                raise

        dns_servers = dhcp_dns.dns_servers or (local_dns.dns_servers if local_dns else [])
        domain_name = dhcp_dns.domain_name or (local_dns.domain_name if local_dns else None)
        dns_server_source = dhcp_dns.dns_server_source or (local_dns.dns_server_source if local_dns else None)
        enc_fields = list(
            dict.fromkeys(
                dhcp_dns.encrypted_fields
                + (local_dns.encrypted_fields if (local_dns and not dhcp_dns.dns_servers) else [])
            )
        )
        return DnsConfig(
            router_id=self.router_id,
            dns_servers=dns_servers,
            domain_name=domain_name,
            dns_server_source=dns_server_source,
            encrypted=bool(enc_fields),
            encrypted_fields=enc_fields,
        )

    async def get_dns_config(self) -> DnsConfig:
        async def _do_fetch() -> DnsConfig:
            return await self._fetch_dns_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def set_dns_config(self, req: DnsUpdateRequest) -> DnsConfig:
        async def _do_set() -> DnsConfig:
            await self._post_dhcp_basic_cfg_unlocked(
                dns_servers=req.dns_servers,
                domain_name=req.domain_name,
            )
            try:
                current_xml = await self._fetch_tag_xml_unlocked(
                    page_id="dns",
                    tag="dns_localdns_lua.lua",
                    module="dns",
                )
                encoded_names = extract_encoded_fields(current_xml)
                dns1 = req.dns_servers[0] if len(req.dns_servers) > 0 else "0.0.0.0"
                dns2 = req.dns_servers[1] if len(req.dns_servers) > 1 else "0.0.0.0"
                fields = {
                    "IF_ACTION": "Apply",
                    "SerIPAddress1": dns1,
                    "SerIPAddress2": dns2,
                    "DomainName": req.domain_name or "",
                }
                enc_candidates = [
                    k for k in fields if k in encoded_names or (not encoded_names and k in {"SerIPAddress1", "SerIPAddress2"})
                ]
                await self._post_tag_xml_unlocked(
                    page_id="dns",
                    tag="dns_localdns_lua.lua",
                    form_fields=fields,
                    module="dns",
                    encode_fields=tuple(enc_candidates),
                )
            except ZteHubError as exc:
                if exc.code != ErrorCode.UNSUPPORTED_TAG:
                    raise
            return await self._fetch_dns_unlocked()

        return await self.session_manager.run_authenticated(self._perform_login, _do_set)

    async def get_parental_controls(self) -> list[ParentalControlRule]:
        async def _do_fetch() -> list[ParentalControlRule]:
            xml = await self._fetch_tag_xml_unlocked(
                page_id="parentCtrl",
                tag="firewall_parentctrl_lua.lua",
                module="parental_control",
            )
            return parse_parental_controls(xml)

        return await self.session_manager.run_authenticated(self._perform_login, _do_fetch)

    async def set_parental_control(self, req: ParentalControlRequest) -> list[ParentalControlRule]:
        norm_mac = normalize_mac(req.mac)

        async def _do_set() -> list[ParentalControlRule]:
            current_xml = await self._fetch_tag_xml_unlocked(
                page_id="parentCtrl",
                tag="firewall_parentctrl_lua.lua",
                module="parental_control",
            )
            objs = parse_xml_objects(current_xml)
            existing_id: str | None = None
            for inst in objs.get("OBJ_PARENT_CONTROL_ID", []):
                inst_mac = normalize_mac(
                    inst.get("MACAddress") or inst.get("MacAddress") or inst.get("MAC") or ""
                )
                inst_name = (inst.get("Name") or inst.get("RuleName") or "").strip()
                if inst_mac == norm_mac or inst_name == req.name:
                    existing_id = (inst.get("_InstID") or "").strip() or None
                    break

            if req.action == "add":
                await self._post_tag_xml_unlocked(
                    page_id="parentCtrl",
                    tag="firewall_parentctrl_lua.lua",
                    form_fields={
                        "IF_ACTION": "Apply",
                        "_InstID": existing_id or "-1",
                        "Name": req.name,
                        "MACAddress": norm_mac,
                        "Enable": "1" if req.enabled else "0",
                        "Schedule": req.schedule,
                        "Days": ",".join(req.days),
                    },
                    module="parental_control",
                )
            elif existing_id:
                await self._post_tag_xml_unlocked(
                    page_id="parentCtrl",
                    tag="firewall_parentctrl_lua.lua",
                    form_fields={"IF_ACTION": "Delete", "_InstID": existing_id},
                    module="parental_control",
                )

            updated_xml = await self._fetch_tag_xml_unlocked(
                page_id="parentCtrl",
                tag="firewall_parentctrl_lua.lua",
                module="parental_control",
            )
            return parse_parental_controls(updated_xml)

        return await self.session_manager.run_authenticated(self._perform_login, _do_set)

    async def reboot(self) -> dict[str, Any]:
        async def _do_reboot() -> dict[str, Any]:
            await self._post_tag_xml_unlocked(
                page_id="restartMgr",
                tag="devmgr_restartmgr_lua.lua",
                form_fields={"IF_ACTION": "devrestart", "flag": "1"},
                module="reboot",
            )
            self._sess_token = None
            self._active_menu_view = None
            return {"router_id": self.router_id, "rebooting": True}

        return await self.session_manager.run_authenticated(self._perform_login, _do_reboot)

    async def download_config_backup(self) -> tuple[str, bytes]:
        async def _do_backup() -> tuple[str, bytes]:
            candidate_views = ("defCfgMgr", "usrCfgMgr", "userCfgMgr")
            found_view_html: str | None = None
            found_view_id: str | None = None
            all_404 = True

            for view_id in candidate_views:
                try:
                    view_resp = await self._http.get(
                        "/",
                        params={"_type": "menuView", "_tag": view_id, "Menu3Location": "0"},
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                except httpx.RequestError as exc:
                    raise ZteHubError(
                        code=ErrorCode.ROUTER_UNREACHABLE,
                        message=f"Router '{self.router_id}' unreachable while checking backup page '{view_id}': {exc}",
                        status_code=503,
                        router_id=self.router_id,
                    ) from exc

                if view_resp.status_code == 403:
                    raise ZteHubError(
                        code=ErrorCode.PERMISSION_DENIED_USER_ROLE,
                        message=f"Router '{self.router_id}' denied backup view '{view_id}' for user '{self.username}'",
                        status_code=403,
                        router_id=self.router_id,
                    )

                refreshed = zte_auth.extract_session_tmp_token(view_resp.text)
                if refreshed:
                    self._sess_token = refreshed

                is_404 = view_resp.status_code == 404 or "<title>404 not found</title>" in view_resp.text.lower()
                if not is_404 and view_resp.text.strip():
                    all_404 = False
                    found_view_html = view_resp.text
                    found_view_id = view_id
                    break

            if found_view_html is None:
                raise ZteHubError(
                    code=ErrorCode.UNSUPPORTED_TAG,
                    message=(
                        f"Raw binary config.bin export is disabled by ISP firmware on {self.model} ({self.router_id}) "
                        f"for user '{self.username}' (defCfgMgr page returns 404 Not Found). "
                        "Use module JSON snapshots for config tracking."
                    ),
                    status_code=501,
                    router_id=self.router_id,
                    details={
                        "raw_backup_supported": False,
                        "model": self.model,
                        "reason": "firmware_disabled_defcfgmgr_404" if all_404 else "backup_view_unavailable",
                    },
                )

            self._active_menu_view = found_view_id
            dl_tag_match = re.search(r"_tag=([a-zA-Z0-9_.-]*(?:cfg|backup)[a-zA-Z0-9_.-]*\.lua)", found_view_html, re.IGNORECASE)
            dl_tag = dl_tag_match.group(1) if dl_tag_match else "devmgr_defcfgmgr_lua.lua"

            if "updownload_prevent_ctl.lua" in found_view_html:
                token_match = re.search(r'id="TOKEN_DOWNLOAD"[^>]*value="([^"]*)"', found_view_html)
                dl_token = token_match.group(1) if token_match else (self._sess_token or "")
                try:
                    await self._post_tag_xml_unlocked(
                        page_id=found_view_id or "defCfgMgr",
                        tag="updownload_prevent_ctl.lua",
                        form_fields={"sessToken": dl_token},
                        module="backup",
                    )
                except ZteHubError as exc:
                    if exc.code != ErrorCode.UNSUPPORTED_TAG:
                        raise

                try:
                    resp = await self._http.post(
                        "/",
                        params={"_type": "menuData", "_tag": dl_tag},
                        files={"backupcfg": ("", b"")},
                        data={"_sessionTOKEN": self._sess_token or ""},
                    )
                except httpx.RequestError as exc:
                    raise ZteHubError(
                        code=ErrorCode.ROUTER_UNREACHABLE,
                        message=f"Router '{self.router_id}' unreachable during backup download: {exc}",
                        status_code=503,
                        router_id=self.router_id,
                    ) from exc
            else:
                pairs = [("IF_ACTION", "backup")]
                if self._sess_token:
                    pairs.append(("_sessionTOKEN", self._sess_token))
                post_body = urlencode(pairs)
                headers: dict[str, str] = {
                    "X-Requested-With": "XMLHttpRequest",
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                }
                if self._integ_check and self._rsa_public_key_pem:
                    headers["Check"] = zte_auth.build_integrity_check_header(post_body, self._rsa_public_key_pem)

                try:
                    resp = await self._http.post(
                        "/",
                        params={"_type": "menuData", "_tag": dl_tag},
                        content=post_body.encode("utf-8"),
                        headers=headers,
                    )
                except httpx.RequestError as exc:
                    raise ZteHubError(
                        code=ErrorCode.ROUTER_UNREACHABLE,
                        message=f"Router '{self.router_id}' unreachable during backup download: {exc}",
                        status_code=503,
                        router_id=self.router_id,
                    ) from exc

            if resp.status_code == 403:
                raise ZteHubError(
                    code=ErrorCode.PERMISSION_DENIED_USER_ROLE,
                    message=f"Router '{self.router_id}' denied backup download for user '{self.username}'",
                    status_code=403,
                    router_id=self.router_id,
                )
            if resp.status_code >= 500:
                raise ZteHubError(
                    code=ErrorCode.ROUTER_UNREACHABLE,
                    message=f"Router '{self.router_id}' returned HTTP {resp.status_code} during backup",
                    status_code=503,
                    router_id=self.router_id,
                )

            if b"<ajax_response_xml_root" in resp.content:
                self._validate_xml_response(
                    resp, tag=dl_tag, module="backup", action_desc="backing up"
                )

            disp = resp.headers.get("Content-Disposition", "")
            fn_match = re.search(r'filename="?([^";]+)"?', disp)
            filename = fn_match.group(1).strip() if fn_match else f"{self.router_id}_config.bin"
            return filename, resp.content

        return await self.session_manager.run_authenticated(self._perform_login, _do_backup)
