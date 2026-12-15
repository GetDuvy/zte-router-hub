import { useMemo, useState } from "react";
import type { ThemePreference, WifiAccessPoint } from "../types/api";

interface WifiSpectrumChartProps {
  accessPoints: WifiAccessPoint[];
  band: "2.4GHz" | "5GHz";
  theme: ThemePreference;
}

const NEIGHBOR_COLORS_DARK = [
  "#f59e0b",
  "#fb7185",
  "#a78bfa",
  "#fb923c",
  "#e879f9",
  "#60a5fa",
];

const NEIGHBOR_COLORS_LIGHT = [
  "#b45309",
  "#be123c",
  "#6d28d9",
  "#c2410c",
  "#a21caf",
  "#1d4ed8",
];

const TICKS_24GHZ = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13];
const TICKS_5GHZ = [36, 40, 44, 48, 52, 56, 60, 64, 100, 108, 116, 124, 132, 140, 149, 153, 157, 161];

function channelToFreq(band: "2.4GHz" | "5GHz", ch: number): number {
  if (band === "2.4GHz") {
    return ch === 14 ? 2484 : 2407 + ch * 5;
  }
  return 5000 + ch * 5;
}

function hashString(str: string): number {
  let h = 0;
  for (let i = 0; i < str.length; i += 1) {
    h = (h * 31 + str.charCodeAt(i)) >>> 0;
  }
  return h;
}

export function WifiSpectrumChart({
  accessPoints,
  band,
  theme,
}: WifiSpectrumChartProps) {
  const [activeBssid, setActiveBssid] = useState<string | null>(null);

  const width = 900;
  const height = 310;
  const padL = 54;
  const padR = 24;
  const padT = 26;
  const padB = 46;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const minDbm = -100;
  const maxDbm = -30;
  const freqMin = band === "2.4GHz" ? 2396 : 5150;
  const freqMax = band === "2.4GHz" ? 2488 : 5855;

  const xForFreq = (freq: number) =>
    padL + ((freq - freqMin) / (freqMax - freqMin)) * innerW;

  const yForDbm = (dbm: number) => {
    const clamped = Math.max(minDbm, Math.min(maxDbm, dbm));
    const ratio = (clamped - minDbm) / (maxDbm - minDbm);
    return padT + innerH - ratio * innerH;
  };

  const baseY = yForDbm(minDbm);

  const bandAps = useMemo(
    () =>
      accessPoints
        .filter((ap) => ap.band === band)
        .slice()
        .sort((a, b) => {
          // Draw neighbors first, then owned APs on top
          const aOwned = a.ownership !== "neighbor" ? 1 : 0;
          const bOwned = b.ownership !== "neighbor" ? 1 : 0;
          if (aOwned !== bOwned) return aOwned - bOwned;
          return a.rssi_dbm - b.rssi_dbm;
        }),
    [accessPoints, band],
  );

  const activeAp = useMemo(
    () => bandAps.find((ap) => ap.bssid === activeBssid) ?? null,
    [bandAps, activeBssid],
  );

  const primaryColor = theme === "dark" ? "#2dd4a3" : "#09634a";
  const secondaryColor = theme === "dark" ? "#38bdf8" : "#0284c7";
  const repeaterColor = theme === "dark" ? "#34d399" : "#0d9488";
  const neighborPalette =
    theme === "dark" ? NEIGHBOR_COLORS_DARK : NEIGHBOR_COLORS_LIGHT;

  const colorForAp = (ap: WifiAccessPoint): string => {
    if (ap.ownership === "owned_repeater") {
      return repeaterColor;
    }
    if (ap.ownership !== "neighbor") {
      return ap.owner_role === "secondary_ap" ? secondaryColor : primaryColor;
    }
    return neighborPalette[hashString(ap.bssid) % neighborPalette.length];
  };

  const buildCurvePath = (ap: WifiAccessPoint) => {
    const centerFreq = channelToFreq(band, ap.center_channel);
    const halfWidth = ap.channel_width_mhz / 2;
    const xLeft = xForFreq(centerFreq - halfWidth);
    const xRight = xForFreq(centerFreq + halfWidth);
    const spanPx = Math.max(12, xRight - xLeft);
    const shoulder = spanPx * 0.16;
    const peakY = yForDbm(ap.rssi_dbm);
    const topLeft = xLeft + shoulder;
    const topRight = xRight - shoulder;

    return [
      `M${xLeft.toFixed(1)},${baseY.toFixed(1)}`,
      `C${(xLeft + shoulder * 0.45).toFixed(1)},${baseY.toFixed(1)} ${(topLeft - shoulder * 0.45).toFixed(1)},${peakY.toFixed(1)} ${topLeft.toFixed(1)},${peakY.toFixed(1)}`,
      `L${topRight.toFixed(1)},${peakY.toFixed(1)}`,
      `C${(topRight + shoulder * 0.45).toFixed(1)},${peakY.toFixed(1)} ${(xRight - shoulder * 0.45).toFixed(1)},${baseY.toFixed(1)} ${xRight.toFixed(1)},${baseY.toFixed(1)}`,
      "Z",
    ].join(" ");
  };

  const gridDbmLevels = [-90, -80, -70, -60, -50, -40, -30];
  const gridColor =
    theme === "dark" ? "rgba(45, 212, 163, 0.14)" : "rgba(11, 61, 46, 0.12)";
  const dfsFill =
    theme === "dark" ? "rgba(245, 158, 11, 0.07)" : "rgba(217, 119, 6, 0.08)";
  const ticks = band === "2.4GHz" ? TICKS_24GHZ : TICKS_5GHZ;

  return (
    <div className="flex flex-col gap-3">
      {/* Legend + Active AP Tooltip Banner */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-3 h-2.5 rounded-sm inline-block"
              style={{ backgroundColor: primaryColor }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-secondary)" }}>
              Primary ONT (router-1)
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-3 h-2.5 rounded-sm inline-block"
              style={{ backgroundColor: secondaryColor }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-secondary)" }}>
              Secondary AP (router-2)
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-3 h-2.5 rounded-sm inline-block"
              style={{
                backgroundColor: `${repeaterColor}33`,
                border: `1.5px dashed ${repeaterColor}`,
              }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-secondary)" }}>
              Owned Repeaters (
              {bandAps.filter((a) => a.ownership === "owned_repeater").length})
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-3 h-2.5 rounded-sm inline-block opacity-75"
              style={{
                backgroundColor: neighborPalette[0],
                border: `1px dashed ${neighborPalette[0]}`,
              }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-muted)" }}>
              Neighbor APs ({bandAps.filter((a) => a.ownership === "neighbor").length})
            </span>
          </span>
        </div>

        <span
          className="font-mono-tabular text-[11px]"
          style={{ color: "var(--text-muted)" }}
        >
          Hover or focus any curve to inspect BSSID, vendor, and width
        </span>
      </div>

      {/* SVG Spectrum Canvas */}
      <div
        className="relative rounded-xl overflow-hidden"
        style={{
          backgroundColor: "var(--bg-surface-subtle)",
          border: "1px solid var(--border-hairline)",
        }}
      >
        {activeAp && (
          <div
            role="status"
            className="sm:absolute sm:top-2.5 sm:right-3 z-10 m-2 sm:m-0 rounded-lg px-3 py-2 text-[11px] shadow-sm pointer-events-none"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-strong)",
              color: "var(--text-primary)",
            }}
          >
            <div className="flex items-center gap-2 font-semibold">
              <span>{activeAp.ssid}</span>
              <span
                className="font-mono-tabular px-1.5 py-0.5 rounded text-[10px]"
                style={{
                  backgroundColor:
                    activeAp.ownership !== "neighbor"
                      ? "var(--accent-soft-bg)"
                      : "var(--bg-surface-subtle)",
                  color:
                    activeAp.ownership !== "neighbor"
                      ? "var(--accent-text)"
                      : "var(--text-muted)",
                }}
              >
                {activeAp.ownership === "neighbor"
                  ? "Neighbor"
                  : activeAp.ownership === "owned_repeater"
                    ? "Owned Repeater"
                    : `Owned · ${activeAp.ownership}`}
              </span>
            </div>
            <div
              className="mt-1 font-mono-tabular flex flex-wrap gap-x-3 gap-y-0.5"
              style={{ color: "var(--text-secondary)" }}
            >
              <span>{activeAp.bssid}</span>
              <span>{activeAp.vendor ?? "Unknown vendor"}</span>
              <span>
                Ch {activeAp.channel} ({activeAp.channel_width_mhz} MHz)
                {activeAp.is_dfs ? " DFS" : ""}
              </span>
              <span>{activeAp.rssi_dbm} dBm</span>
              <span>{activeAp.standard}</span>
              <span>{activeAp.security}</span>
              {activeAp.channel_utilization_pct != null && (
                <span>Util {activeAp.channel_utilization_pct}%</span>
              )}
            </div>
          </div>
        )}

        {bandAps.length === 0 ? (
          <div
            className="h-[260px] flex items-center justify-center text-xs font-mono-tabular"
            style={{ color: "var(--text-muted)" }}
          >
            No {band} access points observed in the latest scan.
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full h-[290px] sm:h-[310px] block select-none"
            role="img"
            aria-label={`${band} Wi-Fi channel spectrum chart showing ${bandAps.length} access points`}
            onMouseLeave={() => setActiveBssid(null)}
          >
            {/* 5 GHz DFS Shaded Zone (Channels 52-144 -> ~5250-5730 MHz) */}
            {band === "5GHz" && (
              <g>
                <rect
                  x={xForFreq(5250)}
                  y={padT}
                  width={xForFreq(5730) - xForFreq(5250)}
                  height={innerH}
                  fill={dfsFill}
                />
                <text
                  x={(xForFreq(5250) + xForFreq(5730)) / 2}
                  y={padT + 14}
                  textAnchor="middle"
                  fontSize="10"
                  fontWeight="600"
                  fill="var(--status-warn-text)"
                  opacity="0.85"
                >
                  DFS Radar Zone (Ch 52–144)
                </text>
              </g>
            )}

            {/* Horizontal dBm grid lines */}
            {gridDbmLevels.map((dbm) => {
              const y = yForDbm(dbm);
              const isThreshold = dbm === -70;
              return (
                <g key={dbm}>
                  <line
                    x1={padL}
                    y1={y}
                    x2={width - padR}
                    y2={y}
                    stroke={
                      isThreshold
                        ? "var(--status-warn-border)"
                        : gridColor
                    }
                    strokeOpacity={isThreshold ? 0.45 : 1}
                    strokeDasharray={isThreshold ? "5 4" : "2 3"}
                    strokeWidth="1"
                  />
                  <text
                    x={padL - 8}
                    y={y + 3.5}
                    textAnchor="end"
                    fontSize="10"
                    className="font-mono-tabular"
                    fill="var(--text-muted)"
                  >
                    {dbm}
                  </text>
                </g>
              );
            })}

            {/* Y-axis unit label */}
            <text
              x={14}
              y={padT + innerH / 2}
              textAnchor="middle"
              fontSize="10"
              fill="var(--text-muted)"
              transform={`rotate(-90 14 ${padT + innerH / 2})`}
            >
              Signal (dBm)
            </text>

            {/* Baseline */}
            <line
              x1={padL}
              y1={baseY}
              x2={width - padR}
              y2={baseY}
              stroke="var(--border-strong)"
              strokeWidth="1"
            />

            {/* Channel vertical ticks & X-axis labels */}
            {ticks.map((ch) => {
              const cx = xForFreq(channelToFreq(band, ch));
              const isPreferred24 =
                band === "2.4GHz" && (ch === 1 || ch === 6 || ch === 11);
              return (
                <g key={ch}>
                  <line
                    x1={cx}
                    y1={padT}
                    x2={cx}
                    y2={baseY + 4}
                    stroke={gridColor}
                    strokeOpacity={isPreferred24 ? 0.9 : 0.45}
                    strokeWidth="1"
                  />
                  <text
                    x={cx}
                    y={baseY + 18}
                    textAnchor="middle"
                    fontSize={isPreferred24 ? "11" : "10"}
                    fontWeight={isPreferred24 ? "700" : "500"}
                    className="font-mono-tabular"
                    fill={
                      isPreferred24
                        ? "var(--accent-text)"
                        : "var(--text-muted)"
                    }
                  >
                    {ch}
                  </text>
                </g>
              );
            })}

            <text
              x={padL + innerW / 2}
              y={height - 6}
              textAnchor="middle"
              fontSize="10"
              fill="var(--text-muted)"
            >
              {band === "2.4GHz"
                ? "2.4 GHz Channels (Non-overlapping: 1, 6, 11)"
                : "5 GHz Channels (UNII-1: 36–48 · DFS: 52–144 · UNII-3: 149–161)"}
            </text>

            {/* AP Spectrum Curves */}
            {bandAps.map((ap) => {
              const color = colorForAp(ap);
              const isRepeater = ap.ownership === "owned_repeater";
              const isOwned = ap.ownership !== "neighbor";
              const isHovered = activeBssid === ap.bssid;
              const isDimmed = activeBssid !== null && !isHovered;
              const pathD = buildCurvePath(ap);
              const labelX = xForFreq(channelToFreq(band, ap.center_channel));
              const labelY = Math.max(padT + 12, yForDbm(ap.rssi_dbm) - 6);

              return (
                <g
                  key={ap.bssid}
                  tabIndex={0}
                  role="button"
                  aria-label={`${ap.ssid} (${ap.bssid}), channel ${ap.channel}, ${ap.channel_width_mhz} MHz, ${ap.rssi_dbm} dBm`}
                  className="cursor-pointer outline-none"
                  opacity={isDimmed ? 0.35 : 1}
                  onMouseEnter={() => setActiveBssid(ap.bssid)}
                  onFocus={() => setActiveBssid(ap.bssid)}
                  onBlur={() =>
                    setActiveBssid((cur) => (cur === ap.bssid ? null : cur))
                  }
                >
                  <path
                    d={pathD}
                    fill={color}
                    fillOpacity={
                      isHovered ? 0.32 : isRepeater ? 0.16 : isOwned ? 0.22 : 0.11
                    }
                    stroke={color}
                    strokeWidth={isHovered ? 2.8 : isOwned ? 2.3 : 1.4}
                    strokeDasharray={
                      isRepeater
                        ? "6 3"
                        : isOwned || isHovered
                          ? undefined
                          : "4 2"
                    }
                  />
                  <text
                    x={labelX}
                    y={labelY}
                    textAnchor="middle"
                    fontSize={isOwned ? "11" : "10"}
                    fontWeight={isOwned || isHovered ? "700" : "500"}
                    fill={color}
                  >
                    {ap.ssid.length > 16
                      ? `${ap.ssid.slice(0, 15)}…`
                      : ap.ssid}
                  </text>
                </g>
              );
            })}
          </svg>
        )}
      </div>
    </div>
  );
}
