"""Network Health & Conflict Auditor (`audit_network_health`) across managed routers."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from urllib.parse import urlparse

from app.schemas import (
    AuditFinding,
    ConnectedDevice,
    DhcpConfig,
    DnsConfig,
    NetworkHealthAuditResponse,
    RouterStatus,
    SuggestedFix,
    WifiConfig,
    WifiScanResponse,
)
from app.services.wifi_scanner import (
    CHANNELS_24GHZ,
    UNII1_CHANNELS,
    UNII3_CHANNELS,
    channel_span_mhz,
    clamp_channel_width,
    derive_center_channel,
    resolve_router_active_channel,
    spans_overlap_mhz,
)

_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "ok": 3}
_DEFAULT_UNUSED_SSID_RE = re.compile(r"^SSID[_-]?(?:[2-8])$", re.IGNORECASE)
_CH_NUM_RE = re.compile(r"(\d+)")

# 5 GHz 80 MHz / UNII block groupings for overlap detection
_5GHZ_BLOCKS: tuple[tuple[int, int, str], ...] = (
    (36, 48, "UNII-1 (36-48)"),
    (52, 64, "UNII-2A DFS (52-64)"),
    (100, 112, "UNII-2C Low (100-112)"),
    (116, 128, "UNII-2C Mid (116-128)"),
    (132, 144, "UNII-2C High (132-144)"),
    (149, 161, "UNII-3 (149-161)"),
    (165, 165, "UNII-3 (165)"),
)


def _extract_channel_num(raw_channel: str | None) -> int | None:
    if not raw_channel:
        return None
    m = _CH_NUM_RE.search(raw_channel)
    return int(m.group(1)) if m else None


def _channel_5g_block(ch: int) -> str:
    for lo, hi, name in _5GHZ_BLOCKS:
        if lo <= ch <= hi:
            return name
    return f"Ch {ch}"


def _pick_target_ap(routers: list[RouterStatus]) -> RouterStatus | None:
    secondary = next((r for r in routers if r.role == "secondary_ap"), None)
    return secondary or (routers[1] if len(routers) > 1 else None)


def audit_network_health(
    *,
    routers: list[RouterStatus],
    wifi_by_router: dict[str, WifiConfig],
    dhcp_by_router: dict[str, DhcpConfig],
    dns_by_router: dict[str, DnsConfig],
    devices: list[ConnectedDevice],
    wifi_scan: WifiScanResponse | None = None,
) -> NetworkHealthAuditResponse:
    """Analyze Wi-Fi, DHCP/DNS, optical PON, and client RSSI across both routers."""
    findings: list[AuditFinding] = []
    router_map = {r.router_id: r for r in routers}

    # 1. Co-channel overlap (2.4 GHz & 5 GHz)
    scan_aps = wifi_scan.access_points if wifi_scan else None
    radios_24: list[tuple[RouterStatus, int, str, Any]] = []
    radios_5: list[tuple[RouterStatus, int, int, str, Any]] = []
    for r in routers:
        wifi = wifi_by_router.get(r.router_id)
        if not wifi:
            continue
        for radio in wifi.radios:
            if not radio.enabled:
                continue
            cfg_ch = _extract_channel_num(radio.channel)
            ch, eff_width = resolve_router_active_channel(r.router_id, radio.band, radio, scan_aps)
            if ch is None:
                continue
            raw_label = radio.channel if cfg_ch == ch else f"{radio.channel} [RF Ch {ch}]"
            if radio.band == "2.4GHz":
                radios_24.append((r, ch, raw_label, radio))
            elif radio.band == "5GHz":
                radios_5.append((r, ch, eff_width, raw_label, radio))

    if len(radios_24) >= 2:
        for i in range(len(radios_24)):
            for j in range(i + 1, len(radios_24)):
                r1, ch1, raw1, _rad1 = radios_24[i]
                r2, ch2, raw2, _rad2 = radios_24[j]
                if abs(ch1 - ch2) < 5:
                    target = r2 if r2.role == "secondary_ap" else r1
                    other_ch = ch1 if target.router_id == r2.router_id else ch2
                    rec_ch = "6" if other_ch == 1 else ("11" if other_ch == 6 else "1")
                    findings.append(
                        AuditFinding(
                            id=f"co-channel-24g-{r1.router_id}-{r2.router_id}",
                            category="co_channel",
                            severity="medium",
                            title="2.4 GHz co-channel / adjacent-channel overlap",
                            description=(
                                f"{r1.name} ({raw1}) and {r2.name} ({raw2}) overlap on 2.4 GHz "
                                "(channels < 5 apart cause co-channel interference)."
                            ),
                            router_ids=[r1.router_id, r2.router_id],
                            recommendation=(
                                f"Use non-overlapping channels 1, 6, or 11 — e.g., set {target.name} "
                                f"2.4 GHz channel to {rec_ch}."
                            ),
                            details={"band": "2.4GHz", "channels": {r1.router_id: ch1, r2.router_id: ch2}, "recommended_channel": rec_ch},
                            suggested_fix=SuggestedFix(
                                label=f"Set {target.name} 2.4 GHz to Ch {rec_ch}",
                                method="PATCH",
                                endpoint=f"/api/v1/routers/{target.router_id}/wifi",
                                router_id=target.router_id,
                                module="wifi",
                                payload={"band": "2.4GHz", "channel": rec_ch},
                            ),
                        )
                    )

    if len(radios_5) >= 2:
        for i in range(len(radios_5)):
            for j in range(i + 1, len(radios_5)):
                r1, ch1, w1, raw1, rad1 = radios_5[i]
                r2, ch2, w2, raw2, rad2 = radios_5[j]
                b1 = _channel_5g_block(ch1)
                span1 = channel_span_mhz("5GHz", derive_center_channel("5GHz", ch1, w1), w1)
                span2 = channel_span_mhz("5GHz", derive_center_channel("5GHz", ch2, w2), w2)
                if spans_overlap_mhz(span1, span2) > 0:
                    target = r2 if r2.role == "secondary_ap" else r1
                    target_rad = rad2 if target.router_id == r2.router_id else rad1
                    other_ch = ch1 if target.router_id == r2.router_id else ch2
                    allowed_5 = [c for c in target_rad.allowed_channels if c >= 36 and not (52 <= c <= 144)]
                    if not allowed_5 and target_rad.allowed_channels:
                        allowed_5 = [c for c in target_rad.allowed_channels if c >= 36]
                    unii3_only = bool(allowed_5) and all(149 <= c <= 165 for c in allowed_5)

                    if unii3_only:
                        rec_ch = "149" if other_ch >= 157 and 149 in allowed_5 else ("161" if 161 in allowed_5 else str(allowed_5[0]))
                        rec_width: int | None = 40
                        rec_text = (
                            f"Both channels share UNII-3; use a non-overlapping 40 MHz split "
                            f"(Ch 149 @ 40 MHz and Ch 161 @ 40 MHz) — set {target.name} 5 GHz to Ch {rec_ch} @ 40 MHz."
                        )
                        fix_label = f"Set {target.name} 5 GHz to Ch {rec_ch} @ 40 MHz"
                        fix_payload: dict[str, Any] = {"band": "5GHz", "channel": rec_ch, "channel_width_mhz": 40}
                        rec_details: dict[str, Any] = {
                            "band": "5GHz",
                            "channels": {r1.router_id: ch1, r2.router_id: ch2},
                            "widths_mhz": {r1.router_id: w1, r2.router_id: w2},
                            "recommended_channel": rec_ch,
                            "recommended_width_mhz": 40,
                        }
                    else:
                        if allowed_5:
                            unii1_avail = [c for c in allowed_5 if 36 <= c <= 48]
                            unii3_avail = [c for c in allowed_5 if 149 <= c <= 161]
                            if other_ch >= 149 and unii1_avail:
                                rec_ch = str(unii1_avail[0])
                            elif unii3_avail:
                                rec_ch = str(unii3_avail[-1])
                            else:
                                rec_ch = str(allowed_5[0])
                        else:
                            rec_ch = "36" if other_ch >= 149 else "161"
                        rec_width = None
                        rec_text = (
                            f"Separate 5 GHz radios into UNII-1 (Ch 36) and UNII-3 (Ch 161) — "
                            f"e.g., move {target.name} 5 GHz to Ch {rec_ch}."
                        )
                        fix_label = f"Set {target.name} 5 GHz to Ch {rec_ch}"
                        fix_payload = {"band": "5GHz", "channel": rec_ch}
                        rec_details = {
                            "band": "5GHz",
                            "channels": {r1.router_id: ch1, r2.router_id: ch2},
                            "widths_mhz": {r1.router_id: w1, r2.router_id: w2},
                            "recommended_channel": rec_ch,
                        }
                    _ = rec_width
                    findings.append(
                        AuditFinding(
                            id=f"co-channel-5g-{r1.router_id}-{r2.router_id}",
                            category="co_channel",
                            severity="medium",
                            title="5 GHz channel / block overlap",
                            description=(
                                f"{r1.name} ({raw1} @ {w1} MHz) and {r2.name} ({raw2} @ {w2} MHz) "
                                f"overlap in {b1} spectrum."
                            ),
                            router_ids=[r1.router_id, r2.router_id],
                            recommendation=rec_text,
                            details=rec_details,
                            suggested_fix=SuggestedFix(
                                label=fix_label,
                                method="PATCH",
                                endpoint=f"/api/v1/routers/{target.router_id}/wifi",
                                router_id=target.router_id,
                                module="wifi",
                                payload=fix_payload,
                            ),
                        )
                    )

    # 2. Unused default SSIDs enabled (SSID2-SSID8 with 0 clients)
    for rid, wifi in wifi_by_router.items():
        r_name = router_map[rid].name if rid in router_map else rid
        for ssid in wifi.ssids:
            if not ssid.enabled:
                continue
            is_default_extra = (
                2 <= ssid.index <= 8
                and ssid.associated_clients == 0
                and (bool(_DEFAULT_UNUSED_SSID_RE.match(ssid.ssid.strip())) or not ssid.is_guest)
            )
            # Only flag secondary/extra SSID slots (not the primary 2.4GHz AP1 or primary 5GHz AP5)
            is_primary_slot = ssid.index in (1, 5) or (ssid.index == 2 and ssid.band == "5GHz")
            if not is_primary_slot and is_default_extra and (_DEFAULT_UNUSED_SSID_RE.match(ssid.ssid.strip()) or ssid.index in (2, 3, 4, 6, 7, 8)):
                findings.append(
                    AuditFinding(
                        id=f"unused-ssid-{rid}-{ssid.index}",
                        category="unused_ssid",
                        severity="low",
                        title=f"Unused SSID '{ssid.ssid}' enabled on {r_name}",
                        description=(
                            f"SSID #{ssid.index} ('{ssid.ssid}', {ssid.band}) on {r_name} is broadcasting "
                            "with 0 associated clients, adding unnecessary beacon airtime."
                        ),
                        router_ids=[rid],
                        recommendation=f"Disable unused SSID '{ssid.ssid}' (index {ssid.index}) to reduce Wi-Fi overhead.",
                        details={"router_id": rid, "ssid_index": ssid.index, "ssid": ssid.ssid, "band": ssid.band},
                        suggested_fix=SuggestedFix(
                            label=f"Disable {ssid.ssid} on {r_name}",
                            method="PATCH",
                            endpoint=f"/api/v1/routers/{rid}/wifi",
                            router_id=rid,
                            module="wifi",
                            payload={"ssid_index": ssid.index, "ssid_enabled": False},
                        ),
                    )
                )

    # 3. Band Steering mismatch (enabled when 2.4GHz and 5GHz primary SSIDs have different names)
    for rid, wifi in wifi_by_router.items():
        if not wifi.band_steering_enabled:
            continue
        r_name = router_map[rid].name if rid in router_map else rid
        s24 = next((s for s in wifi.ssids if s.band == "2.4GHz" and s.enabled and not s.is_guest), None)
        s5 = next((s for s in wifi.ssids if s.band == "5GHz" and s.enabled and not s.is_guest), None)
        if s24 and s5 and s24.ssid.strip() != s5.ssid.strip():
            findings.append(
                AuditFinding(
                    id=f"band-steering-mismatch-{rid}",
                    category="band_steering",
                    severity="medium",
                    title=f"Band Steering enabled with mismatched SSIDs on {r_name}",
                    description=(
                        f"{r_name} has Band Steering enabled, but 2.4 GHz ('{s24.ssid}') and "
                        f"5 GHz ('{s5.ssid}') use different SSID names."
                    ),
                    router_ids=[rid],
                    recommendation=(
                        "Either unify the 2.4 GHz and 5 GHz SSID names so clients can steer seamlessly, "
                        "or disable Band Steering."
                    ),
                    details={"router_id": rid, "ssid_24": s24.ssid, "ssid_5": s5.ssid},
                    suggested_fix=SuggestedFix(
                        label=f"Disable Band Steering on {r_name}",
                        method="PATCH",
                        endpoint=f"/api/v1/routers/{rid}/wifi",
                        router_id=rid,
                        module="wifi",
                        payload={"band_steering_enabled": False},
                    ),
                )
            )

    # 4. DHCP / DNS misconfiguration
    dhcp_enabled_routers = [r for r in routers if dhcp_by_router.get(r.router_id) and dhcp_by_router[r.router_id].enabled]
    if len(dhcp_enabled_routers) > 1:
        findings.append(
            AuditFinding(
                id="double-dhcp-conflict",
                category="dhcp_dns",
                severity="high",
                title="Multiple DHCP servers active on the same LAN",
                description=(
                    "More than one router has DHCPv4 enabled: "
                    + ", ".join(f"{r.name} ({r.router_id})" for r in dhcp_enabled_routers)
                    + "."
                ),
                router_ids=[r.router_id for r in dhcp_enabled_routers],
                recommendation="Keep DHCP enabled only on the primary ONT and disable DHCP on secondary APs.",
                details={"dhcp_enabled_routers": [r.router_id for r in dhcp_enabled_routers]},
            )
        )
    elif len(dhcp_enabled_routers) == 1:
        dhcp_router = dhcp_enabled_routers[0]
        dhcp_router_ip = (urlparse(dhcp_router.base_url).hostname or "").strip()
        active_dns = dns_by_router.get(dhcp_router.router_id)
        active_dhcp = dhcp_by_router.get(dhcp_router.router_id)
        active_dns_servers = [
            s
            for s in ((active_dns.dns_servers if active_dns else []) or (active_dhcp.dns_servers if active_dhcp else []))
            if s and s != "0.0.0.0" and s != dhcp_router_ip
        ]
        if not active_dns_servers:
            for r in routers:
                if r.router_id == dhcp_router.router_id:
                    continue
                ap_dhcp = dhcp_by_router.get(r.router_id)
                ap_dns = dns_by_router.get(r.router_id)
                ap_custom_dns = [
                    s
                    for s in (ap_dns.dns_servers if ap_dns else [])
                    if s and s != "0.0.0.0" and s != dhcp_router_ip
                ]
                if ap_dhcp and not ap_dhcp.enabled and ap_custom_dns:
                    findings.append(
                        AuditFinding(
                            id=f"dns-on-disabled-ap-{r.router_id}",
                            category="dhcp_dns",
                            severity="medium",
                            title="Custom DNS configured on DHCP-disabled AP instead of primary DHCP router",
                            description=(
                                f"{r.name} has DHCP disabled yet holds custom DNS {ap_custom_dns}, "
                                f"while active DHCP router {dhcp_router.name} has no custom local DNS set."
                            ),
                            router_ids=[dhcp_router.router_id, r.router_id],
                            recommendation=(
                                f"Apply your custom DNS servers ({', '.join(ap_custom_dns)}) on "
                                f"{dhcp_router.name} ({dhcp_router.router_id}) so all DHCP clients receive them."
                            ),
                            details={
                                "dhcp_router": dhcp_router.router_id,
                                "ap_router": r.router_id,
                                "ap_dns_servers": ap_custom_dns,
                            },
                            suggested_fix=SuggestedFix(
                                label=f"Copy DNS {', '.join(ap_custom_dns[:2])} to {dhcp_router.name}",
                                method="PUT",
                                endpoint=f"/api/v1/routers/{dhcp_router.router_id}/dns",
                                router_id=dhcp_router.router_id,
                                module="dns",
                                payload={"dns_servers": ap_custom_dns[:2]},
                            ),
                        )
                    )

    # 5. Sticky / weak-signal Wi-Fi clients (RSSI < -72 dBm)
    weak_clients = [
        d
        for d in devices
        if d.active
        and d.device_role != "router_uplink"
        and d.connection_type in ("wifi_24", "wifi_5")
        and d.rssi_dbm is not None
        and d.rssi_dbm < -72
    ]
    for dev in weak_clients:
        sev = "high" if (dev.rssi_dbm is not None and dev.rssi_dbm < -82) else "medium"
        dev_label = dev.nickname or dev.hostname or dev.mac
        findings.append(
            AuditFinding(
                id=f"weak-signal-{dev.mac.replace(':', '').lower()}",
                category="weak_signal",
                severity=sev,
                title=f"Weak Wi-Fi signal for {dev_label} ({dev.rssi_dbm} dBm)",
                description=(
                    f"Client {dev_label} ({dev.mac}) is connected to {dev.router_name} "
                    f"on {dev.connection_type} with RSSI {dev.rssi_dbm} dBm (< -72 dBm)."
                ),
                router_ids=[dev.router_id],
                recommendation=(
                    "Consider steering or relocating this client closer to the nearest AP, "
                    "or adjusting Tx power / channel width so it roams cleanly."
                ),
                details={
                    "mac": dev.mac,
                    "ip": dev.ip,
                    "router_id": dev.router_id,
                    "rssi_dbm": dev.rssi_dbm,
                    "ssid": dev.ssid,
                },
            )
        )

    # 6. Optical PON health check
    for r in routers:
        pon = r.pon
        if not pon.supported:
            continue
        if pon.rx_power_dbm is not None and (pon.rx_power_dbm < -25.0 or pon.rx_power_dbm > -8.0):
            sev = "high" if (pon.rx_power_dbm < -28.0 or pon.rx_power_dbm > -5.0) else "medium"
            findings.append(
                AuditFinding(
                    id=f"pon-rx-power-{r.router_id}",
                    category="pon_optical",
                    severity=sev,
                    title=f"GPON optical RX power out of optimal range on {r.name} ({pon.rx_power_dbm:.2f} dBm)",
                    description=(
                        f"Optical RX power on {r.name} is {pon.rx_power_dbm:.2f} dBm "
                        "(optimal range is -25.0 to -8.0 dBm)."
                    ),
                    router_ids=[r.router_id],
                    recommendation="Inspect fiber patch cord bends/connectors or contact ISP if attenuation persists.",
                    details={"router_id": r.router_id, "rx_power_dbm": pon.rx_power_dbm},
                )
            )
        if pon.temperature_c is not None and pon.temperature_c > 65.0:
            sev = "high" if pon.temperature_c > 75.0 else "medium"
            findings.append(
                AuditFinding(
                    id=f"pon-temp-{r.router_id}",
                    category="pon_optical",
                    severity=sev,
                    title=f"Elevated ONT optical transceiver temperature on {r.name} ({pon.temperature_c:.1f} °C)",
                    description=f"SFP/GPON temperature on {r.name} reached {pon.temperature_c:.1f} °C (> 65 °C).",
                    router_ids=[r.router_id],
                    recommendation="Improve airflow around the ONT or clear dust from ventilation slots.",
                    details={"router_id": r.router_id, "temperature_c": pon.temperature_c},
                )
            )

    # 7. Neighbor Wi-Fi spectrum overlap (>= -70 dBm)
    if wifi_scan is not None and wifi_scan.access_points:
        neighbors = [ap for ap in wifi_scan.access_points if ap.ownership == "neighbor"]
        for r in routers:
            wifi = wifi_by_router.get(r.router_id)
            if not wifi:
                continue
            for radio in wifi.radios:
                if not radio.enabled:
                    continue
                ch, width = resolve_router_active_channel(r.router_id, radio.band, radio, wifi_scan.access_points)
                if ch is None:
                    continue
                r_center = derive_center_channel(radio.band, ch, width)
                r_span = channel_span_mhz(radio.band, r_center, width)

                overlapping = []
                for ap in neighbors:
                    if ap.band != radio.band or ap.rssi_dbm < -70:
                        continue
                    ap_span = channel_span_mhz(ap.band, ap.center_channel, ap.channel_width_mhz)
                    if spans_overlap_mhz(r_span, ap_span) > 0 or (radio.band == "2.4GHz" and abs(ap.channel - ch) < 5):
                        overlapping.append(ap)

                if not overlapping:
                    continue

                strongest = max(overlapping, key=lambda ap: ap.rssi_dbm)
                sev = "high" if strongest.rssi_dbm >= -55 else "medium"
                band_neighbors = [ap for ap in neighbors if ap.band == radio.band]

                # Suggest cleanest non-DFS channel within this router's permitted channels
                if radio.band == "2.4GHz":
                    if radio.allowed_channels:
                        non_overlap_24 = tuple(c for c in radio.allowed_channels if c in (1, 6, 11))
                        candidates: tuple[int, ...] = non_overlap_24 or tuple(radio.allowed_channels)
                    else:
                        candidates = (1, 6, 11)
                    eval_width = 20
                else:
                    if radio.allowed_channels:
                        non_dfs_5 = tuple(c for c in radio.allowed_channels if c >= 36 and not (52 <= c <= 144))
                        candidates = non_dfs_5 or tuple(c for c in radio.allowed_channels if c >= 36) or (UNII1_CHANNELS + UNII3_CHANNELS)
                    else:
                        candidates = UNII1_CHANNELS + UNII3_CHANNELS
                    unii3_only = bool(candidates) and all(149 <= c <= 165 for c in candidates)
                    eval_width = min(width, 40) if unii3_only else min(width, 80)

                def _overlap_penalty(cand_ch: int) -> tuple[float, int]:
                    c_center = derive_center_channel(radio.band, cand_ch, eval_width)
                    c_span = channel_span_mhz(radio.band, c_center, eval_width)
                    pen = 0.0
                    for nap in band_neighbors:
                        nap_span = channel_span_mhz(nap.band, nap.center_channel, nap.channel_width_mhz)
                        ov = spans_overlap_mhz(c_span, nap_span)
                        if ov > 0:
                            pen += max(0.0, (nap.rssi_dbm + 100.0)) * (ov / float(eval_width))
                    return (pen, 0 if cand_ch == ch else 1)

                rec_ch = min(candidates, key=_overlap_penalty) if candidates else ch
                fix_payload_nb: dict[str, Any] = {
                    "band": radio.band,
                    "channel": str(rec_ch),
                    "dry_run": True,
                    "confirm": False,
                }
                if eval_width != width:
                    fix_payload_nb["channel_width_mhz"] = eval_width
                fix = (
                    SuggestedFix(
                        label=f"Move {r.name} {radio.band} to Ch {rec_ch}"
                        + (f" @ {eval_width} MHz" if eval_width != width else ""),
                        method="PATCH",
                        endpoint=f"/api/v1/routers/{r.router_id}/wifi",
                        router_id=r.router_id,
                        module="wifi",
                        payload=fix_payload_nb,
                    )
                    if (rec_ch != ch or eval_width != width)
                    else None
                )
                findings.append(
                    AuditFinding(
                        id=f"neighbor-overlap-{r.router_id}-{radio.band.replace('.', '').lower()}",
                        category="neighbor_overlap",
                        severity=sev,
                        title=f"Strong neighbor interference on {r.name} {radio.band} (Ch {ch})",
                        description=(
                            f"{len(overlapping)} strong neighbor AP(s) (>= -70 dBm) overlap {r.name} "
                            f"on {radio.band} Ch {ch} ({width} MHz) — strongest is '{strongest.ssid}' "
                            f"({strongest.bssid}) at {strongest.rssi_dbm} dBm on Ch {strongest.channel} ({strongest.channel_width_mhz} MHz)."
                        ),
                        router_ids=[r.router_id],
                        recommendation=(
                            f"Move {r.name} {radio.band} to cleaner Ch {rec_ch}."
                            if rec_ch != ch
                            else "Review Wi-Fi Analyzer spectrum graph and consider narrowing channel width."
                        ),
                        details={
                            "band": radio.band,
                            "router_channel": ch,
                            "router_width_mhz": width,
                            "overlapping_neighbor_count": len(overlapping),
                            "strongest_neighbor": {
                                "ssid": strongest.ssid,
                                "bssid": strongest.bssid,
                                "rssi_dbm": strongest.rssi_dbm,
                                "channel": strongest.channel,
                                "channel_width_mhz": strongest.channel_width_mhz,
                            },
                            "recommended_channel": rec_ch,
                        },
                        suggested_fix=fix,
                    )
                )

    findings.sort(key=lambda f: (_SEVERITY_RANK.get(f.severity, 99), f.category, f.id))
    counts: dict[str, int] = {
        "high": sum(1 for f in findings if f.severity == "high"),
        "medium": sum(1 for f in findings if f.severity == "medium"),
        "low": sum(1 for f in findings if f.severity == "low"),
        "ok": 0,
    }

    if not findings:
        findings.append(
            AuditFinding(
                id="network-health-ok",
                category="summary",
                severity="ok",
                title="All network health checks passed",
                description="No channel overlaps, unused default SSIDs, DHCP/DNS conflicts, weak Wi-Fi clients, or optical anomalies detected.",
                router_ids=[r.router_id for r in routers],
                recommendation="No action required.",
                details={},
            )
        )
        counts["ok"] = 1
        overall = "ok"
    else:
        overall = findings[0].severity

    return NetworkHealthAuditResponse(
        generated_at=datetime.now(timezone.utc),
        overall_status=overall,  # type: ignore[arg-type]
        counts=counts,
        findings=findings,
    )
