"""Defused XML parsing and typed mappers for ZTE Lua WebUI responses."""

from __future__ import annotations

import re
from typing import Any, Literal
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from app.schemas import (
    ConnectedDevice,
    DhcpConfig,
    DhcpLease,
    DmzConfig,
    DnsConfig,
    ParentalControlRule,
    PonMetrics,
    PortForwardRule,
    WanSummary,
    WifiConfig,
    WifiQrResponse,
    WifiRadio,
    WifiSsid,
)


class ZteXmlParseError(ValueError):
    """Raised when ZTE XML is malformed, unsafe (XXE/DTD), or missing expected data."""


_GENERIC_PLACEHOLDER_RE = re.compile(
    r"^(?:DEV\.WIFI\.AP\d+|LAN\d*|WLAN\d*|SSID\d*|ETH\d+|WIFI\d*|UNKNOWN|\*)$",
    re.IGNORECASE,
)


def is_generic_interface_placeholder(value: str | None) -> bool:
    """Return True if a ZTE hostname string is just a generic interface placeholder."""
    if not value:
        return False
    return bool(_GENERIC_PLACEHOLDER_RE.fullmatch(value.strip()))


def extract_encoded_fields(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> set[str]:
    """Collect parameter names listed under <encode>...</encode> across ZTE XML responses."""
    fields: set[str] = set()
    payloads: list[str | bytes] = []
    if xml_text:
        payloads.append(xml_text)
    if extra_xmls:
        payloads.extend(p for p in extra_xmls if p)
    for payload in payloads:
        try:
            root = parse_xml_root(payload)
        except ZteXmlParseError:
            continue
        for enc_el in root.iter("encode"):
            raw = (enc_el.text or "").strip()
            if not raw:
                continue
            for item in raw.split(","):
                name = item.strip()
                if name:
                    fields.add(name)
    return fields


def _decode_param_value(
    raw_value: str,
    field_name: str,
    encoded_fields: set[str],
    sess_token: str | None,
) -> tuple[str, bool]:
    """Decode a ZTE XML value if marked in <encode> or looking like AES ciphertext.

    Returns (resolved_value, encrypted_but_undecodable).
    """
    from app.zte.auth import looks_like_base64_ciphertext, try_decode_zte_value

    text = (raw_value or "").strip()
    if not text:
        return "", False
    should_decode = (field_name in encoded_fields) or looks_like_base64_ciphertext(text)
    if not should_decode:
        return text, False
    if sess_token:
        decoded, ok = try_decode_zte_value(text, sess_token)
        if ok:
            return decoded.strip(), False
    return text, True


def _decode_ipv4_param(
    raw_value: str,
    field_name: str,
    encoded_fields: set[str],
    sess_token: str | None,
) -> tuple[str | None, bool]:
    """Decode an IPv4 field safely, returning (ipv4_or_none, failed_encrypted_flag)."""
    from app.zte.auth import is_valid_ipv4, looks_like_base64_ciphertext

    text = (raw_value or "").strip()
    if not text:
        return None, False
    if is_valid_ipv4(text):
        return (None if text == "0.0.0.0" else text), False

    resolved, still_encrypted = _decode_param_value(text, field_name, encoded_fields, sess_token)
    if not still_encrypted and is_valid_ipv4(resolved):
        return (None if resolved == "0.0.0.0" else resolved), False
    if still_encrypted or looks_like_base64_ciphertext(text) or field_name in encoded_fields:
        return None, True
    return None, False


def normalize_mac(mac: str) -> str:
    """Normalize a MAC address to uppercase colon-separated AA:BB:CC:DD:EE:FF format."""
    cleaned = re.sub(r"[^0-9A-Fa-f]", "", mac or "").upper()
    if len(cleaned) == 12:
        return ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
    return (mac or "").strip().upper()


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "enable", "enabled"}


def _parse_int(value: str | None, default: int | None = None) -> int | None:
    if value is None or value.strip() == "":
        return default
    cleaned = value.strip().rstrip("%")
    try:
        return int(float(cleaned))
    except ValueError:
        return default


def _parse_float(value: str | None, default: float | None = None) -> float | None:
    if value is None or value.strip() == "":
        return default
    cleaned = value.strip().rstrip("%")
    try:
        return float(cleaned)
    except ValueError:
        return default


def _parse_width_mhz(value: str | None, default: int | None = None) -> int | None:
    if not value:
        return default
    match = re.search(r"(\d+)\s*mhz", value, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return _parse_int(value, default)


def _parse_duration_seconds(value: str | None, default: int | None = None) -> int | None:
    if value is None or value.strip() == "":
        return default
    text = value.strip()
    direct = _parse_int(text, None)
    if direct is not None:
        return direct
    hms = re.match(r"^(?:(\d+)d\s*)?(\d+):(\d+):(\d+)$", text, re.IGNORECASE)
    if hms:
        days = int(hms.group(1) or 0)
        hours = int(hms.group(2))
        mins = int(hms.group(3))
        secs = int(hms.group(4))
        return days * 86400 + hours * 3600 + mins * 60 + secs
    return default


def _parse_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_xml_root(xml_text: str | bytes) -> Element:
    """Parse XML strictly using defusedxml (blocking DTD, entities, and external refs)."""
    if isinstance(xml_text, bytes):
        raw: str | bytes = xml_text
    else:
        raw = xml_text.strip()
    if not raw:
        raise ZteXmlParseError("Empty XML payload")

    try:
        return DefusedET.fromstring(
            raw,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except (DefusedXmlException, ParseError) as exc:
        raise ZteXmlParseError(f"Rejected invalid or unsafe XML payload: {exc}") from exc


def extract_zte_error(xml_text: str | bytes) -> tuple[str, str] | None:
    """Return (error_id, error_str) if the ZTE XML response reports an error, else None."""
    root = parse_xml_root(xml_text)
    err_str = (root.findtext("IF_ERRORSTR") or "").strip()
    err_id = (root.findtext("IF_ERRORID") or "").strip()
    if err_str and err_str.upper() != "SUCC":
        return (err_id, err_str)
    if err_id and err_id not in {"0", "SUCC"}:
        return (err_id, err_str or f"Error ID {err_id}")
    return None


def _parse_instance(instance_el: Element) -> dict[str, str]:
    """Parse a single <Instance> element containing <ParaName>/<ParaValue> pairs."""
    record: dict[str, str] = {}
    pending_name: str | None = None
    for child in instance_el:
        tag = child.tag
        text = (child.text or "").strip()
        if tag == "ParaName":
            pending_name = text
        elif tag == "ParaValue":
            if pending_name is not None:
                record[pending_name] = text
                pending_name = None
        else:
            record[tag] = text
    return record


def parse_xml_objects(xml_text: str | bytes) -> dict[str, list[dict[str, str]]]:
    """Parse ZTE Lua <ajax_response_xml_root> into {OBJ_NAME: [{param: value}, ...]}."""
    root = parse_xml_root(xml_text)
    objects: dict[str, list[dict[str, str]]] = {}

    for child in root:
        instances = child.findall("Instance")
        if instances or child.tag.startswith("OBJ_") or child.tag.startswith("ID_"):
            objects[child.tag] = [_parse_instance(inst) for inst in instances]

    return objects


def _merge_xml_objects(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> dict[str, list[dict[str, str]]]:
    merged: dict[str, list[dict[str, str]]] = {}
    all_payloads: list[str | bytes] = []
    if xml_text:
        all_payloads.append(xml_text)
    if extra_xmls:
        all_payloads.extend(p for p in extra_xmls if p)
    for payload in all_payloads:
        parsed = parse_xml_objects(payload)
        for key, items in parsed.items():
            merged.setdefault(key, []).extend(items)
    return merged


def parse_login_token(xml_text: str | bytes) -> str:
    """Parse the login_token nonce from <ajax_response_xml_root> via defusedxml."""
    root = parse_xml_root(xml_text)
    direct_text = (root.text or "").strip()
    if direct_text:
        return direct_text

    for candidate in ("Token", "LoginToken", "token", "login_token"):
        val = (root.findtext(candidate) or "").strip()
        if val:
            return val

    for child in root:
        val = (child.text or "").strip()
        if val and not child.tag.startswith("IF_"):
            return val

    raise ZteXmlParseError("Missing login_token value in XML response")


def _first_instance(objects: dict[str, list[dict[str, str]]], *keys: str) -> dict[str, str]:
    for key in keys:
        items = objects.get(key)
        if items:
            return items[0]
    return {}


def _select_primary_wan_instance(objects: dict[str, list[dict[str, str]]]) -> dict[str, str]:
    live_wans = objects.get("ID_WAN_COMFIG", [])
    if live_wans:
        for inst in live_wans:
            serv = (inst.get("ServList") or inst.get("StrServList") or "").upper()
            if "INTERNET" in serv and _parse_bool(inst.get("Enable"), False):
                return inst
        for inst in live_wans:
            if (inst.get("ConnStatus") or "").strip().lower() == "connected":
                return inst
        return live_wans[0]
    return _first_instance(objects, "OBJ_WAN_STATUS_ID", "OBJ_WAN_INTERNET_ID", "OBJ_WAN_STAT_ID")


def _extract_cpu_percent(cpumem: dict[str, str], devinfo: dict[str, str]) -> float:
    direct = _parse_float(cpumem.get("CpuUsage") or devinfo.get("CpuUsage"))
    if direct is not None:
        return direct
    cores = [
        val
        for val in (_parse_float(cpumem.get(f"CpuUsage{i}")) for i in range(1, 9))
        if val is not None
    ]
    if cores:
        return round(sum(cores) / len(cores), 1)
    return 0.0


def parse_status(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> dict[str, Any]:
    """Parse ZTE status XML (plus optional LAN/WLAN/WAN payloads) into RouterStatus fields."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    devinfo = _first_instance(objects, "OBJ_DEVINFO_ID", "OBJ_DEVICE_INFO_ID")
    cpumem = _first_instance(objects, "OBJ_CPUMEMUSAGE_ID", "OBJ_CPUMEM_ID", "OBJ_SYSINFO_ID", "OBJ_CPU_MEM_ID")
    poweron = _first_instance(objects, "OBJ_POWERONTIME_ID")
    wan_stat = _select_primary_wan_instance(objects)
    dhcp_live = _first_instance(objects, "OBJ_Br0AndDhcpsHosCfg_ID")
    dhcp_mock = _first_instance(objects, "OBJ_DHCP4S_ID", "OBJ_DHCP4S_STAT_ID")
    caps_raw = _first_instance(objects, "OBJ_CAPABILITIES_ID")

    wan_ip = (
        wan_stat.get("ExternalIPAddress")
        or wan_stat.get("IPAddress")
        or wan_stat.get("WanIp")
        or ""
    ).strip() or None
    wan_status = (wan_stat.get("ConnStatus") or wan_stat.get("WanStatus") or "").strip() or None

    rx_bytes = _parse_int(wan_stat.get("BytesReceived") or wan_stat.get("RxBytes"))
    tx_bytes = _parse_int(wan_stat.get("BytesSent") or wan_stat.get("TxBytes"))
    if rx_bytes is None and tx_bytes is None:
        total_rx = 0
        total_tx = 0
        for port in objects.get("OBJ_PON_PORT_BASIC_STATUS_ID", []):
            total_rx += _parse_int(port.get("InBytes"), 0) or 0
            total_tx += _parse_int(port.get("OutBytes"), 0) or 0
        for drv in objects.get("OBJ_WLANCONFIGDRV_ID", []):
            total_rx += _parse_int(drv.get("TotalBytesReceived"), 0) or 0
            total_tx += _parse_int(drv.get("TotalBytesSent"), 0) or 0
        rx_bytes = total_rx
        tx_bytes = total_tx

    capabilities: dict[str, bool] = {}
    for key, val in caps_raw.items():
        capabilities[key] = _parse_bool(val)

    router_macs: list[str] = []
    for obj_key in (
        "OBJ_DEVINFO_ID",
        "OBJ_DEVICE_INFO_ID",
        "OBJ_Br0AndDhcpsHosCfg_ID",
        "OBJ_ETH_ID",
        "OBJ_LAN_INFO_ID",
        "OBJ_LANINFO_ID",
    ):
        for inst in objects.get(obj_key, []):
            for mac_key in ("MACAddress", "MacAddress", "MACAddr", "LanMac", "Br0Mac", "BaseMac", "SerialMac"):
                cand = normalize_mac(inst.get(mac_key) or "")
                if len(cand) == 17 and cand not in router_macs:
                    router_macs.append(cand)

    result: dict[str, Any] = {
        "online": True,
        "model_name": (devinfo.get("ModelName") or "").strip(),
        "firmware_version": (devinfo.get("SoftwareVer") or devinfo.get("FirmwareVer") or "").strip(),
        "hardware_version": (devinfo.get("HardwareVer") or "").strip() or None,
        "serial_number": (devinfo.get("SerialNumber") or devinfo.get("SN") or "").strip() or None,
        "uptime_seconds": _parse_int(
            poweron.get("PowerOnTime") or devinfo.get("PowerOnTime") or devinfo.get("UpTime"),
            0,
        )
        or 0,
        "cpu_percent": _extract_cpu_percent(cpumem, devinfo),
        "ram_percent": _parse_float(cpumem.get("MemUsage") or devinfo.get("MemUsage"), 0.0) or 0.0,
        "wan_ip": wan_ip,
        "wan_status": wan_status,
        "rx_bytes": rx_bytes or 0,
        "tx_bytes": tx_bytes or 0,
        "capabilities": capabilities,
        "router_macs": router_macs,
    }
    if "ServerEnable" in dhcp_live:
        result["dhcp_server_enabled"] = _parse_bool(dhcp_live.get("ServerEnable"))
    elif "Enable" in dhcp_mock:
        result["dhcp_server_enabled"] = _parse_bool(dhcp_mock.get("Enable"))
    return result


def compute_pon_signal_health(rx_power_dbm: float | None, supported: bool) -> str:
    """Classify GPON optical RX power into optimal/warning/critical/unavailable."""
    if not supported or rx_power_dbm is None:
        return "unavailable"
    if -25.0 <= rx_power_dbm <= -8.0:
        return "optimal"
    if (-28.0 <= rx_power_dbm < -25.0) or (-8.0 < rx_power_dbm <= -5.0):
        return "warning"
    return "critical"


_GPON_REG_STATES: dict[str, str] = {
    "1": "O1 (Initial)",
    "2": "O2 (Standby)",
    "3": "O3 (Serial Number)",
    "4": "O4 (Ranging)",
    "5": "O5 (Operation)",
    "6": "O6 (POPUP)",
    "7": "O7 (Emergency Stop)",
}


def parse_pon(xml_text: str | bytes, supported: bool = True) -> PonMetrics:
    """Parse ZTE PON optical XML into PonMetrics."""
    if not supported:
        return PonMetrics(supported=False, signal_health="unavailable")

    objects = parse_xml_objects(xml_text)
    los = _first_instance(objects, "OBJ_LOS_INFO_ID")
    if _parse_bool(los.get("LosInfo"), False):
        return PonMetrics(supported=False, onu_state="LOS (No Fiber)", signal_health="unavailable")

    pon = _first_instance(
        objects,
        "OBJ_PON_OPTICALPARA_ID",
        "OBJ_PON_OPTICAL_ID",
        "OBJ_GPON_OPTICAL_ID",
        "OBJ_PON_INFO_ID",
    )
    if not pon:
        return PonMetrics(supported=False, signal_health="unavailable")

    rx_dbm = _parse_float(pon.get("RxPower") or pon.get("RxPowerDbm"))
    if rx_dbm is not None and rx_dbm <= -39.0:
        return PonMetrics(supported=False, onu_state="LOS (No Fiber)", signal_health="unavailable")

    tx_dbm = _parse_float(pon.get("TxPower") or pon.get("TxPowerDbm"))
    temp_c = _parse_float(pon.get("Temperature") or pon.get("Temp") or pon.get("TempC"))
    volt_raw = _parse_float(pon.get("Voltage") or pon.get("Volt") or pon.get("VoltageV"))
    voltage_v = round(volt_raw / 1000.0, 3) if (volt_raw is not None and volt_raw > 100.0) else volt_raw
    bias_ma = _parse_float(pon.get("BiasCurrent") or pon.get("Current") or pon.get("BiasCurrentMa"))

    reg = _first_instance(objects, "OBJ_GPONREGSTATUS_ID")
    reg_raw = (reg.get("RegStatus") or "").strip()
    onu_state = _GPON_REG_STATES.get(reg_raw) or (pon.get("OnuState") or pon.get("State") or "").strip() or None
    if onu_state is None and reg_raw:
        onu_state = f"O{reg_raw}"

    health = compute_pon_signal_health(rx_dbm, supported=True)
    return PonMetrics(
        supported=True,
        rx_power_dbm=round(rx_dbm, 2) if rx_dbm is not None else None,
        tx_power_dbm=round(tx_dbm, 2) if tx_dbm is not None else None,
        temperature_c=round(temp_c, 1) if temp_c is not None else None,
        voltage_v=voltage_v,
        bias_current_ma=round(bias_ma, 2) if bias_ma is not None else None,
        onu_state=onu_state,
        signal_health=health,  # type: ignore[arg-type]
    )


def _normalize_band(raw_band: str) -> str:
    lowered = (raw_band or "").strip().lower()
    if "5" in lowered:
        return "5GHz"
    return "2.4GHz"


def _inst_number(inst_id: str, prefix: str) -> int | None:
    match = re.search(rf"{re.escape(prefix)}(\d+)", inst_id or "", re.IGNORECASE)
    return int(match.group(1)) if match else None


def _format_standard(raw_std: str, band: str, model: str) -> str:
    std = (raw_std or "").strip()
    lowered = std.lower()
    if not std:
        return "802.11ax" if model.upper() == "F6600P" else "802.11ac"
    if "802.11" in lowered:
        return std
    if "ax" in lowered:
        return f"802.11ax ({std})"
    if "ac" in lowered:
        return f"802.11ac ({std})"
    if "n" in lowered:
        return f"802.11n ({std})"
    return std


def _format_security_mode(inst: dict[str, str]) -> str:
    explicit = (inst.get("SecurityMode") or "").strip()
    if explicit:
        return explicit
    beacon = (inst.get("BeaconType") or "").strip()
    wpa3_auth = (inst.get("WPA3AuthMode") or "").strip()
    i11_auth = (inst.get("11iAuthMode") or "").strip()
    if beacon == "Basic" and (inst.get("WEPAuthMode") or "None").strip() in ("", "None"):
        return "Open"
    if wpa3_auth:
        if "WPAand11i" in beacon or "11i" in beacon or i11_auth:
            return "WPA2/WPA3-PSK"
        return "WPA3-SAE"
    if "11i" in beacon and "WPA" in beacon:
        return "WPA/WPA2-PSK"
    if "11i" in beacon or "WPA2" in beacon:
        return "WPA2-PSK"
    return beacon or "WPA2-PSK"


def _merge_instances_by_id(instances: list[dict[str, str]]) -> list[dict[str, str]]:
    by_id: dict[str, dict[str, str]] = {}
    order: list[str] = []
    for idx, inst in enumerate(instances):
        inst_id = (inst.get("_InstID") or f"__pos_{idx}").strip()
        if inst_id not in by_id:
            by_id[inst_id] = {}
            order.append(inst_id)
        for key, val in inst.items():
            if val != "" or key not in by_id[inst_id]:
                by_id[inst_id][key] = val
    return [by_id[key] for key in order]


def _extract_psk_map(
    objects: dict[str, list[dict[str, str]]],
    ap_instances: list[dict[str, str]],
    sess_token: str | None,
) -> dict[str, str]:
    psk_map: dict[str, str] = {}
    psk_list = objects.get("OBJ_WLANPSK_ID", [])
    if sess_token and psk_list:
        from app.zte.auth import decode_zte_value
    else:
        decode_zte_value = None  # type: ignore[assignment]
    for idx, psk in enumerate(psk_list):
        raw_pw = psk.get("KeyPassphrase") or psk.get("PreSharedKey") or ""
        if sess_token and raw_pw and decode_zte_value is not None:
            raw_pw = decode_zte_value(raw_pw, sess_token)
        psk_inst_id = (psk.get("_InstID") or "").strip()
        ap_match = re.match(r"^(DEV\.WIFI\.AP\d+)", psk_inst_id, re.IGNORECASE)
        if ap_match:
            psk_map[ap_match.group(1).upper()] = raw_pw
        elif psk_inst_id:
            psk_map[psk_inst_id.upper()] = raw_pw
        if idx < len(ap_instances):
            ap_id = (ap_instances[idx].get("_InstID") or "").strip().upper()
            if ap_id and ap_id not in psk_map:
                psk_map[ap_id] = raw_pw
            psk_map[f"__IDX_{idx + 1}"] = raw_pw
    return psk_map


def parse_wifi(
    xml_text: str | bytes,
    router_id: str,
    router_name: str,
    model: str,
    extra_xmls: list[str | bytes] | None = None,
    sess_token: str | None = None,
) -> WifiConfig:
    """Parse ZTE WLAN XML into WifiConfig (masking all passphrases)."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    setting = _first_instance(objects, "OBJ_WLAN_SETTING_ID", "OBJ_WLAN_CONFIG_ID")
    map_master = _first_instance(objects, "OBJ_MAP_MASTER_ID", "OBJ_MULTIAP_BANDSTEER_ID")
    netsphere = _first_instance(objects, "OBJ_NETSPHERE_MAP_ID")
    if "EnBandSteer" in map_master:
        band_steering = _parse_bool(map_master.get("EnBandSteer"), False)
    elif "BandSteeringEnable" in setting:
        band_steering = _parse_bool(setting.get("BandSteeringEnable"), False)
    elif "MeshBSEnable" in netsphere:
        # On ZTE MultiAP HTML, MeshBSEnable uses 0=On, 1=Off.
        band_steering = (netsphere.get("MeshBSEnable") or "").strip() == "0"
    elif "MeshBSEnable" in map_master:
        band_steering = (map_master.get("MeshBSEnable") or "").strip() == "0"
    else:
        band_steering = False

    drv_by_radio: dict[str, dict[str, str]] = {}
    for drv in objects.get("OBJ_WLANCONFIGDRV_ID", []):
        view = (drv.get("WLANViewName") or drv.get("_InstID") or "").upper()
        if "RD1" in view:
            drv_by_radio.setdefault("2.4GHz", drv)
        elif "RD2" in view:
            drv_by_radio.setdefault("5GHz", drv)

    channel_widths_by_band: dict[str, set[int]] = {}
    channels_by_cc_band: dict[tuple[str, str], set[int]] = {}
    channels_by_band: dict[str, set[int]] = {}
    for ch_inst in objects.get("OBJ_CHANNEL_ID", []):
        ch_band = _normalize_band(ch_inst.get("Band", "2.4GHz"))
        ch_cc = (ch_inst.get("CountryCode") or "").strip().upper()
        w_val = _parse_width_mhz(ch_inst.get("BandWidth"))
        if w_val is not None:
            channel_widths_by_band.setdefault(ch_band, set()).add(w_val)
        for ch_item in _parse_csv(ch_inst.get("ChannelList")):
            ch_num = _parse_int(ch_item)
            if ch_num is not None and ch_num > 0:
                channels_by_band.setdefault(ch_band, set()).add(ch_num)
                if ch_cc:
                    channels_by_cc_band.setdefault((ch_cc, ch_band), set()).add(ch_num)

    raw_radios = objects.get("OBJ_WLAN_RADIO_ID", []) or _merge_instances_by_id(
        objects.get("OBJ_WLANSETTING_ID", [])
    )
    radios: list[WifiRadio] = []
    for inst in raw_radios:
        band = _normalize_band(inst.get("Band", "2.4GHz"))
        country_code = (inst.get("CountryCode") or "").strip().upper() or None
        widths = sorted(channel_widths_by_band.get(band, set()))
        if not widths:
            widths = [
                w for w in (_parse_int(item) for item in _parse_csv(inst.get("SupportedWidths"))) if w is not None
            ]
        if not widths:
            if band == "2.4GHz":
                widths = [20, 40]
            elif model.upper() == "F6600P":
                widths = [20, 40, 80, 160]
            else:
                widths = [20, 40, 80]

        if country_code and (country_code, band) in channels_by_cc_band:
            allowed_channels = sorted(channels_by_cc_band[(country_code, band)])
        elif band in channels_by_band:
            allowed_channels = sorted(channels_by_band[band])
        else:
            allowed_channels = []

        if band == "5GHz" and country_code in {"ID", "IDI"}:
            # Indonesia ISP ZTE firmware accepts UNII-1 in XML but stops RF broadcast outside UNII-3.
            unii3 = [ch for ch in allowed_channels if 149 <= ch <= 161]
            allowed_channels = unii3 or [149, 153, 157, 161]
        elif band == "2.4GHz" and not allowed_channels:
            allowed_channels = list(range(1, 14))

        drv = drv_by_radio.get(band, {})
        raw_channel = (inst.get("Channel") or drv.get("ChannelInUsed") or "Auto").strip()
        auto_ch = _parse_bool(inst.get("AutoChannelEnabled"), False)
        channel_str = f"Auto (Ch {raw_channel})" if (auto_ch and raw_channel.isdigit()) else raw_channel

        width_mhz = _parse_width_mhz(inst.get("BandWidth") or inst.get("ChannelWidth"))
        if width_mhz is None:
            width_mhz = _parse_width_mhz(drv.get("BandWidthInUsed"))
        if width_mhz is None:
            width_mhz = 20 if band == "2.4GHz" else 80

        radios.append(
            WifiRadio(
                band=band,  # type: ignore[arg-type]
                enabled=_parse_bool(inst.get("RadioStatus") or inst.get("RadioEnable") or inst.get("Enable"), True),
                standard=_format_standard(inst.get("Standard") or "", band, model),
                channel=channel_str,
                channel_width_mhz=width_mhz,
                supported_widths_mhz=widths,
                tx_power_percent=_parse_int(inst.get("TxPower"), 100) or 100,
                country_code=country_code,
                allowed_channels=allowed_channels,
            )
        )

    ap_instances = objects.get("OBJ_WLAN_AP_ID", []) or _merge_instances_by_id(objects.get("OBJ_WLANAP_ID", []))
    psk_map = _extract_psk_map(objects, ap_instances, sess_token)

    ssids: list[WifiSsid] = []
    for idx, inst in enumerate(ap_instances, start=1):
        ap_inst_id = (inst.get("_InstID") or "").strip()
        ap_num = _inst_number(ap_inst_id, "AP")
        ssid_index = _parse_int(inst.get("SsidIndex") or inst.get("Index"), ap_num or idx) or idx

        raw_band = inst.get("Band") or ""
        if not raw_band:
            view_name = (inst.get("WLANViewName") or "").upper()
            if "RD2" in view_name or (ap_num is not None and ap_num >= 5):
                raw_band = "5GHz"
            else:
                raw_band = "2.4GHz"
        band = _normalize_band(raw_band)

        ssid_name = (inst.get("ESSID") or inst.get("SSID") or "").strip()
        enabled = _parse_bool(inst.get("Enable"), True)
        if not ssid_name and not enabled:
            continue
        if not ssid_name:
            ssid_name = f"SSID_{ssid_index}"

        passphrase = (
            inst.get("KeyPassphrase")
            or inst.get("PreSharedKey")
            or psk_map.get(ap_inst_id.upper())
            or psk_map.get(f"__IDX_{idx}")
            or ""
        )
        security = _format_security_mode(inst)
        is_open = security.lower() in {"none", "open", "nopass"}
        alias = (inst.get("Alias") or "").lower()
        is_guest = _parse_bool(inst.get("IsGuest"), False) or ("guest" in alias) or ("guest" in ssid_name.lower())

        ssids.append(
            WifiSsid(
                index=ssid_index,
                band=band,  # type: ignore[arg-type]
                ssid=ssid_name,
                enabled=enabled,
                is_guest=is_guest,
                hidden=_parse_bool(inst.get("ESSIDHideEnable") or inst.get("Hidden"), False),
                security_mode=security,
                password_masked="••••••••" if (passphrase or not is_open) else "",
                password_available=(bool(passphrase) or not is_open) and not is_open,
                associated_clients=_parse_int(inst.get("AssociatedClients"), 0) or 0,
            )
        )

    return WifiConfig(
        router_id=router_id,
        router_name=router_name,
        model=model,
        band_steering_enabled=band_steering,
        radios=radios,
        ssids=ssids,
    )


def _escape_wifi_qr_field(value: str) -> str:
    """Escape special characters in WIFI: QR fields per ZXing specification."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace(":", "\\:")
        .replace('"', '\\"')
    )


def build_wifi_qr_payload(ssid: str, password: str, security_mode: str, hidden: bool) -> str:
    """Build a standard WIFI: QR code payload string."""
    sec_upper = (security_mode or "").upper()
    if "OPEN" in sec_upper or "NONE" in sec_upper or "NOPASS" in sec_upper:
        auth_type = "nopass"
    elif "WEP" in sec_upper:
        auth_type = "WEP"
    else:
        auth_type = "WPA"

    escaped_ssid = _escape_wifi_qr_field(ssid)
    escaped_pw = _escape_wifi_qr_field(password)
    hidden_flag = "true" if hidden else "false"
    if auth_type == "nopass":
        return f"WIFI:T:nopass;S:{escaped_ssid};H:{hidden_flag};;"
    return f"WIFI:T:{auth_type};S:{escaped_ssid};P:{escaped_pw};H:{hidden_flag};;"


def parse_wifi_qr(
    xml_text: str | bytes,
    router_id: str,
    ssid_index: int,
    sess_token: str | None = None,
) -> WifiQrResponse:
    """Extract a specific SSID's QR credentials from WLAN XML without logging secrets."""
    objects = parse_xml_objects(xml_text)
    ap_instances = objects.get("OBJ_WLAN_AP_ID", []) or _merge_instances_by_id(objects.get("OBJ_WLANAP_ID", []))
    psk_map = _extract_psk_map(objects, ap_instances, sess_token)

    for idx, inst in enumerate(ap_instances, start=1):
        ap_inst_id = (inst.get("_InstID") or "").strip()
        ap_num = _inst_number(ap_inst_id, "AP")
        current_index = _parse_int(inst.get("SsidIndex") or inst.get("Index"), ap_num or idx) or idx
        if current_index == ssid_index:
            ssid = (inst.get("ESSID") or inst.get("SSID") or f"SSID_{ssid_index}").strip()
            security = _format_security_mode(inst)
            hidden = _parse_bool(inst.get("ESSIDHideEnable") or inst.get("Hidden"), False)
            password = (
                inst.get("KeyPassphrase")
                or inst.get("PreSharedKey")
                or psk_map.get(ap_inst_id.upper())
                or psk_map.get(f"__IDX_{idx}")
                or ""
            )
            payload = build_wifi_qr_payload(ssid, password, security, hidden)
            return WifiQrResponse(
                router_id=router_id,
                ssid_index=ssid_index,
                ssid=ssid,
                security_mode=security,
                hidden=hidden,
                wifi_qr_payload=payload,
            )
    raise ZteXmlParseError(f"SSID index {ssid_index} not found in WLAN XML")


def _normalize_connection_type(raw_type: str, ssid: str | None) -> str:
    lowered = (raw_type or "").strip().lower()
    if lowered in {"wifi_5", "5g", "wlan_5g", "5ghz"}:
        return "wifi_5"
    if lowered in {"wifi_24", "2.4g", "24g", "wlan_2.4g", "2.4ghz"}:
        return "wifi_24"
    if "wifi" in lowered or "wlan" in lowered:
        if ssid and "5g" in ssid.lower():
            return "wifi_5"
        return "wifi_24"
    return "lan"


def _parse_rate_mbps(inst: dict[str, str]) -> int | None:
    direct = _parse_int(inst.get("LinkRate") or inst.get("LinkSpeed"))
    if direct is not None:
        return direct
    rx = _parse_int(inst.get("RxRate"), 0) or 0
    tx = _parse_int(inst.get("TxRate"), 0) or 0
    best = max(rx, tx)
    if best <= 0:
        return None
    if best >= 1000:
        return max(1, round(best / 1000))
    return best


def parse_accessdev(
    xml_text: str | bytes,
    router_id: str,
    router_name: str,
    extra_xmls: list[str | bytes] | None = None,
) -> list[ConnectedDevice]:
    """Parse ZTE accessdev + wlan_client_stat XML into deduplicated ConnectedDevice models."""
    objects = _merge_xml_objects(xml_text, extra_xmls)

    ap_lookup: dict[str, tuple[str, str]] = {}
    for ap in objects.get("OBJ_WLANAP_ID", []):
        ap_id = (ap.get("_InstID") or "").strip().upper()
        if not ap_id:
            continue
        essid = (ap.get("ESSID") or "").strip()
        ap_num = _inst_number(ap_id, "AP")
        band = "wifi_5" if (ap_num is not None and ap_num >= 5) or ("5g" in essid.lower()) else "wifi_24"
        ap_lookup[ap_id] = (essid, band)

    by_mac: dict[str, ConnectedDevice] = {}

    for inst in objects.get("OBJ_WLAN_AD_ID", []):
        mac = normalize_mac(inst.get("MACAddress") or inst.get("MacAddress") or "")
        if not mac:
            continue
        ad_id = (inst.get("_InstID") or "").strip().upper()
        ap_match = re.match(r"^(DEV\.WIFI\.AP\d+)", ad_id)
        parent_ap = ap_match.group(1) if ap_match else ""
        ap_ssid, ap_band = ap_lookup.get(parent_ap, ("", ""))

        ssid = (inst.get("SSID") or ap_ssid or "").strip() or None
        raw_conn = inst.get("InterfaceType") or inst.get("LinkType") or ""
        if raw_conn:
            conn_type = _normalize_connection_type(raw_conn, ssid)
        elif ap_band:
            conn_type = ap_band
        else:
            mode = (inst.get("CurrentMode") or "").lower()
            conn_type = "wifi_5" if ("ac" in mode or "11a" in mode or (ssid and "5g" in ssid.lower())) else "wifi_24"

        raw_name = (inst.get("HostName") or inst.get("AliasName") or inst.get("DeviceName") or "").strip()
        raw_iface = (inst.get("InterfaceName") or inst.get("PortName") or inst.get("LANPort") or parent_ap or "").strip()
        if is_generic_interface_placeholder(raw_name):
            interface_label = raw_iface or raw_name
            hostname = ""
        else:
            interface_label = raw_iface or None
            hostname = raw_name

        by_mac[mac] = ConnectedDevice(
            mac=mac,
            ip=(inst.get("IPAddress") or inst.get("IpAddress") or "").strip() or None,
            hostname=hostname,
            interface_label=interface_label or None,
            router_id=router_id,
            router_name=router_name,
            connection_type=conn_type,  # type: ignore[arg-type]
            ssid=ssid,
            rssi_dbm=_parse_int(inst.get("RSSI")),
            link_rate_mbps=_parse_rate_mbps(inst),
            active=_parse_bool(inst.get("Active"), True),
            seen_on_routers=[router_id],
        )

    for key in ("OBJ_ACCESSDEV_ID", "OBJ_LAN_DEV_ID"):
        for inst in objects.get(key, []):
            mac = normalize_mac(inst.get("MACAddress") or inst.get("MacAddress") or "")
            if not mac or mac in by_mac:
                continue
            ssid = (inst.get("SSID") or "").strip() or None
            conn_type = _normalize_connection_type(inst.get("InterfaceType") or inst.get("LinkType") or "lan", ssid)
            if conn_type == "lan":
                ssid = None
            raw_name = (inst.get("HostName") or inst.get("AliasName") or inst.get("DeviceName") or "").strip()
            raw_iface = (inst.get("InterfaceName") or inst.get("PortName") or inst.get("LANPort") or "").strip()
            if is_generic_interface_placeholder(raw_name):
                interface_label = raw_iface or raw_name
                hostname = ""
            else:
                interface_label = raw_iface or None
                hostname = raw_name

            by_mac[mac] = ConnectedDevice(
                mac=mac,
                ip=(inst.get("IPAddress") or inst.get("IpAddress") or "").strip() or None,
                hostname=hostname,
                interface_label=interface_label or None,
                router_id=router_id,
                router_name=router_name,
                connection_type=conn_type,  # type: ignore[arg-type]
                ssid=ssid,
                rssi_dbm=_parse_int(inst.get("RSSI")),
                link_rate_mbps=_parse_rate_mbps(inst),
                active=_parse_bool(inst.get("Active"), True),
                seen_on_routers=[router_id],
            )

    return list(by_mac.values())


def parse_dhcp(
    xml_text: str | bytes,
    router_id: str,
    extra_xmls: list[str | bytes] | None = None,
    sess_token: str | None = None,
) -> DhcpConfig:
    """Parse ZTE DHCP4S XML into DhcpConfig with AES decryption and normalized lease MACs."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    encoded_fields = extract_encoded_fields(xml_text, extra_xmls)
    cfg = _first_instance(objects, "OBJ_Br0AndDhcpsHosCfg_ID", "OBJ_DHCP4S_ID", "OBJ_DHCP_SERVER_ID")

    encrypted_fields: list[str] = []

    def _record_encrypted(name: str) -> None:
        if name not in encrypted_fields:
            encrypted_fields.append(name)

    dns_servers: list[str] = []
    if cfg.get("DnsServers"):
        raw_csv = cfg.get("DnsServers") or ""
        decoded_csv, still_enc = _decode_param_value(raw_csv, "DnsServers", encoded_fields, sess_token)
        if still_enc and "," not in raw_csv:
            _record_encrypted("DnsServers")
        else:
            for item in _parse_csv(decoded_csv):
                ip_val, item_enc = _decode_ipv4_param(item, "DnsServers", encoded_fields, sess_token)
                if item_enc:
                    _record_encrypted("DnsServers")
                elif ip_val and ip_val != "0.0.0.0" and ip_val not in dns_servers:
                    dns_servers.append(ip_val)
    else:
        for dns_key in ("DNSServer1", "DNSServer2", "DnsServer1", "DnsServer2", "PrimaryDns", "SecondaryDns"):
            raw_val = (cfg.get(dns_key) or "").strip()
            if not raw_val:
                continue
            ip_val, failed_enc = _decode_ipv4_param(raw_val, dns_key, encoded_fields, sess_token)
            if failed_enc:
                _record_encrypted(dns_key)
            elif ip_val and ip_val != "0.0.0.0" and ip_val not in dns_servers:
                dns_servers.append(ip_val)

    start_ip: str | None = None
    for start_key in ("MinAddress", "StartIP"):
        raw_start = (cfg.get(start_key) or "").strip()
        if raw_start:
            ip_val, failed_enc = _decode_ipv4_param(raw_start, start_key, encoded_fields, sess_token)
            if failed_enc:
                _record_encrypted("start_ip")
            else:
                start_ip = ip_val
            break

    end_ip: str | None = None
    for end_key in ("MaxAddress", "EndIP"):
        raw_end = (cfg.get(end_key) or "").strip()
        if raw_end:
            ip_val, failed_enc = _decode_ipv4_param(raw_end, end_key, encoded_fields, sess_token)
            if failed_enc:
                _record_encrypted("end_ip")
            else:
                end_ip = ip_val
            break

    static_bindings: dict[str, tuple[str, str]] = {}
    for static_inst in objects.get("OBJ_DHCPBIND_ID", []):
        raw_s_mac = (
            static_inst.get("MACAddr")
            or static_inst.get("MACAddress")
            or static_inst.get("MacAddress")
            or ""
        ).strip()
        mac_field = "MACAddr" if "MACAddr" in static_inst else ("MACAddress" if "MACAddress" in static_inst else "MacAddress")
        dec_s_mac, mac_enc = _decode_param_value(raw_s_mac, mac_field, encoded_fields, sess_token)
        s_mac = normalize_mac(raw_s_mac if mac_enc else dec_s_mac)
        if not s_mac:
            continue
        raw_s_ip = (static_inst.get("IPAddr") or static_inst.get("IPAddress") or static_inst.get("IpAddress") or "").strip()
        ip_field = "IPAddr" if "IPAddr" in static_inst else ("IPAddress" if "IPAddress" in static_inst else "IpAddress")
        s_ip, s_ip_enc = _decode_ipv4_param(raw_s_ip, ip_field, encoded_fields, sess_token)
        raw_s_name = (static_inst.get("Name") or static_inst.get("HostName") or "").strip()
        name_field = "Name" if "Name" in static_inst else "HostName"
        s_name, name_enc = _decode_param_value(raw_s_name, name_field, encoded_fields, sess_token)
        clean_name = "" if name_enc else ("" if is_generic_interface_placeholder(s_name) else s_name)
        static_bindings[s_mac] = ("" if s_ip_enc else s_ip, clean_name)

    leases: list[DhcpLease] = []
    seen_lease_macs: set[str] = set()
    for lease_key in ("OBJ_DHCPHOSTINFO_ID", "OBJ_DHCP_LEASE_ID"):
        for inst in objects.get(lease_key, []):
            mac = normalize_mac(
                inst.get("MACAddr") or inst.get("MACAddress") or inst.get("MacAddress") or ""
            )
            raw_ip = (inst.get("IPAddr") or inst.get("IPAddress") or inst.get("IpAddress") or "").strip()
            ip_field = "IPAddr" if "IPAddr" in inst else ("IPAddress" if "IPAddress" in inst else "IpAddress")
            ip, ip_enc = _decode_ipv4_param(raw_ip, ip_field, encoded_fields, sess_token)
            if not mac or not ip or ip_enc:
                continue
            raw_host = (inst.get("HostName") or "").strip()
            host_decoded, host_enc = _decode_param_value(raw_host, "HostName", encoded_fields, sess_token)
            clean_host = "" if host_enc else ("" if is_generic_interface_placeholder(host_decoded) else host_decoded)
            static_entry = static_bindings.get(mac)
            if not clean_host and static_entry and static_entry[1]:
                clean_host = static_entry[1]
            seen_lease_macs.add(mac)
            leases.append(
                DhcpLease(
                    mac=mac,
                    ip=ip,
                    hostname=clean_host,
                    expires_seconds=_parse_duration_seconds(
                        inst.get("ExpiredTime") or inst.get("LeaseTimeRemaining") or inst.get("ExpiresSeconds")
                    ),
                    is_static=(mac in static_bindings) or _parse_bool(inst.get("StaticLease"), False),
                )
            )

    for s_mac, (s_ip, s_name) in static_bindings.items():
        if s_mac not in seen_lease_macs and s_ip:
            leases.append(
                DhcpLease(
                    mac=s_mac,
                    ip=s_ip,
                    hostname=s_name,
                    expires_seconds=None,
                    is_static=True,
                )
            )

    enabled_raw = cfg.get("ServerEnable") if "ServerEnable" in cfg else cfg.get("Enable")
    return DhcpConfig(
        router_id=router_id,
        enabled=_parse_bool(enabled_raw, False),
        start_ip=start_ip,
        end_ip=end_ip,
        lease_time_seconds=_parse_int(cfg.get("LeaseTime")),
        dns_servers=dns_servers,
        leases=leases,
        encrypted=bool(encrypted_fields),
        encrypted_fields=encrypted_fields,
    )


def parse_wan(
    xml_text: str | bytes,
    router_id: str,
    danger_zone_unlocked: bool = False,
) -> WanSummary:
    """Parse ZTE WAN Internet XML into read-only WanSummary."""
    objects = parse_xml_objects(xml_text)
    wan = _select_primary_wan_instance(objects)
    tr069 = _first_instance(objects, "OBJ_TR069_ID")

    dns_servers = _parse_csv(wan.get("DnsServers"))
    if not dns_servers:
        for dns_key in ("DNS1", "DNS2", "DNS3", "DnsServer1", "DnsServer2"):
            val = (wan.get(dns_key) or "").strip()
            if val and val != "0.0.0.0" and val not in dns_servers:
                dns_servers.append(val)

    tr069_val = wan.get("Tr069Enable") or tr069.get("Enable")
    tr069_enabled = _parse_bool(tr069_val) if tr069_val is not None and tr069_val != "" else None

    return WanSummary(
        router_id=router_id,
        read_only_danger_zone=True,
        danger_zone_unlocked=danger_zone_unlocked,
        connection_type=(
            wan.get("ConnectionType")
            or wan.get("Addressingtype")
            or wan.get("linkMode")
            or wan.get("mode")
            or ""
        ).strip()
        or None,
        wan_ip=(wan.get("ExternalIPAddress") or wan.get("IPAddress") or wan.get("WanIp") or "").strip() or None,
        gateway=(wan.get("DefaultGateway") or wan.get("GateWay") or wan.get("Gateway") or "").strip() or None,
        vlan_id=_parse_int(wan.get("VLANID") or wan.get("VlanId")),
        dns_servers=dns_servers,
        tr069_enabled=tr069_enabled,
    )


def parse_mac_filter(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> list[str]:
    """Parse ZTE firewall/WLAN MAC filter XML into a deduplicated uppercase MAC list."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    macs: list[str] = []
    seen: set[str] = set()
    for key in ("OBJ_MACFILTER_ID", "OBJ_ACLCFG_ID", "OBJ_MAC_FILTER_ID", "OBJ_FW_MAC_ID"):
        for inst in objects.get(key, []):
            mac = normalize_mac(
                inst.get("MACAddress") or inst.get("MacAddress") or inst.get("MACAddr") or inst.get("SrcMac") or ""
            )
            if mac and mac not in seen:
                seen.add(mac)
                macs.append(mac)
    return macs


def parse_menu_tree(xml_text: str | bytes) -> list[dict[str, str]]:
    """Parse ZTE menu_tree XML entries for tag discovery."""
    objects = parse_xml_objects(xml_text)
    entries: list[dict[str, str]] = []
    for key in ("OBJ_MENU_TREE_ID", "OBJ_MENU_ID"):
        entries.extend(objects.get(key, []))
    return entries


def _normalize_protocol(raw: str | None) -> str:
    val = (raw or "TCP").strip().upper()
    if val in {"TCP_UDP", "TCP AND UDP", "TCP/UDP", "TCP+UDP", "BOTH", "ALL", "2"}:
        return "TCP_UDP"
    if val in {"UDP", "1"}:
        return "UDP"
    return "TCP"


def parse_port_forwards(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> list[PortForwardRule]:
    """Parse ZTE firewall port forwarding XML (OBJ_FWPM_ID) into PortForwardRule models."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    rules: list[PortForwardRule] = []
    for idx, inst in enumerate(objects.get("OBJ_FWPM_ID", []), start=1):
        internal_ip = (
            inst.get("InternalClient")
            or inst.get("InternalIP")
            or inst.get("LocalIP")
            or inst.get("DestIP")
            or ""
        ).strip()
        ext_port = _parse_int(
            inst.get("MinExtPort") or inst.get("ExternalPort") or inst.get("StartPort") or inst.get("ExtPort")
        )
        if not internal_ip or ext_port is None:
            continue
        int_port = _parse_int(
            inst.get("MinIntPort") or inst.get("InternalPort") or inst.get("IntPort") or inst.get("LocalPort"),
            ext_port,
        )
        if int_port is None:
            int_port = ext_port
        rule_id = (inst.get("_InstID") or "").strip() or f"pf-{idx}"
        name = (inst.get("Name") or inst.get("Alias") or inst.get("Description") or rule_id).strip()
        rules.append(
            PortForwardRule(
                id=rule_id,
                name=name,
                protocol=_normalize_protocol(inst.get("Protocol")),  # type: ignore[arg-type]
                external_port=ext_port,
                internal_ip=internal_ip,
                internal_port=int_port,
                enabled=_parse_bool(inst.get("Enable"), True),
            )
        )
    return rules


def parse_dmz(
    xml_text: str | bytes,
    router_id: str,
    sess_token: str | None = None,
) -> DmzConfig:
    """Parse ZTE firewall DMZ XML (OBJ_FWDMZ_ID) into DmzConfig."""
    objects = parse_xml_objects(xml_text)
    encoded_fields = extract_encoded_fields(xml_text)
    inst = _first_instance(objects, "OBJ_FWDMZ_ID", "OBJ_DMZ_ID")
    internal_ip: str | None = None
    for ip_key in ("DMZHostIPAddress", "InternalClient", "InternalIP", "IPAddress", "HostIP"):
        raw_ip = (inst.get(ip_key) or "").strip()
        if raw_ip:
            decoded_ip, failed_enc = _decode_ipv4_param(raw_ip, ip_key, encoded_fields, sess_token)
            if not failed_enc:
                internal_ip = decoded_ip
            break
    enabled = _parse_bool(inst.get("Enable"), False)
    return DmzConfig(
        router_id=router_id,
        enabled=enabled,
        internal_ip=internal_ip,
    )


def parse_dns(
    xml_text: str | bytes,
    router_id: str,
    extra_xmls: list[str | bytes] | None = None,
    sess_token: str | None = None,
) -> DnsConfig:
    """Parse ZTE LAN DHCP DNS + local DNS XML into DnsConfig with AES decryption."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    encoded_fields = extract_encoded_fields(xml_text, extra_xmls)
    dhcp_inst = _first_instance(objects, "OBJ_Br0AndDhcpsHosCfg_ID", "OBJ_DHCP4S_ID")
    local_inst = _first_instance(objects, "OBJ_DNS_ID")
    encrypted_fields: list[str] = []

    def _record_encrypted(name: str) -> None:
        if name not in encrypted_fields:
            encrypted_fields.append(name)

    def _collect_dns_from_inst(inst: dict[str, str], keys: tuple[str, ...]) -> list[str]:
        found: list[str] = []
        if inst.get("DnsServers"):
            raw_csv = inst.get("DnsServers") or ""
            decoded_csv, still_enc = _decode_param_value(raw_csv, "DnsServers", encoded_fields, sess_token)
            if still_enc and "," not in raw_csv:
                _record_encrypted("DnsServers")
            else:
                for item in _parse_csv(decoded_csv):
                    ip_val, item_enc = _decode_ipv4_param(item, "DnsServers", encoded_fields, sess_token)
                    if item_enc:
                        _record_encrypted("DnsServers")
                    elif ip_val and ip_val != "0.0.0.0" and ip_val not in found:
                        found.append(ip_val)
            return found

        for key in keys:
            val = (inst.get(key) or "").strip()
            if not val:
                continue
            ip_val, failed_enc = _decode_ipv4_param(val, key, encoded_fields, sess_token)
            if failed_enc:
                _record_encrypted(key)
            elif ip_val and ip_val != "0.0.0.0" and ip_val not in found:
                found.append(ip_val)
        return found

    # Prefer LAN DHCP server DNS (what clients actually receive), then fall back to local DNS page.
    dns_servers = _collect_dns_from_inst(
        dhcp_inst,
        ("DNSServer1", "DNSServer2", "DnsServer1", "DnsServer2", "PrimaryDns", "SecondaryDns"),
    )
    if not dns_servers:
        dns_servers = _collect_dns_from_inst(
            local_inst,
            ("SerIPAddress1", "SerIPAddress2", "SerIPAddress3", "DNSServer1", "DNSServer2"),
        )

    dns_source_raw = (dhcp_inst.get("DnsServerSource") or "").strip()
    if dns_source_raw == "1":
        dns_server_source: Literal["custom", "isp", "unknown"] | None = "isp"
    elif dns_source_raw == "0" or dns_servers:
        dns_server_source = "custom"
    else:
        dns_server_source = None

    domain: str | None = None
    for cand_inst in (dhcp_inst, local_inst):
        for dom_key in ("DomainName", "LocalDomainName", "Domain"):
            raw_dom = (cand_inst.get(dom_key) or "").strip()
            if raw_dom:
                decoded_dom, dom_enc = _decode_param_value(raw_dom, dom_key, encoded_fields, sess_token)
                if dom_enc:
                    _record_encrypted(dom_key)
                else:
                    domain = decoded_dom or None
                break
        if domain is not None:
            break

    return DnsConfig(
        router_id=router_id,
        dns_servers=dns_servers,
        domain_name=domain,
        dns_server_source=dns_server_source,
        encrypted=bool(encrypted_fields),
        encrypted_fields=encrypted_fields,
    )


def parse_parental_controls(
    xml_text: str | bytes,
    extra_xmls: list[str | bytes] | None = None,
) -> list[ParentalControlRule]:
    """Parse ZTE parental control XML (OBJ_PARENT_CONTROL_ID) into ParentalControlRule models."""
    objects = _merge_xml_objects(xml_text, extra_xmls)
    rules: list[ParentalControlRule] = []
    for idx, inst in enumerate(objects.get("OBJ_PARENT_CONTROL_ID", []), start=1):
        mac = normalize_mac(
            inst.get("MACAddress") or inst.get("MacAddress") or inst.get("MAC") or inst.get("SrcMac") or ""
        )
        if not mac:
            continue
        rule_id = (inst.get("_InstID") or "").strip() or f"pc-{idx}"
        name = (inst.get("Name") or inst.get("RuleName") or inst.get("HostName") or inst.get("Description") or rule_id).strip()
        schedule = (inst.get("Schedule") or "").strip()
        if not schedule:
            start_t = (inst.get("StartTime") or "").strip()
            end_t = (inst.get("EndTime") or "").strip()
            schedule = f"{start_t}-{end_t}" if (start_t and end_t) else "00:00-23:59"
        days = _parse_csv(inst.get("Days") or inst.get("WeekDays") or inst.get("Weekday"))
        rules.append(
            ParentalControlRule(
                id=rule_id,
                name=name,
                mac=mac,
                enabled=_parse_bool(inst.get("Enable"), True),
                schedule=schedule,
                days=days,
            )
        )
    return rules
