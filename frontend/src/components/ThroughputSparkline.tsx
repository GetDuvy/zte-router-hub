import { useId, useState } from "react";
import type { ThroughputSample, ThemePreference } from "../types/api";
import { formatBps, formatTimestamp } from "../utils/format";

interface ThroughputSparklineProps {
  samples: ThroughputSample[];
  currentRxBps: number;
  currentTxBps: number;
  theme: ThemePreference;
}

export function ThroughputSparkline({
  samples,
  currentRxBps,
  currentTxBps,
  theme,
}: ThroughputSparklineProps) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const uid = useId().replace(/:/g, "");
  const areaGradId = `rx-area-${uid}`;

  const width = 420;
  const height = 84;
  const padX = 4;
  const padY = 8;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const rxStroke = theme === "dark" ? "#2DD4A3" : "#09634A";
  const txStroke = theme === "dark" ? "#86EFD2" : "#0D9488";
  const gridColor =
    theme === "dark" ? "rgba(45, 212, 163, 0.12)" : "rgba(11, 61, 46, 0.1)";

  const valid = samples.slice(-60);
  const maxVal = Math.max(
    1_000_000,
    ...valid.map((s) => Math.max(s.rx_bps, s.tx_bps)),
  );

  const buildPath = (accessor: (s: ThroughputSample) => number) => {
    if (valid.length < 2) return "";
    return valid
      .map((s, i) => {
        const x = padX + (i / (valid.length - 1)) * innerW;
        const y = padY + innerH - (accessor(s) / maxVal) * innerH;
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  };

  const rxPath = buildPath((s) => s.rx_bps);
  const txPath = buildPath((s) => s.tx_bps);
  const rxArea =
    rxPath && valid.length >= 2
      ? `${rxPath} L${(padX + innerW).toFixed(1)},${(padY + innerH).toFixed(1)} L${padX},${(padY + innerH).toFixed(1)} Z`
      : "";

  const activeSample =
    hoverIdx !== null && valid[hoverIdx] ? valid[hoverIdx] : null;
  const displayRx = activeSample ? activeSample.rx_bps : currentRxBps;
  const displayTx = activeSample ? activeSample.tx_bps : currentTxBps;

  const hoverX =
    hoverIdx !== null && valid.length >= 2
      ? padX + (hoverIdx / (valid.length - 1)) * innerW
      : null;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-3 font-mono-tabular">
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-2.5 h-0.5 rounded-full inline-block"
              style={{ backgroundColor: rxStroke }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-muted)" }}>RX</span>
            <strong style={{ color: "var(--text-primary)" }}>
              {formatBps(displayRx)}
            </strong>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span
              className="w-2.5 h-0.5 rounded-full inline-block"
              style={{ backgroundColor: txStroke }}
              aria-hidden="true"
            />
            <span style={{ color: "var(--text-muted)" }}>TX</span>
            <strong style={{ color: "var(--text-primary)" }}>
              {formatBps(displayTx)}
            </strong>
          </span>
        </div>
        <span
          className="font-mono-tabular text-[11px]"
          style={{ color: "var(--text-muted)" }}
        >
          {activeSample
            ? formatTimestamp(activeSample.timestamp)
            : `${valid.length} / 60 samples (10s)`}
        </span>
      </div>

      {valid.length < 2 ? (
        <div
          className="h-[84px] rounded-lg px-4 flex items-center justify-center gap-3 text-xs font-mono-tabular"
          style={{
            backgroundColor: "var(--bg-surface-subtle)",
            border: "1px solid var(--border-hairline)",
            color: "var(--text-muted)",
          }}
        >
          <svg viewBox="0 0 84 26" className="w-16 h-6 shrink-0" aria-hidden="true">
            <path
              d="M2 16 H20 L27 6 L34 21 L41 11 L47 16 H82"
              fill="none"
              stroke="var(--border-strong)"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
            <path
              d="M2 16 H20 L27 6 L34 21 L41 11 L47 16 H82"
              fill="none"
              stroke="var(--accent-text)"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray="18 60"
              className="flow-dash-slow"
            />
          </svg>
          <span>Collecting 10s rolling throughput samples...</span>
        </div>
      ) : (
        <div
          className="relative rounded-lg overflow-hidden"
          style={{
            backgroundColor: "var(--bg-surface-subtle)",
            border: "1px solid var(--border-hairline)",
          }}
        >
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full h-[84px] block"
            role="img"
            aria-label={`Throughput sparkline: RX ${formatBps(displayRx)}, TX ${formatBps(displayTx)}`}
            onMouseLeave={() => setHoverIdx(null)}
            onMouseMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect();
              const rel = Math.max(
                0,
                Math.min(1, (e.clientX - rect.left) / rect.width),
              );
              const idx = Math.round(rel * (valid.length - 1));
              setHoverIdx(idx);
            }}
          >
            <defs>
              <linearGradient id={areaGradId} x1="0" y1={padY} x2="0" y2={padY + innerH} gradientUnits="userSpaceOnUse">
                <stop offset="0%" stopColor={rxStroke} stopOpacity={theme === "dark" ? 0.28 : 0.2} />
                <stop offset="100%" stopColor={rxStroke} stopOpacity="0.01" />
              </linearGradient>
            </defs>

            {/* Reference baseline grid lines */}
            <line
              x1={padX}
              y1={padY + innerH * 0.5}
              x2={width - padX}
              y2={padY + innerH * 0.5}
              stroke={gridColor}
              strokeDasharray="3 3"
              strokeWidth="1"
            />
            <line
              x1={padX}
              y1={padY + innerH}
              x2={width - padX}
              y2={padY + innerH}
              stroke={gridColor}
              strokeWidth="1"
            />

            {rxArea && (
              <path
                d={rxArea}
                fill={`url(#${areaGradId})`}
              />
            )}

            <path
              d={txPath}
              fill="none"
              stroke={txStroke}
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeDasharray="3 2"
            />

            <path
              d={rxPath}
              fill="none"
              stroke={rxStroke}
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />

            {hoverIdx === null && valid.length >= 2 && (
              <>
                <circle
                  cx={padX + innerW}
                  cy={padY + innerH - (valid[valid.length - 1].rx_bps / maxVal) * innerH}
                  r="5.5"
                  fill={rxStroke}
                  fillOpacity="0.24"
                  className="live-ring"
                />
                <circle
                  cx={padX + innerW}
                  cy={padY + innerH - (valid[valid.length - 1].rx_bps / maxVal) * innerH}
                  r="2.8"
                  fill={rxStroke}
                />
              </>
            )}

            {hoverX !== null && activeSample && (
              <>
                <line
                  x1={hoverX}
                  y1={padY}
                  x2={hoverX}
                  y2={height - padY}
                  stroke={rxStroke}
                  strokeOpacity="0.45"
                  strokeWidth="1"
                />
                <circle
                  cx={hoverX}
                  cy={padY + innerH - (activeSample.rx_bps / maxVal) * innerH}
                  r="3.2"
                  fill={rxStroke}
                />
                <circle
                  cx={hoverX}
                  cy={padY + innerH - (activeSample.tx_bps / maxVal) * innerH}
                  r="2.8"
                  fill={txStroke}
                />
              </>
            )}
          </svg>
        </div>
      )}
    </div>
  );
}
