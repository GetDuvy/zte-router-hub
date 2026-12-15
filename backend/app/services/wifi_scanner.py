"""Read-only Wi-Fi spectrum & neighbor BSSID scanner and channel recommendation engine."""

from __future__ import annotations

import asyncio
from ctypes import POINTER, Structure, byref, c_ubyte, c_uint32, c_uint64, c_void_p, cast, sizeof, string_at
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Literal

from app.config import get_data_dir
from app.core.oui import lookup_oui_vendor
from app.errors import ErrorCode, ZteHubError
from app.schemas import (
    BandRecommendation,
    ChannelScore,
    ConnectedDevice,
    RouterChannelAssignment,
    RouterConfigItem,
    SuggestedFix,
    WifiAccessPoint,
    WifiChannelRecommendationsResponse,
    WifiConfig,
    WifiRadio,
    WifiScanResponse,
)
from app.zte.xml_parser import normalize_mac

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Band, channel, frequency, and spectral footprint helpers
# ---------------------------------------------------------------------------

CHANNELS_24GHZ: tuple[int, ...] = tuple(range(1, 14))
PREFERRED_24GHZ_CHANNELS: frozenset[int] = frozenset({1, 6, 11})

UNII1_CHANNELS: tuple[int, ...] = (36, 40, 44, 48)
UNII2A_DFS_CHANNELS: tuple[int, ...] = (52, 56, 60, 64)
UNII2C_DFS_CHANNELS: tuple[int, ...] = (100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144)
UNII3_CHANNELS: tuple[int, ...] = (149, 153, 157, 161)

CHANNELS_5GHZ: tuple[int, ...] = (
    UNII1_CHANNELS + UNII2A_DFS_CHANNELS + UNII2C_DFS_CHANNELS + UNII3_CHANNELS
)

_CENTER_5G_40MHZ: dict[int, int] = {
    36: 38, 40: 38,
    44: 46, 48: 46,
    52: 54, 56: 54,
    60: 62, 64: 62,
    100: 102, 104: 102,
    108: 110, 112: 110,
    116: 118, 120: 118,
    124: 126, 128: 126,
    132: 134, 136: 134,
    140: 142, 144: 142,
    149: 151, 153: 151,
    157: 159, 161: 159,
}

_CENTER_5G_80MHZ: dict[int, int] = {
    36: 42, 40: 42, 44: 42, 48: 42,
    52: 58, 56: 58, 60: 58, 64: 58,
    100: 106, 104: 106, 108: 106, 112: 106,
    116: 122, 120: 122, 124: 122, 128: 122,
    132: 138, 136: 138, 140: 138, 144: 138,
    149: 155, 153: 155, 157: 155, 161: 155,
}

_CENTER_5G_160MHZ: dict[int, int] = {
    36: 50, 40: 50, 44: 50, 48: 50, 52: 50, 56: 50, 60: 50, 64: 50,
    100: 114, 104: 114, 108: 114, 112: 114, 116: 114, 120: 114, 124: 114, 128: 114,
}

_PRIMARY_5GHZ_PREFERRED: frozenset[int] = frozenset({36, 44, 52, 60, 100, 108, 116, 132, 149, 161})
_CH_NUM_RE = re.compile(r"(\d+)")


def extract_channel_number(raw_channel: str | int | None) -> int | None:
    """Extract numeric Wi-Fi channel from strings like 'Auto (Ch 6)' or '36'."""
    if raw_channel is None:
        return None
    if isinstance(raw_channel, int):
        return raw_channel
    match = _CH_NUM_RE.search(str(raw_channel))
    return int(match.group(1)) if match else None


def frequency_to_channel_and_band(freq_mhz: int) -> tuple[Literal["2.4GHz", "5GHz"], int] | None:
    """Convert center frequency in MHz to (band, primary_channel), ignoring 6 GHz/invalid."""
    if 2412 <= freq_mhz <= 2472:
        offset = freq_mhz - 2407
        if offset % 5 == 0:
            return ("2.4GHz", offset // 5)
    if freq_mhz == 2484:
        return ("2.4GHz", 14)
    if 5180 <= freq_mhz <= 5885:
        offset = freq_mhz - 5000
        if offset % 5 == 0:
            return ("5GHz", offset // 5)
    return None


def channel_to_frequency(band: Literal["2.4GHz", "5GHz"], channel: int | float) -> int:
    """Convert (band, channel) to center frequency in MHz."""
    if band == "2.4GHz":
        if channel == 14:
            return 2484
        return int(round(2407 + channel * 5))
    return int(round(5000 + channel * 5))


def is_dfs_channel(channel: int) -> bool:
    """Return True if 5 GHz channel falls in DFS UNII-2A/2C range (52-144)."""
    return 52 <= channel <= 144


def get_5ghz_unii_band(channel: int) -> str:
    """Return human-readable 5 GHz UNII sub-band label."""
    if 36 <= channel <= 48:
        return "UNII-1"
    if 52 <= channel <= 64:
        return "UNII-2A (DFS)"
    if 100 <= channel <= 144:
        return "UNII-2C (DFS)"
    return "UNII-3"


def clamp_channel_width(width: int | None) -> Literal[20, 40, 80, 160]:
    """Snap any parsed channel width to a supported 20/40/80/160 MHz value."""
    if width is None or width <= 20:
        return 20
    if width <= 40:
        return 40
    if width <= 80:
        return 80
    return 160


def derive_center_channel(
    band: Literal["2.4GHz", "5GHz"],
    primary_channel: int,
    width_mhz: int,
    raw_center: int | None = None,
) -> int:
    """Resolve the spectral center channel for a given primary channel and width."""
    width = clamp_channel_width(width_mhz)
    if band == "2.4GHz":
        if width == 40 and raw_center is not None and 3 <= raw_center <= 11:
            return raw_center
        if width == 40:
            return min(11, max(3, primary_channel + 2 if primary_channel <= 7 else primary_channel - 2))
        return primary_channel

    if width == 160:
        if raw_center in (50, 114):
            return raw_center
        return _CENTER_5G_160MHZ.get(primary_channel, primary_channel)
    if width == 80:
        if raw_center in (42, 58, 106, 122, 138, 155):
            return raw_center
        return _CENTER_5G_80MHZ.get(primary_channel, primary_channel)
    if width == 40:
        if raw_center is not None and abs(raw_center - primary_channel) == 2:
            return raw_center
        return _CENTER_5G_40MHZ.get(primary_channel, primary_channel)
    return primary_channel


def channel_span_mhz(
    band: Literal["2.4GHz", "5GHz"],
    center_channel: int,
    width_mhz: int,
) -> tuple[float, float]:
    """Return [low_mhz, high_mhz] occupied by a channel centered at center_channel."""
    center_freq = channel_to_frequency(band, center_channel)
    half = clamp_channel_width(width_mhz) / 2.0
    return (center_freq - half, center_freq + half)


def spans_overlap_mhz(span_a: tuple[float, float], span_b: tuple[float, float]) -> float:
    """Return overlap width in MHz between two frequency intervals."""
    return max(0.0, min(span_a[1], span_b[1]) - max(span_a[0], span_b[0]))


def rssi_to_signal_percent(rssi_dbm: int) -> int:
    """Map RSSI in dBm (-100..-30) to 0..100% signal quality."""
    if rssi_dbm <= -100:
        return 0
    if rssi_dbm >= -50:
        return 100
    return max(0, min(100, 2 * (rssi_dbm + 100)))


def signal_percent_to_rssi(signal_percent: int) -> int:
    """Approximate dBm from Windows 0..100% signal strength."""
    pct = max(0, min(100, int(signal_percent)))
    return max(-100, min(-30, round(pct / 2.0) - 100))


# ---------------------------------------------------------------------------
# 802.11 Information Element (IE) parser
# ---------------------------------------------------------------------------

_RSN_OUI = b"\x00\x0f\xac"
_WPA1_OUI_TYPE = b"\x00\x50\xf2\x01"
_CAP_PRIVACY = 0x0010


def _decode_vht_op_width(vht_w: int, ccfs0: int, ccfs1: int, fallback: int) -> tuple[Literal[20, 40, 80, 160], int | None]:
    """Decode VHT/HE Operation Channel Width + CCFS0/CCFS1 fields."""
    if vht_w == 2:
        return (160, ccfs0 or ccfs1 or None)
    if vht_w == 3:
        return (160, ccfs0 or None)
    if vht_w == 1:
        if ccfs1 > 0 and abs(ccfs1 - ccfs0) == 8:
            # IEEE 802.11-2016+ 160 MHz encoding: ccfs0 is primary 80 MHz center, ccfs1 is 160 MHz center
            return (160, ccfs1)
        if ccfs1 > 0 and abs(ccfs1 - ccfs0) > 16:
            # 80+80 MHz represented as 160 MHz footprint on primary segment
            return (160, ccfs0 or None)
        return (80, ccfs0 or None)
    return (clamp_channel_width(fallback), None)


def _parse_rsn_akms(payload: bytes) -> set[int]:
    """Extract AKM suite type bytes from an IEEE 802.11 RSN (EID 48) payload."""
    akms: set[int] = set()
    # Version (2) + Group Data Cipher Suite (4) + Pairwise Count (2)
    if len(payload) < 8:
        return akms
    pairwise_count = int.from_bytes(payload[6:8], "little")
    pos = 8 + pairwise_count * 4
    if pos + 2 > len(payload):
        return akms
    akm_count = int.from_bytes(payload[pos : pos + 2], "little")
    pos += 2
    for _ in range(akm_count):
        if pos + 4 > len(payload):
            break
        suite = payload[pos : pos + 4]
        if suite[:3] == _RSN_OUI:
            akms.add(suite[3])
        pos += 4
    return akms


def _classify_security(
    *,
    has_rsn: bool,
    akms: set[int],
    has_wpa1: bool,
    capability_info: int,
) -> str:
    if has_rsn:
        has_sae = bool(akms & {8, 9, 24})
        has_psk = bool(akms & {2, 4, 6})
        has_eap = bool(akms & {1, 3, 5})
        has_owe = 18 in akms
        if has_sae and has_psk:
            return "WPA2/WPA3-PSK"
        if has_sae:
            return "WPA3-SAE"
        if has_eap:
            return "WPA2-Enterprise"
        if has_owe:
            return "OWE"
        if has_wpa1:
            return "WPA/WPA2-PSK"
        return "WPA2-PSK"
    if has_wpa1:
        return "WPA-PSK"
    if capability_info & _CAP_PRIVACY:
        return "WEP"
    return "Open"


@dataclass
class ParsedIeMetadata:
    """Decoded 802.11 Information Element attributes for a BSS beacon/probe."""

    channel_width_mhz: Literal[20, 40, 80, 160]
    center_channel: int
    standard: str
    security: str
    channel_utilization_pct: float | None = None
    ssid_override: str | None = None


def parse_80211_ies(
    ie_bytes: bytes,
    *,
    band: Literal["2.4GHz", "5GHz"],
    primary_channel: int,
    phy_type: int = 0,
    capability_info: int = 0,
) -> ParsedIeMetadata:
    """Decode HT/VHT/HE/EHT channel width, BSS Load utilization, Wi-Fi generation, and security."""
    width: Literal[20, 40, 80, 160] = 20
    raw_center: int | None = None
    vht_width_set = False
    has_ht = False
    has_vht = False
    has_he = False
    has_eht = False
    has_rsn = False
    has_wpa1 = False
    akms: set[int] = set()
    utilization_pct: float | None = None
    ssid_override: str | None = None

    pos = 0
    total = len(ie_bytes)
    while pos + 2 <= total:
        eid = ie_bytes[pos]
        length = ie_bytes[pos + 1]
        pos += 2
        if pos + length > total:
            break
        payload = ie_bytes[pos : pos + length]
        pos += length

        if eid == 0 and length > 0 and any(b != 0 for b in payload):
            try:
                decoded = payload.decode("utf-8")
            except UnicodeDecodeError:
                decoded = payload.decode("latin-1", errors="replace")
            if decoded.strip():
                ssid_override = decoded
        elif eid == 11 and length >= 5:
            # BSS Load IE (EID 11): Station Count (2B), Channel Utilization (1B: 0..255), Available Admission (2B)
            utilization_pct = round((payload[2] * 100.0) / 255.0, 1)
        elif eid == 45:
            has_ht = True
        elif eid == 61 and length >= 2:
            has_ht = True
            sec_offset = payload[1] & 0x03
            sta_width = (payload[1] >> 2) & 0x01
            if sta_width == 1 and width < 40:
                if sec_offset == 1:
                    width = 40
                    raw_center = primary_channel + 2
                elif sec_offset == 3:
                    width = 40
                    raw_center = primary_channel - 2
        elif eid == 191:
            has_vht = True
        elif eid == 192 and length >= 3:
            has_vht = True
            dec_w, dec_center = _decode_vht_op_width(payload[0], payload[1], payload[2], width)
            if dec_w > width or (dec_w >= 80 and not vht_width_set):
                width = dec_w
                raw_center = dec_center
                vht_width_set = dec_w >= 80
        elif eid == 48:
            has_rsn = True
            akms.update(_parse_rsn_akms(payload))
        elif eid == 221 and length >= 4 and payload[:4] == _WPA1_OUI_TYPE:
            has_wpa1 = True
        elif eid == 255 and length >= 1:
            ext_id = payload[0]
            if ext_id == 35:
                has_he = True
            elif ext_id == 36 and length >= 7:
                has_he = True
                he_op_params = int.from_bytes(payload[1:4], "little")
                vht_info_present = bool((he_op_params >> 14) & 0x01)
                if vht_info_present and length >= 10:
                    # 3-byte HE Operation Parameter + 1-byte BSS Color + 2-byte Basic MCS + 3-byte VHT Op Info
                    vht_w, ccfs0, ccfs1 = payload[7], payload[8], payload[9]
                    dec_w, dec_center = _decode_vht_op_width(vht_w, ccfs0, ccfs1, width)
                    if dec_w > width or (dec_w >= 80 and not vht_width_set):
                        width = dec_w
                        raw_center = dec_center
                        vht_width_set = dec_w >= 80
            elif ext_id in (106, 108):
                has_eht = True

    if has_eht or phy_type == 11:
        standard = "Wi-Fi 7"
    elif has_he or phy_type == 10:
        standard = "Wi-Fi 6"
    elif has_vht or phy_type == 8:
        standard = "Wi-Fi 5"
    elif has_ht or phy_type == 7:
        standard = "Wi-Fi 4"
    elif phy_type == 4:
        standard = "802.11a"
    elif phy_type == 5:
        standard = "802.11b"
    elif phy_type == 6:
        standard = "802.11g"
    else:
        standard = "802.11a/b/g"

    center_channel = derive_center_channel(band, primary_channel, width, raw_center=raw_center)
    security = _classify_security(
        has_rsn=has_rsn,
        akms=akms,
        has_wpa1=has_wpa1,
        capability_info=capability_info,
    )
    return ParsedIeMetadata(
        channel_width_mhz=width,
        center_channel=center_channel,
        standard=standard,
        security=security,
        channel_utilization_pct=utilization_pct,
        ssid_override=ssid_override,
    )


# ---------------------------------------------------------------------------
# Windows Native wlanapi.dll scanner (zero admin privileges required)
# ---------------------------------------------------------------------------

_ERROR_SUCCESS = 0
_ERROR_ACCESS_DENIED = 5
_WLAN_NOTIFICATION_SOURCE_ACM = 0x00000008
_WLAN_ACM_SCAN_COMPLETE = 7
_WLAN_ACM_SCAN_FAIL = 8
_DOT11_BSS_TYPE_ANY = 3


if sys.platform == "win32":
    from ctypes import WINFUNCTYPE, WinDLL, wintypes

    class GUID(Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", c_ubyte * 8),
        ]

    class WLAN_INTERFACE_INFO(Structure):
        _fields_ = [
            ("InterfaceGuid", GUID),
            ("strInterfaceDescription", wintypes.WCHAR * 256),
            ("isState", c_uint32),
        ]

    class WLAN_INTERFACE_INFO_LIST(Structure):
        _fields_ = [
            ("dwNumberOfItems", wintypes.DWORD),
            ("dwIndex", wintypes.DWORD),
            ("InterfaceInfo", WLAN_INTERFACE_INFO * 1),
        ]

    class DOT11_SSID(Structure):
        _fields_ = [
            ("uSSIDLength", wintypes.ULONG),
            ("ucSSID", c_ubyte * 32),
        ]

    class WLAN_RATE_SET(Structure):
        _fields_ = [
            ("uRateSetLength", wintypes.ULONG),
            ("usRateSet", wintypes.USHORT * 126),
        ]

    class WLAN_BSS_ENTRY(Structure):
        _fields_ = [
            ("dot11Ssid", DOT11_SSID),
            ("uPhyId", wintypes.ULONG),
            ("dot11Bssid", c_ubyte * 6),
            ("dot11BssType", c_uint32),
            ("dot11BssPhyType", c_uint32),
            ("lRssi", wintypes.LONG),
            ("uLinkQuality", wintypes.ULONG),
            ("bInRegDomain", wintypes.BOOL),
            ("usBeaconPeriod", wintypes.USHORT),
            ("ullTimestamp", c_uint64),
            ("ullHostTimestamp", c_uint64),
            ("usCapabilityInformation", wintypes.USHORT),
            ("ulChCenterFrequency", wintypes.ULONG),
            ("wlanRateSet", WLAN_RATE_SET),
            ("ulIeOffset", wintypes.ULONG),
            ("ulIeSize", wintypes.ULONG),
        ]

    class WLAN_BSS_LIST(Structure):
        _fields_ = [
            ("dwTotalSize", wintypes.DWORD),
            ("dwNumberOfItems", wintypes.DWORD),
            ("wlanBssEntries", WLAN_BSS_ENTRY * 1),
        ]

    class WLAN_NOTIFICATION_DATA(Structure):
        _fields_ = [
            ("NotificationSource", wintypes.DWORD),
            ("NotificationCode", wintypes.DWORD),
            ("InterfaceGuid", GUID),
            ("dwDataSize", wintypes.DWORD),
            ("pData", c_void_p),
        ]

    _WLAN_NOTIFY_CALLBACK = WINFUNCTYPE(None, POINTER(WLAN_NOTIFICATION_DATA), c_void_p)


def _decode_ssid_bytes(raw_bytes: bytes) -> tuple[str, bool]:
    """Decode SSID bytes and mark empty/null SSIDs as '(Hidden)'."""
    if not raw_bytes or all(b == 0 for b in raw_bytes):
        return ("(Hidden)", True)
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1", errors="replace")
    cleaned = text.rstrip("\x00")
    if not cleaned.strip():
        return ("(Hidden)", True)
    return (cleaned, False)


def _raise_location_required() -> None:
    raise ZteHubError(
        code=ErrorCode.LOCATION_PERMISSION_REQUIRED,
        message=(
            "Windows Location Services permission is required for Wi-Fi BSSID scanning. "
            "Enable Settings -> Privacy & security -> Location -> Location services & Let desktop apps access your location."
        ),
        status_code=403,
    )


def _load_wlanapi() -> Any:
    """Load wlanapi.dll and declare ctypes signatures."""
    from ctypes import WinDLL, wintypes

    dll = WinDLL("wlanapi.dll")
    dll.WlanOpenHandle.argtypes = [wintypes.DWORD, c_void_p, POINTER(wintypes.DWORD), POINTER(wintypes.HANDLE)]
    dll.WlanOpenHandle.restype = wintypes.DWORD

    dll.WlanCloseHandle.argtypes = [wintypes.HANDLE, c_void_p]
    dll.WlanCloseHandle.restype = wintypes.DWORD

    dll.WlanFreeMemory.argtypes = [c_void_p]
    dll.WlanFreeMemory.restype = None

    dll.WlanEnumInterfaces.argtypes = [wintypes.HANDLE, c_void_p, POINTER(POINTER(WLAN_INTERFACE_INFO_LIST))]
    dll.WlanEnumInterfaces.restype = wintypes.DWORD

    dll.WlanScan.argtypes = [wintypes.HANDLE, POINTER(GUID), c_void_p, c_void_p, c_void_p]
    dll.WlanScan.restype = wintypes.DWORD

    dll.WlanGetNetworkBssList.argtypes = [
        wintypes.HANDLE,
        POINTER(GUID),
        c_void_p,
        c_uint32,
        wintypes.BOOL,
        c_void_p,
        POINTER(POINTER(WLAN_BSS_LIST)),
    ]
    dll.WlanGetNetworkBssList.restype = wintypes.DWORD

    dll.WlanRegisterNotification.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.BOOL,
        _WLAN_NOTIFY_CALLBACK,
        c_void_p,
        c_void_p,
        POINTER(wintypes.DWORD),
    ]
    dll.WlanRegisterNotification.restype = wintypes.DWORD
    return dll


def scan_windows_wlanapi(*, trigger_scan: bool = True, scan_timeout_s: float = 3.5) -> tuple[list[WifiAccessPoint], str | None]:
    """Scan surrounding Wi-Fi BSSIDs via Windows native wlanapi.dll without admin privileges."""
    if sys.platform != "win32":
        raise OSError("wlanapi.dll is only supported on Windows.")

    from ctypes import addressof, wintypes

    dll = _load_wlanapi()
    negotiated_version = wintypes.DWORD()
    client_handle = wintypes.HANDLE()
    iface_list_ptr = POINTER(WLAN_INTERFACE_INFO_LIST)()

    ret = dll.WlanOpenHandle(2, None, byref(negotiated_version), byref(client_handle))
    if ret == _ERROR_ACCESS_DENIED:
        _raise_location_required()
    if ret != _ERROR_SUCCESS:
        raise OSError(f"WlanOpenHandle failed with Win32 error {ret}")

    notification_registered = False
    try:
        ret = dll.WlanEnumInterfaces(client_handle, None, byref(iface_list_ptr))
        if ret == _ERROR_ACCESS_DENIED:
            _raise_location_required()
        if ret != _ERROR_SUCCESS:
            raise OSError(f"WlanEnumInterfaces failed with Win32 error {ret}")

        if not iface_list_ptr or iface_list_ptr.contents.dwNumberOfItems == 0:
            raise ZteHubError(
                code=ErrorCode.WIFI_SCAN_UNAVAILABLE,
                message="No active Windows WLAN interfaces were found.",
                status_code=503,
            )

        num_ifaces = int(iface_list_ptr.contents.dwNumberOfItems)
        first_iface = iface_list_ptr.contents.InterfaceInfo[0]
        iface_array_addr = addressof(iface_list_ptr.contents) + WLAN_INTERFACE_INFO_LIST.InterfaceInfo.offset
        iface_name = str(first_iface.strInterfaceDescription).strip() or None

        aps_by_bssid: dict[str, WifiAccessPoint] = {}

        for idx in range(num_ifaces):
            iface = WLAN_INTERFACE_INFO.from_address(iface_array_addr + idx * sizeof(WLAN_INTERFACE_INFO))
            guid = iface.InterfaceGuid
            if idx == 0 and not iface_name:
                iface_name = str(iface.strInterfaceDescription).strip() or None

            if trigger_scan:
                scan_done = threading.Event()

                def _on_notify(data_ptr: Any, _ctx: Any) -> None:
                    if not data_ptr:
                        return
                    data = data_ptr.contents
                    if (
                        data.NotificationSource == _WLAN_NOTIFICATION_SOURCE_ACM
                        and data.NotificationCode in (_WLAN_ACM_SCAN_COMPLETE, _WLAN_ACM_SCAN_FAIL)
                    ):
                        scan_done.set()

                cb = _WLAN_NOTIFY_CALLBACK(_on_notify)
                prev_src = wintypes.DWORD()
                reg_ret = dll.WlanRegisterNotification(
                    client_handle,
                    _WLAN_NOTIFICATION_SOURCE_ACM,
                    True,
                    cb,
                    None,
                    None,
                    byref(prev_src),
                )
                notification_registered = reg_ret == _ERROR_SUCCESS
                try:
                    scan_ret = dll.WlanScan(client_handle, byref(guid), None, None, None)
                    if scan_ret == _ERROR_ACCESS_DENIED:
                        _raise_location_required()
                    if scan_ret == _ERROR_SUCCESS and notification_registered:
                        scan_done.wait(timeout=scan_timeout_s)
                    elif scan_ret == _ERROR_SUCCESS:
                        time.sleep(min(1.5, scan_timeout_s))
                finally:
                    if notification_registered:
                        dll.WlanRegisterNotification(client_handle, 0, True, _WLAN_NOTIFY_CALLBACK(), None, None, None)
                        notification_registered = False

            bss_list_ptr = POINTER(WLAN_BSS_LIST)()
            bss_ret = dll.WlanGetNetworkBssList(
                client_handle,
                byref(guid),
                None,
                _DOT11_BSS_TYPE_ANY,
                False,
                None,
                byref(bss_list_ptr),
            )
            if bss_ret == _ERROR_ACCESS_DENIED:
                _raise_location_required()
            if bss_ret != _ERROR_SUCCESS or not bss_list_ptr:
                continue

            try:
                bss_list = bss_list_ptr.contents
                count = int(bss_list.dwNumberOfItems)
                total_size = int(bss_list.dwTotalSize)
                base_addr = addressof(bss_list)
                entries_base = base_addr + WLAN_BSS_LIST.wlanBssEntries.offset
                entry_size = sizeof(WLAN_BSS_ENTRY)

                for i in range(count):
                    entry_addr = entries_base + i * entry_size
                    if (entry_addr - base_addr) + entry_size > total_size:
                        break
                    entry = WLAN_BSS_ENTRY.from_address(entry_addr)
                    # ulChCenterFrequency is in kHz in Windows WLAN_BSS_ENTRY
                    freq_khz = int(entry.ulChCenterFrequency)
                    freq_mhz = freq_khz // 1000 if freq_khz > 100_000 else freq_khz
                    band_chan = frequency_to_channel_and_band(freq_mhz)
                    if band_chan is None:
                        continue
                    band, primary_ch = band_chan

                    ssid_len = min(32, int(entry.dot11Ssid.uSSIDLength))
                    ssid_bytes = bytes(entry.dot11Ssid.ucSSID[:ssid_len])
                    ssid, hidden = _decode_ssid_bytes(ssid_bytes)

                    bssid_raw = ":".join(f"{b:02X}" for b in entry.dot11Bssid)
                    bssid = normalize_mac(bssid_raw)

                    ie_bytes = b""
                    ie_offset = int(entry.ulIeOffset)
                    ie_size = int(entry.ulIeSize)
                    if ie_size > 0 and (entry_addr - base_addr) + ie_offset + ie_size <= total_size:
                        ie_bytes = string_at(entry_addr + ie_offset, ie_size)

                    parsed_ie = parse_80211_ies(
                        ie_bytes,
                        band=band,
                        primary_channel=primary_ch,
                        phy_type=int(entry.dot11BssPhyType),
                        capability_info=int(entry.usCapabilityInformation),
                    )
                    if hidden and parsed_ie.ssid_override:
                        ssid = parsed_ie.ssid_override
                        hidden = False

                    rssi_dbm = int(entry.lRssi)
                    signal_pct = int(entry.uLinkQuality)
                    if signal_pct <= 0 or signal_pct > 100:
                        signal_pct = rssi_to_signal_percent(rssi_dbm)

                    ap = WifiAccessPoint(
                        ssid=ssid,
                        hidden=hidden,
                        bssid=bssid,
                        vendor=lookup_oui_vendor(bssid),
                        band=band,
                        frequency_mhz=freq_mhz,
                        channel=primary_ch,
                        center_channel=parsed_ie.center_channel,
                        channel_width_mhz=parsed_ie.channel_width_mhz,
                        rssi_dbm=rssi_dbm,
                        signal_percent=signal_pct,
                        standard=parsed_ie.standard,
                        security=parsed_ie.security,
                        channel_utilization_pct=parsed_ie.channel_utilization_pct,
                        is_dfs=(band == "5GHz" and is_dfs_channel(primary_ch)),
                    )
                    existing = aps_by_bssid.get(bssid)
                    if existing is None or ap.rssi_dbm > existing.rssi_dbm:
                        aps_by_bssid[bssid] = ap
            finally:
                dll.WlanFreeMemory(bss_list_ptr)

        return (list(aps_by_bssid.values()), iface_name)
    finally:
        if iface_list_ptr:
            dll.WlanFreeMemory(iface_list_ptr)
        if client_handle:
            dll.WlanCloseHandle(client_handle, None)


# ---------------------------------------------------------------------------
# Graceful netsh fallback parser
# ---------------------------------------------------------------------------

_NETSH_IFACE_RE = re.compile(r"^Interface name\s*:\s*(.+)$", re.IGNORECASE)
_NETSH_SSID_RE = re.compile(r"^SSID\s+\d+\s*:\s*(.*)$", re.IGNORECASE)
_NETSH_BSSID_RE = re.compile(r"^BSSID\s+\d+\s*:\s*([0-9A-Fa-f:-]{17})\s*$", re.IGNORECASE)
_NETSH_KV_RE = re.compile(r"^([^:]+?)\s*:\s*(.*)$")

_LOCATION_DENIED_MARKERS = (
    "location permission",
    "location service",
    "requires location",
    "access is denied",
    "privacy & security",
    "izin lokasi",
)


def _map_radio_type_to_standard(radio_type: str) -> str:
    low = radio_type.lower()
    if "802.11be" in low:
        return "Wi-Fi 7"
    if "802.11ax" in low:
        return "Wi-Fi 6"
    if "802.11ac" in low:
        return "Wi-Fi 5"
    if "802.11n" in low:
        return "Wi-Fi 4"
    return radio_type.strip() or "802.11a/b/g"


def parse_netsh_bssid_output(raw_text: str) -> tuple[list[WifiAccessPoint], str | None]:
    """Parse `netsh wlan show networks mode=bssid` output into WifiAccessPoint records."""
    lowered = raw_text.lower()
    if any(marker in lowered for marker in _LOCATION_DENIED_MARKERS):
        _raise_location_required()

    iface_name: str | None = None
    current_ssid: str = "(Hidden)"
    current_hidden: bool = True
    current_security: str = "Open"
    current_bssid: dict[str, Any] | None = None
    aps: list[WifiAccessPoint] = []

    def _flush_bssid() -> None:
        nonlocal current_bssid
        if not current_bssid:
            return
        bssid = current_bssid["bssid"]
        channel = current_bssid.get("channel")
        band_raw = str(current_bssid.get("band") or "").lower()
        if channel is None:
            current_bssid = None
            return
        if "5" in band_raw or channel >= 36:
            band: Literal["2.4GHz", "5GHz"] = "5GHz"
        else:
            band = "2.4GHz"
        signal_pct = int(current_bssid.get("signal_pct", 0))
        rssi_dbm = signal_percent_to_rssi(signal_pct)
        aps.append(
            WifiAccessPoint(
                ssid=current_ssid,
                hidden=current_hidden,
                bssid=bssid,
                vendor=lookup_oui_vendor(bssid),
                band=band,
                frequency_mhz=channel_to_frequency(band, channel),
                channel=channel,
                center_channel=channel,
                channel_width_mhz=20,
                rssi_dbm=rssi_dbm,
                signal_percent=signal_pct,
                standard=_map_radio_type_to_standard(str(current_bssid.get("radio_type", ""))),
                security=current_security,
                channel_utilization_pct=current_bssid.get("util_pct"),
                is_dfs=(band == "5GHz" and is_dfs_channel(channel)),
            )
        )
        current_bssid = None

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        iface_m = _NETSH_IFACE_RE.match(line)
        if iface_m:
            iface_name = iface_m.group(1).strip() or iface_name
            continue

        ssid_m = _NETSH_SSID_RE.match(line)
        if ssid_m:
            _flush_bssid()
            ssid_val = ssid_m.group(1).strip()
            if not ssid_val:
                current_ssid = "(Hidden)"
                current_hidden = True
            else:
                current_ssid = ssid_val
                current_hidden = False
            current_security = "Open"
            continue

        bssid_m = _NETSH_BSSID_RE.match(line)
        if bssid_m:
            _flush_bssid()
            current_bssid = {"bssid": normalize_mac(bssid_m.group(1))}
            continue

        kv_m = _NETSH_KV_RE.match(line)
        if not kv_m:
            continue
        key = kv_m.group(1).strip().lower()
        val = kv_m.group(2).strip()

        if current_bssid is None:
            if key == "authentication":
                current_security = val or "Open"
            continue

        if key == "signal":
            m = _CH_NUM_RE.search(val)
            if m:
                current_bssid["signal_pct"] = int(m.group(1))
        elif key == "radio type":
            current_bssid["radio_type"] = val
        elif key == "band":
            current_bssid["band"] = val
        elif key == "channel":
            m = _CH_NUM_RE.search(val)
            if m:
                current_bssid["channel"] = int(m.group(1))
        elif key == "channel utilization":
            m = re.search(r"(\d+(?:\.\d+)?)", val)
            if m:
                current_bssid["util_pct"] = round(float(m.group(1)), 1)

    _flush_bssid()
    return (aps, iface_name)


def scan_windows_netsh() -> tuple[list[WifiAccessPoint], str | None]:
    """Run `netsh wlan show networks mode=bssid` fallback scanner."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 10,
        "check": False,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(["netsh", "wlan", "show", "networks", "mode=bssid"], **kwargs)
    except OSError as exc:
        raise ZteHubError(
            code=ErrorCode.WIFI_SCAN_UNAVAILABLE,
            message=f"Unable to run netsh Wi-Fi scan: {exc}",
            status_code=503,
        ) from exc

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    aps, iface_name = parse_netsh_bssid_output(combined)
    if proc.returncode != 0 and not aps:
        raise ZteHubError(
            code=ErrorCode.WIFI_SCAN_UNAVAILABLE,
            message=combined.strip() or f"netsh failed with exit code {proc.returncode}",
            status_code=503,
        )
    return (aps, iface_name)


# ---------------------------------------------------------------------------
# Ownership tagging (own routers vs neighbor APs)
# ---------------------------------------------------------------------------


def _mac_prefix5(mac: str) -> str:
    parts = normalize_mac(mac).split(":")
    return ":".join(parts[:5]) if len(parts) >= 5 else mac


def _bssid_labels_path(data_dir: Path | None = None) -> Path:
    return get_data_dir(data_dir) / "wifi_bssid_labels.json"


def load_bssid_labels(data_dir: Path | None = None) -> dict[str, dict[str, str]]:
    """Load persisted manual BSSID classifications (owned_repeater / neighbor)."""
    path = _bssid_labels_path(data_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for k, v in raw.items():
        norm = normalize_mac(str(k))
        if norm and isinstance(v, dict):
            cls = str(v.get("classification") or "").strip()
            if cls in ("owned_repeater", "neighbor"):
                entry: dict[str, str] = {"classification": cls}
                if v.get("label"):
                    entry["label"] = str(v["label"]).strip()
                out[norm] = entry
    return out


def save_bssid_label(
    bssid: str,
    classification: Literal["owned_repeater", "neighbor"],
    *,
    label: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist manual BSSID classification under data/wifi_bssid_labels.json."""
    norm = normalize_mac(bssid)
    if len(norm) != 17:
        raise ZteHubError(
            code=ErrorCode.CONFIRMATION_REQUIRED,
            message=f"Invalid BSSID MAC address: '{bssid}'.",
            status_code=400,
        )
    labels = load_bssid_labels(data_dir)
    entry: dict[str, str] = {"classification": classification}
    if label and label.strip():
        entry["label"] = label.strip()
    labels[norm] = entry
    path = _bssid_labels_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(labels, indent=2, sort_keys=True), encoding="utf-8")
    return {"bssid": norm, **entry}


def _mac_bytes(mac: str) -> list[int] | None:
    parts = normalize_mac(mac).split(":")
    if len(parts) != 6:
        return None
    try:
        return [int(p, 16) for p in parts]
    except ValueError:
        return None


def _is_likely_repeater_mac_pair(client_mac: str, ap_bssid: str) -> bool:
    """Detect dual-interface repeater MAC pairs sharing OUI / lower octets."""
    c = _mac_bytes(client_mac)
    b = _mac_bytes(ap_bssid)
    if not c or not b:
        return False
    if c == b:
        return True
    # Locally-administered bit flipped on byte 0 with identical lower 5 octets
    if (c[0] & 0xFC) == (b[0] & 0xFC) and c[1:] == b[1:]:
        return True
    # Same OUI (bytes 0..2) and adjacent NIC bytes (bytes 3..4 match and byte 5 within +-8)
    if c[:3] == b[:3] and c[3:5] == b[3:5] and abs(c[5] - b[5]) <= 8:
        return True
    return False


_REPEATER_NAME_KEYWORDS = ("repeater", "extender", "booster", "mesh", "rangeext")


def _has_repeater_name(dev: ConnectedDevice) -> bool:
    hay = f"{dev.hostname} {dev.nickname or ''} {' '.join(dev.tags)}".lower()
    return any(kw in hay for kw in _REPEATER_NAME_KEYWORDS)


def resolve_router_active_channel(
    router_id: str,
    band: Literal["2.4GHz", "5GHz"],
    radio: WifiRadio | None,
    access_points: list[WifiAccessPoint] | None = None,
) -> tuple[int | None, Literal[20, 40, 80, 160]]:
    """Resolve a router radio's actual RF channel & width, preferring observed owned BSSIDs when Auto."""
    cfg_ch = extract_channel_number(radio.channel) if radio else None
    cfg_width = clamp_channel_width(radio.channel_width_mhz if radio else (20 if band == "2.4GHz" else 80))
    is_auto = bool(radio and "auto" in radio.channel.lower())

    if access_points:
        owned_aps = [
            ap for ap in access_points if ap.ownership == router_id and ap.band == band
        ]
        if owned_aps:
            strongest = max(owned_aps, key=lambda ap: ap.rssi_dbm)
            if is_auto or cfg_ch is None or strongest.channel != cfg_ch:
                return (strongest.channel, strongest.channel_width_mhz)
    return (cfg_ch, cfg_width)


def tag_ap_ownership(
    access_points: list[WifiAccessPoint],
    *,
    router_configs: list[RouterConfigItem],
    wifi_by_router: dict[str, WifiConfig],
    router_macs_by_id: dict[str, list[str]],
    connected_devices: list[ConnectedDevice] | None = None,
    bssid_labels: dict[str, dict[str, str]] | None = None,
) -> list[WifiAccessPoint]:
    """Tag each scanned BSSID as owned ('router-1'/'router-2'), 'owned_repeater', or 'neighbor'."""
    cfg_by_id = {c.id: c for c in router_configs}
    exact_mac_owner: dict[str, str] = {}
    prefix5_owner: dict[str, str] = {}
    for rid, macs in router_macs_by_id.items():
        for raw in macs:
            norm = normalize_mac(raw)
            if len(norm) == 17:
                exact_mac_owner[norm] = rid
                prefix5_owner[_mac_prefix5(norm)] = rid

    # Map (band, ssid_casefold) -> list of (router_id, active_channel)
    ssid_candidates: dict[tuple[str, str], list[tuple[str, int | None]]] = {}
    for rid, wifi in wifi_by_router.items():
        radio_ch_by_band = {
            radio.band: extract_channel_number(radio.channel)
            for radio in wifi.radios
            if radio.enabled
        }
        for s in wifi.ssids:
            if not s.enabled or not s.ssid.strip():
                continue
            key = (s.band, s.ssid.strip().casefold())
            ssid_candidates.setdefault(key, []).append((rid, radio_ch_by_band.get(s.band)))

    preliminary: list[WifiAccessPoint] = []
    for ap in access_points:
        owner_id: str | None = exact_mac_owner.get(ap.bssid)
        if owner_id is None:
            pref_rid = prefix5_owner.get(_mac_prefix5(ap.bssid))
            if pref_rid is not None:
                wifi_cfg = wifi_by_router.get(pref_rid)
                if wifi_cfg and (
                    ap.hidden
                    or any(
                        s.enabled and s.band == ap.band and s.ssid.strip().casefold() == ap.ssid.casefold()
                        for s in wifi_cfg.ssids
                    )
                ):
                    owner_id = pref_rid

        if owner_id is None and not ap.hidden:
            cands = ssid_candidates.get((ap.band, ap.ssid.strip().casefold()), [])
            if len(cands) == 1:
                owner_id = cands[0][0]
            elif len(cands) > 1:
                ch_match = [rid for rid, ch in cands if ch == ap.channel]
                if len(ch_match) == 1:
                    owner_id = ch_match[0]
                elif ap.vendor == "ZTE":
                    owner_id = cands[0][0]

        if owner_id and owner_id in cfg_by_id:
            cfg = cfg_by_id[owner_id]
            preliminary.append(
                ap.model_copy(
                    update={
                        "ownership": owner_id,
                        "owner_router_name": cfg.name,
                        "owner_role": cfg.role,
                    }
                )
            )
        else:
            preliminary.append(
                ap.model_copy(
                    update={
                        "ownership": "neighbor",
                        "owner_router_name": None,
                        "owner_role": None,
                    }
                )
            )

    # Resolve active RF channel per (router_id, band) for repeater matching
    router_rf_ch: dict[tuple[str, str], int] = {}
    for rid, wifi in wifi_by_router.items():
        for radio in wifi.radios:
            if not radio.enabled:
                continue
            rf_ch, _ = resolve_router_active_channel(rid, radio.band, radio, preliminary)
            if rf_ch is not None:
                router_rf_ch[(rid, radio.band)] = rf_ch

    active_wifi_clients = [
        d
        for d in (connected_devices or [])
        if d.active and d.device_role != "router_uplink" and d.connection_type in ("wifi_24", "wifi_5")
    ]
    labels_map = bssid_labels or {}

    tagged: list[WifiAccessPoint] = []
    for ap in preliminary:
        if ap.ownership != "neighbor":
            tagged.append(ap)
            continue

        manual = labels_map.get(ap.bssid)
        if manual is not None:
            if manual["classification"] == "owned_repeater":
                tagged.append(
                    ap.model_copy(
                        update={
                            "ownership": "owned_repeater",
                            "owner_router_name": manual.get("label") or "Owned Repeater",
                            "owner_role": None,
                        }
                    )
                )
            else:
                tagged.append(ap)
            continue

        matched_repeater_label: str | None = None
        for dev in active_wifi_clients:
            dev_band = "5GHz" if dev.connection_type == "wifi_5" else "2.4GHz"
            if dev_band != ap.band:
                continue
            parent_ch = router_rf_ch.get((dev.router_id, ap.band))
            same_channel = parent_ch is None or parent_ch == ap.channel
            if not same_channel:
                continue
            same_oui = normalize_mac(dev.mac)[:8] == ap.bssid[:8]
            if _is_likely_repeater_mac_pair(dev.mac, ap.bssid) or (_has_repeater_name(dev) and same_oui):
                dev_label = dev.nickname or dev.hostname or dev.vendor or "Extender"
                matched_repeater_label = f"Repeater ({dev_label})"
                break

        if matched_repeater_label is not None:
            tagged.append(
                ap.model_copy(
                    update={
                        "ownership": "owned_repeater",
                        "owner_router_name": matched_repeater_label,
                        "owner_role": None,
                    }
                )
            )
        else:
            tagged.append(ap)

    def _sort_key(item: WifiAccessPoint) -> tuple[int, int, str, int, str]:
        rank = 0 if item.ownership not in ("neighbor", "owned_repeater") else (1 if item.ownership == "owned_repeater" else 2)
        return (rank, -item.rssi_dbm, item.band, item.channel, item.bssid)

    tagged.sort(key=_sort_key)
    return tagged


# ---------------------------------------------------------------------------
# Synthetic Mock Mode fixture generator
# ---------------------------------------------------------------------------

_MOCK_NEIGHBORS: tuple[dict[str, Any], ...] = (
    {
        "ssid": "NeighborNet_6G40",
        "bssid": "00:1D:0F:88:10:01",
        "band": "2.4GHz",
        "channel": 6,
        "width": 40,
        "center": 8,
        "rssi": -58,
        "std": "Wi-Fi 4",
        "sec": "WPA2-PSK",
        "util": 54.0,
    },
    {
        "ssid": "NeighborNet_Cafe",
        "bssid": "00:18:82:44:20:02",
        "band": "2.4GHz",
        "channel": 6,
        "width": 20,
        "center": 6,
        "rssi": -66,
        "std": "Wi-Fi 6",
        "sec": "WPA2/WPA3-PSK",
        "util": 41.2,
    },
    {
        "ssid": "NeighborMesh_West",
        "bssid": "0C:9D:92:11:30:03",
        "band": "2.4GHz",
        "channel": 3,
        "width": 20,
        "center": 3,
        "rssi": -76,
        "std": "Wi-Fi 4",
        "sec": "WPA2-PSK",
        "util": 22.0,
    },
    {
        "ssid": "",
        "bssid": "04:18:D6:55:40:04",
        "band": "2.4GHz",
        "channel": 11,
        "width": 20,
        "center": 11,
        "rssi": -83,
        "std": "Wi-Fi 4",
        "sec": "WPA2-PSK",
        "util": 12.5,
    },
    {
        "ssid": "NeighborNet_5G_A",
        "bssid": "04:CF:8C:77:50:05",
        "band": "5GHz",
        "channel": 36,
        "width": 80,
        "center": 42,
        "rssi": -62,
        "std": "Wi-Fi 6",
        "sec": "WPA2/WPA3-PSK",
        "util": 38.4,
    },
    {
        "ssid": "NeighborNet_5G_DFS",
        "bssid": "00:1A:11:22:60:06",
        "band": "5GHz",
        "channel": 52,
        "width": 80,
        "center": 58,
        "rssi": -74,
        "std": "Wi-Fi 5",
        "sec": "WPA2-PSK",
        "util": 18.0,
    },
    {
        "ssid": "NeighborNet_5G_Upper",
        "bssid": "00:1D:0F:88:70:07",
        "band": "5GHz",
        "channel": 157,
        "width": 40,
        "center": 159,
        "rssi": -79,
        "std": "Wi-Fi 5",
        "sec": "WPA2-PSK",
        "util": 14.0,
    },
)


def _format_standard_label(raw_std: str) -> str:
    low = raw_std.lower()
    if "be" in low or "7" in low:
        return "Wi-Fi 7"
    if "ax" in low or "6" in low:
        return "Wi-Fi 6"
    if "ac" in low or "5" in low:
        return "Wi-Fi 5"
    if "n" in low or "4" in low:
        return "Wi-Fi 4"
    return raw_std or "Wi-Fi 5"


def build_mock_wifi_scan(
    *,
    router_configs: list[RouterConfigItem],
    wifi_by_router: dict[str, WifiConfig],
    jitter_step: int = 0,
) -> list[WifiAccessPoint]:
    """Build deterministic realistic multi-AP 2.4 GHz & 5 GHz scan fixtures."""
    aps: list[WifiAccessPoint] = []
    jitter_cycle = (0, 1, -1, 2, -2)[jitter_step % 5]

    for idx, cfg in enumerate(router_configs):
        if not cfg.enabled:
            continue
        wifi = wifi_by_router.get(cfg.id)
        if wifi is None:
            continue
        base_rssi = -44 if cfg.role == "primary_ont" else -53
        node_byte = 0xA1 + idx
        radio_by_band = {r.band: r for r in wifi.radios if r.enabled}
        for ssid_item in wifi.ssids:
            if not ssid_item.enabled:
                continue
            radio = radio_by_band.get(ssid_item.band)
            if radio is None:
                continue
            ch = extract_channel_number(radio.channel)
            if ch is None:
                ch = 6 if ssid_item.band == "2.4GHz" else 36
            width = clamp_channel_width(radio.channel_width_mhz)
            center = derive_center_channel(ssid_item.band, ch, width)
            bssid = f"00:19:C6:{node_byte:02X}:{ssid_item.index:02X}:{1 if ssid_item.band == '2.4GHz' else 5:02X}"
            rssi = max(-95, min(-30, base_rssi + (jitter_cycle if jitter_step else 0)))
            aps.append(
                WifiAccessPoint(
                    ssid="(Hidden)" if ssid_item.hidden else ssid_item.ssid,
                    hidden=ssid_item.hidden,
                    bssid=bssid,
                    vendor="ZTE",
                    band=ssid_item.band,
                    frequency_mhz=channel_to_frequency(ssid_item.band, ch),
                    channel=ch,
                    center_channel=center,
                    channel_width_mhz=width,
                    rssi_dbm=rssi,
                    signal_percent=rssi_to_signal_percent(rssi),
                    standard=_format_standard_label(radio.standard),
                    security=ssid_item.security_mode,
                    channel_utilization_pct=24.0 if ssid_item.band == "2.4GHz" else 11.5,
                    ownership=cfg.id,
                    owner_router_name=cfg.name,
                    owner_role=cfg.role,
                    is_dfs=(ssid_item.band == "5GHz" and is_dfs_channel(ch)),
                )
            )

    for n_idx, item in enumerate(_MOCK_NEIGHBORS):
        band: Literal["2.4GHz", "5GHz"] = item["band"]
        ch = int(item["channel"])
        width = clamp_channel_width(int(item["width"]))
        center = int(item["center"])
        raw_ssid = str(item["ssid"])
        hidden = not bool(raw_ssid)
        delta = ((jitter_step + n_idx) % 3 - 1) if jitter_step else 0
        rssi = max(-96, min(-35, int(item["rssi"]) + delta))
        bssid = normalize_mac(str(item["bssid"]))
        aps.append(
            WifiAccessPoint(
                ssid="(Hidden)" if hidden else raw_ssid,
                hidden=hidden,
                bssid=bssid,
                vendor=lookup_oui_vendor(bssid),
                band=band,
                frequency_mhz=channel_to_frequency(band, ch),
                channel=ch,
                center_channel=center,
                channel_width_mhz=width,
                rssi_dbm=rssi,
                signal_percent=rssi_to_signal_percent(rssi),
                standard=str(item["std"]),
                security=str(item["sec"]),
                channel_utilization_pct=item.get("util"),
                ownership="neighbor",
                is_dfs=(band == "5GHz" and is_dfs_channel(ch)),
            )
        )

    aps.sort(key=lambda a: (a.ownership == "neighbor", -a.rssi_dbm, a.band, a.channel, a.bssid))
    return aps


# ---------------------------------------------------------------------------
# Channel Scoring & Best-Pair Recommendation Engine
# ---------------------------------------------------------------------------


def score_to_stars(score: int) -> int:
    """Map 0..100 channel score to a 1..5 star rating."""
    if score >= 85:
        return 5
    if score >= 68:
        return 4
    if score >= 50:
        return 3
    if score >= 30:
        return 2
    return 1


def _rssi_interference_weight(rssi_dbm: int) -> float:
    """Convert neighbor RSSI (-100..-30) to non-linear interference penalty."""
    norm = max(0.0, min(1.0, (rssi_dbm + 100.0) / 70.0))
    return (norm ** 1.35) * 44.0


def _score_24ghz_channel(channel: int, neighbors: list[WifiAccessPoint], owned_ids: list[str]) -> ChannelScore:
    cand_span = channel_span_mhz("2.4GHz", channel, 20)
    penalty = 0.0 if channel in PREFERRED_24GHZ_CHANNELS else 12.0
    co_count = 0
    overlap_count = 0
    strongest: int | None = None

    for ap in neighbors:
        ap_span = channel_span_mhz("2.4GHz", ap.center_channel, ap.channel_width_mhz)
        overlap_mhz = spans_overlap_mhz(cand_span, ap_span)
        if overlap_mhz <= 0:
            continue
        overlap_count += 1
        if ap.channel == channel or (ap.channel_width_mhz >= 40 and abs(ap.center_channel - channel) <= 2):
            co_count += 1
        if strongest is None or ap.rssi_dbm > strongest:
            strongest = ap.rssi_dbm
        overlap_ratio = min(1.0, overlap_mhz / 20.0)
        util_factor = 1.0 + ((ap.channel_utilization_pct or 20.0) / 200.0)
        penalty += _rssi_interference_weight(ap.rssi_dbm) * overlap_ratio * util_factor

    score = max(0, min(100, round(100.0 - penalty)))
    return ChannelScore(
        band="2.4GHz",
        channel=channel,
        frequency_mhz=channel_to_frequency("2.4GHz", channel),
        score=score,
        stars=score_to_stars(score),
        is_dfs=False,
        unii_band="ISM 2.4 GHz",
        preferred=(channel in PREFERRED_24GHZ_CHANNELS),
        co_channel_aps=co_count,
        overlapping_aps=overlap_count,
        strongest_neighbor_dbm=strongest,
        owned_router_ids=owned_ids,
    )


def _score_5ghz_channel(
    channel: int,
    neighbors: list[WifiAccessPoint],
    owned_ids: list[str],
    eval_width_mhz: Literal[20, 40, 80, 160] = 80,
) -> ChannelScore:
    cand_center = derive_center_channel("5GHz", channel, eval_width_mhz)
    cand_span = channel_span_mhz("5GHz", cand_center, eval_width_mhz)
    penalty = 0.0
    co_count = 0
    overlap_count = 0
    strongest: int | None = None

    for ap in neighbors:
        ap_span = channel_span_mhz("5GHz", ap.center_channel, ap.channel_width_mhz)
        overlap_mhz = spans_overlap_mhz(cand_span, ap_span)
        if overlap_mhz <= 0:
            continue
        overlap_count += 1
        if ap.channel == channel or ap.center_channel == cand_center:
            co_count += 1
        if strongest is None or ap.rssi_dbm > strongest:
            strongest = ap.rssi_dbm
        overlap_ratio = min(1.0, overlap_mhz / float(min(eval_width_mhz, ap.channel_width_mhz)))
        util_factor = 1.0 + ((ap.channel_utilization_pct or 15.0) / 250.0)
        penalty += _rssi_interference_weight(ap.rssi_dbm) * overlap_ratio * util_factor

    score = max(0, min(100, round(100.0 - penalty)))
    return ChannelScore(
        band="5GHz",
        channel=channel,
        frequency_mhz=channel_to_frequency("5GHz", channel),
        score=score,
        stars=score_to_stars(score),
        is_dfs=is_dfs_channel(channel),
        unii_band=get_5ghz_unii_band(channel),
        preferred=(channel in _PRIMARY_5GHZ_PREFERRED and not is_dfs_channel(channel)),
        co_channel_aps=co_count,
        overlapping_aps=overlap_count,
        strongest_neighbor_dbm=strongest,
        owned_router_ids=owned_ids,
    )


def _ordered_routers(
    router_configs: list[RouterConfigItem],
    wifi_by_router: dict[str, WifiConfig],
) -> list[RouterConfigItem]:
    enabled = [c for c in router_configs if c.enabled and c.id in wifi_by_router]
    enabled.sort(key=lambda c: (0 if c.role == "primary_ont" else 1, c.id))
    return enabled


def _build_assignment(
    *,
    cfg: RouterConfigItem,
    wifi: WifiConfig,
    band: Literal["2.4GHz", "5GHz"],
    recommended_channel: int,
    recommended_width_mhz: Literal[20, 40, 80, 160],
    score_item: ChannelScore,
    reason: str,
    actual_channel: int | None = None,
    actual_width_mhz: int | None = None,
) -> RouterChannelAssignment:
    radio = next((r for r in wifi.radios if r.band == band), None)
    current_ch = radio.channel if radio else None
    current_ch_num = actual_channel if actual_channel is not None else extract_channel_number(current_ch)
    current_width = clamp_channel_width(
        actual_width_mhz if actual_width_mhz is not None else (radio.channel_width_mhz if radio else recommended_width_mhz)
    )

    changed = (current_ch_num != recommended_channel) or (current_width != recommended_width_mhz)
    patch_payload: dict[str, Any] = {
        "band": band,
        "channel": str(recommended_channel),
        "dry_run": True,
        "confirm": False,
    }
    if recommended_width_mhz != current_width or (band == "5GHz" and recommended_width_mhz == 40):
        patch_payload["channel_width_mhz"] = recommended_width_mhz

    mcp_payload = {"router_id": cfg.id, **patch_payload}
    fix = SuggestedFix(
        label=f"Set {cfg.name} ({cfg.model}) {band} to Ch {recommended_channel}",
        method="PATCH",
        endpoint=f"/api/v1/routers/{cfg.id}/wifi",
        router_id=cfg.id,
        module="wifi",
        payload=patch_payload,
    )
    return RouterChannelAssignment(
        router_id=cfg.id,
        router_name=cfg.name,
        model=cfg.model,
        role=cfg.role,
        band=band,
        current_channel=str(actual_channel) if (actual_channel is not None and current_ch and "auto" in current_ch.lower() and extract_channel_number(current_ch) != actual_channel) else current_ch,
        recommended_channel=recommended_channel,
        recommended_width_mhz=recommended_width_mhz,
        score=score_item.score,
        stars=score_item.stars,
        is_dfs=score_item.is_dfs,
        changed=changed,
        reason=reason,
        suggested_fix=fix,
        mcp_payload=mcp_payload,
    )


def _allowed_channels_for_radio(
    radio: WifiRadio | None,
    *,
    band: Literal["2.4GHz", "5GHz"],
    allow_dfs: bool,
) -> list[int]:
    if band == "2.4GHz":
        if radio and radio.allowed_channels:
            allowed = [c for c in radio.allowed_channels if 1 <= c <= 13]
            if allowed:
                return allowed
        return list(CHANNELS_24GHZ)

    if radio and radio.allowed_channels:
        base = [c for c in radio.allowed_channels if c in CHANNELS_5GHZ]
    else:
        base = list(CHANNELS_5GHZ)
    if not allow_dfs:
        filtered = [c for c in base if not is_dfs_channel(c)]
        if filtered:
            return filtered
    return base or [c for c in CHANNELS_5GHZ if allow_dfs or not is_dfs_channel(c)]


def score_and_recommend_channels(
    *,
    access_points: list[WifiAccessPoint],
    router_configs: list[RouterConfigItem],
    wifi_by_router: dict[str, WifiConfig],
    allow_dfs: bool = False,
    scanner_backend: Literal["wlanapi", "netsh", "mock"] = "mock",
) -> WifiChannelRecommendationsResponse:
    """Score 2.4 GHz & 5 GHz channels and recommend non-overlapping pairs for router-1 & router-2."""
    # Exclude both own routers and owned_repeater APs from external neighbor penalties
    neighbors_24 = [ap for ap in access_points if ap.band == "2.4GHz" and ap.ownership == "neighbor"]
    neighbors_5 = [ap for ap in access_points if ap.band == "5GHz" and ap.ownership == "neighbor"]

    owned_24_map: dict[int, list[str]] = {}
    owned_5_map: dict[int, list[str]] = {}
    resolved_rf: dict[tuple[str, str], tuple[int | None, Literal[20, 40, 80, 160]]] = {}

    for rid, wifi in wifi_by_router.items():
        for radio in wifi.radios:
            if not radio.enabled:
                continue
            ch_num, eff_w = resolve_router_active_channel(rid, radio.band, radio, access_points)
            resolved_rf[(rid, radio.band)] = (ch_num, eff_w)
            if ch_num is None:
                continue
            target_map = owned_24_map if radio.band == "2.4GHz" else owned_5_map
            target_map.setdefault(ch_num, [])
            if rid not in target_map[ch_num]:
                target_map[ch_num].append(rid)

    scores_24 = [
        _score_24ghz_channel(ch, neighbors_24, owned_24_map.get(ch, []))
        for ch in CHANNELS_24GHZ
    ]
    scores_5 = [
        _score_5ghz_channel(ch, neighbors_5, owned_5_map.get(ch, []), eval_width_mhz=80)
        for ch in CHANNELS_5GHZ
    ]

    score_24_map = {s.channel: s for s in scores_24}
    score_5_map = {s.channel: s for s in scores_5}
    routers = _ordered_routers(router_configs, wifi_by_router)

    # --- Optimal 2.4 GHz Assignment ---
    best_pair_24: list[RouterChannelAssignment] = []
    if len(routers) == 1:
        r0 = routers[0]
        w0 = wifi_by_router[r0.id]
        rad0 = next((r for r in w0.radios if r.band == "2.4GHz"), None)
        cur0, cur_w0 = resolved_rf.get((r0.id, "2.4GHz"), (extract_channel_number(rad0.channel) if rad0 else None, 20))
        allowed0_24 = _allowed_channels_for_radio(rad0, band="2.4GHz", allow_dfs=False)
        orth0 = [c for c in (1, 6, 11) if c in allowed0_24] or allowed0_24
        best_c0 = max(
            orth0,
            key=lambda c: (score_24_map[c].score, 1 if c == cur0 else 0, -c),
        )
        best_pair_24.append(
            _build_assignment(
                cfg=r0,
                wifi=w0,
                band="2.4GHz",
                recommended_channel=best_c0,
                recommended_width_mhz=20,
                score_item=score_24_map[best_c0],
                actual_channel=cur0,
                actual_width_mhz=cur_w0,
                reason=f"Cleanest orthogonal 2.4 GHz channel ({score_24_map[best_c0].score}/100, {score_24_map[best_c0].overlapping_aps} overlapping neighbors).",
            )
        )
    elif len(routers) >= 2:
        r1, r2 = routers[0], routers[1]
        w1, w2 = wifi_by_router[r1.id], wifi_by_router[r2.id]
        rad1 = next((r for r in w1.radios if r.band == "2.4GHz"), None)
        rad2 = next((r for r in w2.radios if r.band == "2.4GHz"), None)
        cur1, cur_w1 = resolved_rf.get((r1.id, "2.4GHz"), (extract_channel_number(rad1.channel) if rad1 else None, 20))
        cur2, cur_w2 = resolved_rf.get((r2.id, "2.4GHz"), (extract_channel_number(rad2.channel) if rad2 else None, 20))
        cands1 = [c for c in (1, 6, 11) if c in _allowed_channels_for_radio(rad1, band="2.4GHz", allow_dfs=False)] or [1, 6, 11]
        cands2 = [c for c in (1, 6, 11) if c in _allowed_channels_for_radio(rad2, band="2.4GHz", allow_dfs=False)] or [1, 6, 11]

        cand_24_pairs: list[tuple[tuple[int, int, int, int], int, int]] = []
        for c1 in cands1:
            for c2 in cands2:
                if abs(c1 - c2) < 5:
                    continue
                s1 = score_24_map[c1].score
                s2 = score_24_map[c2].score
                keep_bonus = (1 if c1 == cur1 else 0) + (1 if c2 == cur2 else 0)
                key = (s1 + s2, min(s1, s2), keep_bonus, 1 if c1 < c2 else 0)
                cand_24_pairs.append((key, c1, c2))
        _, rec1, rec2 = max(cand_24_pairs, key=lambda x: x[0])
        best_pair_24.append(
            _build_assignment(
                cfg=r1,
                wifi=w1,
                band="2.4GHz",
                recommended_channel=rec1,
                recommended_width_mhz=20,
                score_item=score_24_map[rec1],
                actual_channel=cur1,
                actual_width_mhz=cur_w1,
                reason=f"Non-overlapping 2.4 GHz pair Ch {rec1} + Ch {rec2} ({score_24_map[rec1].score}/100, {score_24_map[rec1].overlapping_aps} overlapping neighbors).",
            )
        )
        best_pair_24.append(
            _build_assignment(
                cfg=r2,
                wifi=w2,
                band="2.4GHz",
                recommended_channel=rec2,
                recommended_width_mhz=20,
                score_item=score_24_map[rec2],
                actual_channel=cur2,
                actual_width_mhz=cur_w2,
                reason=f"Separated from {r1.name} Ch {rec1} at 20 MHz ({score_24_map[rec2].score}/100, {score_24_map[rec2].overlapping_aps} overlapping neighbors).",
            )
        )

    # --- Optimal 5 GHz Assignment (region-aware & MHz-disjoint) ---
    best_pair_5: list[RouterChannelAssignment] = []

    def _effective_5g_width(radio: WifiRadio | None) -> Literal[20, 40, 80, 160]:
        cur_w = clamp_channel_width(radio.channel_width_mhz if radio else 80)
        if not allow_dfs and cur_w == 160:
            return 80
        return cur_w

    if len(routers) == 1:
        r0 = routers[0]
        w0 = wifi_by_router[r0.id]
        rad0 = next((r for r in w0.radios if r.band == "5GHz"), None)
        cur0, cur_w0 = resolved_rf.get((r0.id, "5GHz"), (extract_channel_number(rad0.channel) if rad0 else None, 80))
        w0_mhz = _effective_5g_width(rad0)
        eligible0 = _allowed_channels_for_radio(rad0, band="5GHz", allow_dfs=allow_dfs)
        score_map_0 = {
            c: _score_5ghz_channel(c, neighbors_5, owned_5_map.get(c, []), eval_width_mhz=w0_mhz)
            for c in eligible0
        }
        best_c0 = max(
            eligible0,
            key=lambda c: (
                score_map_0[c].score,
                1 if c in _PRIMARY_5GHZ_PREFERRED else 0,
                1 if c == cur0 else 0,
                -c,
            ),
        )
        best_pair_5.append(
            _build_assignment(
                cfg=r0,
                wifi=w0,
                band="5GHz",
                recommended_channel=best_c0,
                recommended_width_mhz=w0_mhz,
                score_item=score_map_0[best_c0],
                actual_channel=cur0,
                actual_width_mhz=cur_w0,
                reason=f"Cleanest {get_5ghz_unii_band(best_c0)} channel ({score_map_0[best_c0].score}/100).",
            )
        )
    elif len(routers) >= 2:
        r1, r2 = routers[0], routers[1]
        w1, w2 = wifi_by_router[r1.id], wifi_by_router[r2.id]
        rad1 = next((r for r in w1.radios if r.band == "5GHz"), None)
        rad2 = next((r for r in w2.radios if r.band == "5GHz"), None)
        cur1, cur_w1 = resolved_rf.get((r1.id, "5GHz"), (extract_channel_number(rad1.channel) if rad1 else None, 80))
        cur2, cur_w2 = resolved_rf.get((r2.id, "5GHz"), (extract_channel_number(rad2.channel) if rad2 else None, 80))

        eligible1 = _allowed_channels_for_radio(rad1, band="5GHz", allow_dfs=allow_dfs)
        eligible2 = _allowed_channels_for_radio(rad2, band="5GHz", allow_dfs=allow_dfs)
        w1_pref = _effective_5g_width(rad1)
        w2_pref = _effective_5g_width(rad2)

        raw_width_pairs: list[tuple[Literal[20, 40, 80, 160], Literal[20, 40, 80, 160]]] = [
            (w1_pref, w2_pref),
            (80, 80),
            (40, 40),
            (20, 20),
        ]
        width_pairs: list[tuple[Literal[20, 40, 80, 160], Literal[20, 40, 80, 160]]] = []
        sup1 = set(rad1.supported_widths_mhz) if (rad1 and rad1.supported_widths_mhz) else {20, 40, 80, 160}
        sup2 = set(rad2.supported_widths_mhz) if (rad2 and rad2.supported_widths_mhz) else {20, 40, 80, 160}
        for wp in raw_width_pairs:
            if wp not in width_pairs and wp[0] in sup1 and wp[1] in sup2:
                width_pairs.append(wp)
        if not width_pairs:
            width_pairs = [(40, 40), (20, 20)]

        chosen_w1: Literal[20, 40, 80, 160] = w1_pref
        chosen_w2: Literal[20, 40, 80, 160] = w2_pref
        rec1: int | None = None
        rec2: int | None = None
        chosen_s1: ChannelScore | None = None
        chosen_s2: ChannelScore | None = None

        for try_w1, try_w2 in width_pairs:
            smap1 = {
                c: _score_5ghz_channel(c, neighbors_5, owned_5_map.get(c, []), eval_width_mhz=try_w1)
                for c in eligible1
            }
            smap2 = {
                c: _score_5ghz_channel(c, neighbors_5, owned_5_map.get(c, []), eval_width_mhz=try_w2)
                for c in eligible2
            }
            cand_5_pairs: list[tuple[tuple[int, int, int, int, int, int], int, int]] = []
            for c1 in eligible1:
                center1 = derive_center_channel("5GHz", c1, try_w1)
                if not allow_dfs and try_w1 >= 80 and is_dfs_channel(center1):
                    continue
                span1 = channel_span_mhz("5GHz", center1, try_w1)
                for c2 in eligible2:
                    center2 = derive_center_channel("5GHz", c2, try_w2)
                    if not allow_dfs and try_w2 >= 80 and is_dfs_channel(center2):
                        continue
                    span2 = channel_span_mhz("5GHz", center2, try_w2)
                    if spans_overlap_mhz(span1, span2) > 0:
                        continue
                    s1 = smap1[c1].score
                    s2 = smap2[c2].score
                    pref_bonus = (1 if c1 in _PRIMARY_5GHZ_PREFERRED else 0) + (1 if c2 in _PRIMARY_5GHZ_PREFERRED else 0)
                    non_dfs_bonus = (0 if is_dfs_channel(c1) else 1) + (0 if is_dfs_channel(c2) else 1)
                    keep_bonus = (1 if c1 == cur1 else 0) + (1 if c2 == cur2 else 0)
                    key = (s1 + s2, min(s1, s2), pref_bonus, non_dfs_bonus, keep_bonus, 1 if c1 < c2 else 0)
                    cand_5_pairs.append((key, c1, c2))

            if cand_5_pairs:
                _, rec1, rec2 = max(cand_5_pairs, key=lambda x: x[0])
                chosen_w1, chosen_w2 = try_w1, try_w2
                chosen_s1, chosen_s2 = smap1[rec1], smap2[rec2]
                break

        if rec1 is None or rec2 is None or chosen_s1 is None or chosen_s2 is None:
            rec1 = eligible1[0] if eligible1 else 149
            rec2 = eligible2[-1] if eligible2 else 161
            chosen_w1 = 20 if rec1 == rec2 else 40
            chosen_w2 = chosen_w1
            chosen_s1 = score_5_map.get(rec1) or _score_5ghz_channel(rec1, neighbors_5, owned_5_map.get(rec1, []), eval_width_mhz=chosen_w1)
            chosen_s2 = score_5_map.get(rec2) or _score_5ghz_channel(rec2, neighbors_5, owned_5_map.get(rec2, []), eval_width_mhz=chosen_w2)

        # Keep band_5ghz.channels scores reflecting the recommended width when all routers use 40 MHz UNII-3 split
        if chosen_w1 == chosen_w2 and chosen_w1 != 80:
            scores_5 = [
                _score_5ghz_channel(ch, neighbors_5, owned_5_map.get(ch, []), eval_width_mhz=chosen_w1)
                for ch in CHANNELS_5GHZ
            ]

        best_pair_5.append(
            _build_assignment(
                cfg=r1,
                wifi=w1,
                band="5GHz",
                recommended_channel=rec1,
                recommended_width_mhz=chosen_w1,
                score_item=chosen_s1,
                actual_channel=cur1,
                actual_width_mhz=cur_w1,
                reason=f"{get_5ghz_unii_band(rec1)} @ {chosen_w1} MHz disjoint from {r2.name} Ch {rec2} ({chosen_s1.score}/100).",
            )
        )
        best_pair_5.append(
            _build_assignment(
                cfg=r2,
                wifi=w2,
                band="5GHz",
                recommended_channel=rec2,
                recommended_width_mhz=chosen_w2,
                score_item=chosen_s2,
                actual_channel=cur2,
                actual_width_mhz=cur_w2,
                reason=f"{get_5ghz_unii_band(rec2)} @ {chosen_w2} MHz disjoint from {r1.name} Ch {rec1} ({chosen_s2.score}/100).",
            )
        )

    summary_24 = (
        " · ".join(f"{a.router_name}: Ch {a.recommended_channel} ({a.score}/100)" for a in best_pair_24)
        or "No enabled 2.4 GHz routers configured."
    )
    summary_5 = (
        " · ".join(f"{a.router_name}: Ch {a.recommended_channel} ({a.score}/100)" for a in best_pair_5)
        or "No enabled 5 GHz routers configured."
    )

    all_fixes = [a.suggested_fix for a in (best_pair_24 + best_pair_5) if a.changed]
    if not all_fixes:
        all_fixes = [a.suggested_fix for a in (best_pair_24 + best_pair_5)]

    return WifiChannelRecommendationsResponse(
        generated_at=datetime.now(timezone.utc),
        scanner_backend=scanner_backend,
        allow_dfs=allow_dfs,
        scan_total_aps=len(access_points),
        band_24ghz=BandRecommendation(
            band="2.4GHz",
            channels=scores_24,
            best_pair=best_pair_24,
            summary=summary_24,
        ),
        band_5ghz=BandRecommendation(
            band="5GHz",
            channels=scores_5,
            best_pair=best_pair_5,
            summary=summary_5,
        ),
        suggested_fixes=all_fixes,
    )


# ---------------------------------------------------------------------------
# Cached, Rate-Limited WifiScannerService
# ---------------------------------------------------------------------------


class WifiScannerService:
    """Coordinates cached, rate-limited, read-only Wi-Fi spectrum scans."""

    CACHE_TTL_SECONDS = 5.0
    MIN_ACTIVE_SCAN_INTERVAL_SECONDS = 3.0

    def __init__(self, *, mock_mode: bool = False) -> None:
        self.mock_mode = mock_mode
        self._lock = asyncio.Lock()
        self._cached_response: WifiScanResponse | None = None
        self._cached_monotonic: float = 0.0
        self._last_active_scan_monotonic: float = 0.0
        self._mock_jitter_counter: int = 0

    def invalidate_cache(self) -> None:
        """Clear cached scan so subsequent calls reflect updated router channel state."""
        self._cached_response = None
        self._cached_monotonic = 0.0

    @staticmethod
    def _filter_band(
        response: WifiScanResponse,
        band: Literal["all", "2.4GHz", "5GHz"],
        *,
        cached: bool,
    ) -> WifiScanResponse:
        aps = response.access_points if band == "all" else [ap for ap in response.access_points if ap.band == band]
        owned = sum(1 for ap in aps if ap.ownership not in ("neighbor", "owned_repeater"))
        repeaters = sum(1 for ap in aps if ap.ownership == "owned_repeater")
        neighbors = sum(1 for ap in aps if ap.ownership == "neighbor")
        return response.model_copy(
            update={
                "band_filter": band,
                "cached": cached,
                "total_aps": len(aps),
                "owned_aps": owned,
                "repeater_aps": repeaters,
                "neighbor_aps": neighbors,
                "access_points": aps,
            }
        )

    async def scan(
        self,
        *,
        band: Literal["all", "2.4GHz", "5GHz"] = "all",
        refresh: bool = False,
        router_configs: list[RouterConfigItem],
        wifi_by_router: dict[str, WifiConfig],
        router_macs_by_id: dict[str, list[str]],
        connected_devices: list[ConnectedDevice] | None = None,
        bssid_labels: dict[str, dict[str, str]] | None = None,
    ) -> WifiScanResponse:
        """Return cached or freshly scanned Wi-Fi environment across 2.4 GHz and 5 GHz."""
        async with self._lock:
            now_mono = time.monotonic()
            if (
                not refresh
                and self._cached_response is not None
                and len(self._cached_response.access_points) > 1
                and (now_mono - self._cached_monotonic) < self.CACHE_TTL_SECONDS
            ):
                return self._filter_band(self._cached_response, band, cached=True)

            if self.mock_mode or os.environ.get("ZTE_MOCK", "").strip().lower() in ("1", "true", "yes"):
                if refresh:
                    self._mock_jitter_counter += 1
                raw_mock_aps = build_mock_wifi_scan(
                    router_configs=router_configs,
                    wifi_by_router=wifi_by_router,
                    jitter_step=self._mock_jitter_counter,
                )
                aps = tag_ap_ownership(
                    raw_mock_aps,
                    router_configs=router_configs,
                    wifi_by_router=wifi_by_router,
                    router_macs_by_id=router_macs_by_id,
                    connected_devices=connected_devices,
                    bssid_labels=bssid_labels,
                )
                full_resp = WifiScanResponse(
                    scanned_at=datetime.now(timezone.utc),
                    scanner_backend="mock",
                    interface_name="Mock Wi-Fi Adapter (Simulated)",
                    band_filter="all",
                    cached=False,
                    total_aps=len(aps),
                    owned_aps=sum(1 for ap in aps if ap.ownership not in ("neighbor", "owned_repeater")),
                    repeater_aps=sum(1 for ap in aps if ap.ownership == "owned_repeater"),
                    neighbor_aps=sum(1 for ap in aps if ap.ownership == "neighbor"),
                    access_points=aps,
                )
                self._cached_response = full_resp
                self._cached_monotonic = time.monotonic()
                return self._filter_band(full_resp, band, cached=False)

            cooldown_ok = (now_mono - self._last_active_scan_monotonic) >= self.MIN_ACTIVE_SCAN_INTERVAL_SECONDS
            trigger_scan = refresh and cooldown_ok

            def _scan_live_sync() -> tuple[list[WifiAccessPoint], Literal["wlanapi", "netsh"], str | None, bool]:
                did_active = trigger_scan
                try:
                    raw_aps, iface = scan_windows_wlanapi(trigger_scan=trigger_scan)
                    # If passive OS cache only had 0-1 APs (e.g. only connected BSSID), trigger an active WlanScan.
                    if not trigger_scan and cooldown_ok and len(raw_aps) <= 1:
                        raw_aps, iface = scan_windows_wlanapi(trigger_scan=True)
                        did_active = True
                    return (raw_aps, "wlanapi", iface, did_active)
                except ZteHubError as exc:
                    if exc.code == ErrorCode.LOCATION_PERMISSION_REQUIRED:
                        raise
                    if sys.platform == "win32":
                        logger.info("wlanapi unavailable (%s), falling back to netsh", exc.message)
                        raw_aps, iface = scan_windows_netsh()
                        return (raw_aps, "netsh", iface, did_active)
                    raise
                except OSError as exc:
                    if sys.platform == "win32":
                        logger.info("wlanapi failed (%s), falling back to netsh", exc)
                        raw_aps, iface = scan_windows_netsh()
                        return (raw_aps, "netsh", iface, did_active)
                    raise ZteHubError(
                        code=ErrorCode.WIFI_SCAN_UNAVAILABLE,
                        message="Live Wi-Fi scanning requires Windows wlanapi.dll or --mock mode.",
                        status_code=503,
                    ) from exc

            raw_aps, backend_name, iface_name, did_active_scan = await asyncio.to_thread(_scan_live_sync)
            if did_active_scan:
                self._last_active_scan_monotonic = time.monotonic()

            tagged_aps = tag_ap_ownership(
                raw_aps,
                router_configs=router_configs,
                wifi_by_router=wifi_by_router,
                router_macs_by_id=router_macs_by_id,
                connected_devices=connected_devices,
                bssid_labels=bssid_labels,
            )
            full_resp = WifiScanResponse(
                scanned_at=datetime.now(timezone.utc),
                scanner_backend=backend_name,
                interface_name=iface_name,
                band_filter="all",
                cached=False,
                total_aps=len(tagged_aps),
                owned_aps=sum(1 for ap in tagged_aps if ap.ownership not in ("neighbor", "owned_repeater")),
                repeater_aps=sum(1 for ap in tagged_aps if ap.ownership == "owned_repeater"),
                neighbor_aps=sum(1 for ap in tagged_aps if ap.ownership == "neighbor"),
                access_points=tagged_aps,
            )
            self._cached_response = full_resp
            self._cached_monotonic = time.monotonic()
            return self._filter_band(full_resp, band, cached=False)
