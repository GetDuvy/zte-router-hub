import { useMemo, useState } from "react";
import type { ThemePreference, WifiAccessPoint } from "../types/api";
import { formatTimestamp } from "../utils/format";

export interface WifiRssiHistorySample {
  timestampMs: number;
  timestampIso: string;
  rssiByBssid: Record<string, number>;
}

interface WifiSignalTimelineChartProps {
  history: WifiRssiHistorySample[];
  accessPoints: WifiAccessPoint[];
  band: "2.4GHz" | "5GHz";
  pinnedBssids: string[];
  onTogglePin: (bssid: string) => void;
  theme: ThemePreference;
}

const SERIES_COLORS_DARK = [
  "#2dd4a3",
  "#38bdf8",
  "#f59e0b",
  "#fb7185",
  "#a78bfa",
  "#fb923c",
  "#e879f9",
  "#34d399",
];

const SERIES_COLORS_LIGHT = [
  "#09634a",
  "#0284c7",
  "#b45309",
  "#be123c",
  "#6d28d9",
  "#c2410c",
  "#a21caf",
  "#047857",
];

export function WifiSignalTimelineChart({
  history,
  accessPoints,
  band,
  pinnedBssids,
  onTogglePin,
  theme,
}: WifiSignalTimelineChartProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  const width = 900;
  const height = 220;
  const padL = 50;
  const padR = 20;
  const padT = 18;
  const padB = 30;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;
  const minDbm = -100;
  const maxDbm = -30;

  const bandAps = useMemo(
    () => accessPoints.filter((ap) => ap.band === band),
    [accessPoints, band],
  );

  const palette =
    theme === "dark" ? SERIES_COLORS_DARK : SERIES_COLORS_LIGHT;

  const colorByBssid = useMemo(() => {
    const map: Record<string, string> = {};
    bandAps.forEach((ap, idx) => {
      if (ap.ownership !== "neighbor") {
        map[ap.bssid] =
          ap.owner_role === "secondary_ap" ? palette[1] : palette[0];
      } else {
        map[ap.bssid] = palette[2 + (idx % (palette.length - 2))];
      }
    });
    return map;
  }, [bandAps, palette]);

  const pinnedInBand = useMemo(
    () => bandAps.filter((ap) => pinnedBssids.includes(ap.bssid)),
    [bandAps, pinnedBssids],
  );

  const windowSamples = useMemo(() => history.slice(-60), [history]);
  const minTs = windowSamples[0]?.timestampMs ?? 0;
  const maxTs = windowSamples[windowSamples.length - 1]?.timestampMs ?? 1;
  const spanMs = Math.max(10_000, maxTs - minTs);

  const xForSample = (idx: number, tsMs: number) => {
    if (windowSamples.length <= 1) return padL + innerW;
    if (maxTs > minTs) {
      return padL + ((tsMs - minTs) / spanMs) * innerW;
    }
    return padL + (idx / (windowSamples.length - 1)) * innerW;
  };

  const yForDbm = (dbm: number) => {
    const clamped = Math.max(minDbm, Math.min(maxDbm, dbm));
    const ratio = (clamped - minDbm) / (maxDbm - minDbm);
    return padT + innerH - ratio * innerH;
  };

  const activeSample =
    hoverIdx !== null && windowSamples[hoverIdx] ? windowSamples[hoverIdx] : null;
  const hoverX =
    activeSample && hoverIdx !== null
      ? xForSample(hoverIdx, activeSample.timestampMs)
      : null;

  const gridColor =
    theme === "dark" ? "rgba(45, 212, 163, 0.14)" : "rgba(11, 61, 46, 0.12)";

  return (
    <div className="flex flex-col gap-3">
      {/* Pin checkboxes */}
      <div className="flex flex-wrap items-center gap-2">
        <span
          className="text-xs font-medium mr-1"
          style={{ color: "var(--text-muted)" }}
        >
          Pin BSSIDs ({band}):
        </span>
        {bandAps.map((ap) => {
          const checked = pinnedBssids.includes(ap.bssid);
          const color = colorByBssid[ap.bssid] ?? palette[0];
          return (
            <label
              key={ap.bssid}
              className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] cursor-pointer select-none"
              style={{
                backgroundColor: checked
                  ? "var(--bg-surface-elevated)"
                  : "var(--bg-surface-subtle)",
                border: checked
                  ? `1px solid ${color}`
                  : "1px solid var(--border-hairline)",
                color: checked ? "var(--text-primary)" : "var(--text-muted)",
              }}
            >
              <input
                type="checkbox"
                checked={checked}
                onChange={() => onTogglePin(ap.bssid)}
                className="sr-only"
              />
              <span
                className="w-2.5 h-2.5 rounded-full inline-block shrink-0"
                style={{
                  backgroundColor: checked ? color : "transparent",
                  border: `2px solid ${color}`,
                }}
                aria-hidden="true"
              />
              <span className="font-medium truncate max-w-[140px]">
                {ap.ssid}
              </span>
              <span className="font-mono-tabular opacity-80">
                {ap.rssi_dbm} dBm
              </span>
            </label>
          );
        })}
      </div>

      {/* Timeline SVG */}
      <div
        className="relative rounded-xl overflow-hidden"
        style={{
          backgroundColor: "var(--bg-surface-subtle)",
          border: "1px solid var(--border-hairline)",
        }}
      >
        <div
          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 border-b text-[11px] font-mono-tabular"
          style={{ borderColor: "var(--border-hairline)", color: "var(--text-muted)" }}
        >
          <span>
            {activeSample
              ? `Sample @ ${formatTimestamp(activeSample.timestampIso)}`
              : `Rolling 120s Signal Window (${windowSamples.length} scan${windowSamples.length === 1 ? "" : "s"})`}
          </span>
          <div className="flex flex-wrap items-center gap-3">
            {pinnedInBand.map((ap) => {
              const rssi = activeSample
                ? activeSample.rssiByBssid[ap.bssid]
                : ap.rssi_dbm;
              return (
                <span key={ap.bssid} className="inline-flex items-center gap-1">
                  <span
                    className="w-2 h-2 rounded-full inline-block"
                    style={{ backgroundColor: colorByBssid[ap.bssid] }}
                    aria-hidden="true"
                  />
                  <span style={{ color: "var(--text-secondary)" }}>
                    {ap.ssid}:
                  </span>
                  <strong style={{ color: "var(--text-primary)" }}>
                    {rssi !== undefined ? `${rssi} dBm` : "—"}
                  </strong>
                </span>
              );
            })}
          </div>
        </div>

        {windowSamples.length < 2 ? (
          <div
            className="h-[190px] flex items-center justify-center text-xs font-mono-tabular px-4 text-center"
            style={{ color: "var(--text-muted)" }}
          >
            Enable Live Auto-Scan (5s / 10s) or click Scan Now again to plot rolling RSSI over time.
          </div>
        ) : (
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full h-[210px] block select-none"
            role="img"
            aria-label={`Rolling ${band} RSSI time-series graph`}
            onMouseLeave={() => setHoverIdx(null)}
            onMouseMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const relX = Math.max(
                0,
                Math.min(1, (e.clientX - rect.left - (padL / width) * rect.width) / ((innerW / width) * rect.width)),
              );
              const idx = Math.round(relX * (windowSamples.length - 1));
              setHoverIdx(idx);
            }}
          >
            {[-90, -80, -70, -60, -50, -40, -30].map((dbm) => {
              const y = yForDbm(dbm);
              return (
                <g key={dbm}>
                  <line
                    x1={padL}
                    y1={y}
                    x2={width - padR}
                    y2={y}
                    stroke={gridColor}
                    strokeDasharray="2 3"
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

            {pinnedInBand.map((ap) => {
              const pts: Array<{ x: number; y: number }> = [];
              windowSamples.forEach((sample, idx) => {
                const val = sample.rssiByBssid[ap.bssid];
                if (typeof val === "number") {
                  pts.push({
                    x: xForSample(idx, sample.timestampMs),
                    y: yForDbm(val),
                  });
                }
              });
              if (pts.length === 0) return null;
              const d = pts
                .map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
                .join(" ");
              const color = colorByBssid[ap.bssid] ?? palette[0];
              const isOwned = ap.ownership !== "neighbor";
              return (
                <g key={ap.bssid}>
                  {pts.length >= 2 && (
                    <path
                      d={d}
                      fill="none"
                      stroke={color}
                      strokeWidth={isOwned ? 2.4 : 1.7}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  )}
                  {pts.map((p, i) => (
                    <circle
                      key={i}
                      cx={p.x}
                      cy={p.y}
                      r={isOwned ? 2.8 : 2.1}
                      fill={color}
                    />
                  ))}
                </g>
              );
            })}

            {hoverX !== null && activeSample && (
              <line
                x1={hoverX}
                y1={padT}
                x2={hoverX}
                y2={padT + innerH}
                stroke="var(--accent-text)"
                strokeOpacity="0.45"
                strokeWidth="1"
              />
            )}

            {/* Start / End timestamps */}
            <text
              x={padL}
              y={height - 8}
              textAnchor="start"
              fontSize="10"
              className="font-mono-tabular"
              fill="var(--text-muted)"
            >
              {formatTimestamp(windowSamples[0]?.timestampIso ?? null)}
            </text>
            <text
              x={width - padR}
              y={height - 8}
              textAnchor="end"
              fontSize="10"
              className="font-mono-tabular"
              fill="var(--text-muted)"
            >
              {formatTimestamp(
                windowSamples[windowSamples.length - 1]?.timestampIso ?? null,
              )}
            </text>
          </svg>
        )}
      </div>
    </div>
  );
}
