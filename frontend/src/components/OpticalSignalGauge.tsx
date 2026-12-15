import { useId } from "react";
import type { PonMetrics } from "../types/api";

interface OpticalSignalGaugeProps {
  pon: PonMetrics;
  online: boolean;
  paused?: boolean;
}

/**
 * Calibrated GPON optical RX power bar (-30 dBm to -8 dBm) with semantic zones
 * and thermal readout, or Ethernet LAN Backhaul animated conduit for secondary APs.
 */
export function OpticalSignalGauge({
  pon,
  online,
  paused = false,
}: OpticalSignalGaugeProps) {
  const uid = useId().replace(/:/g, "");
  const gradId = `pon-zones-${uid}`;

  if (!pon.supported) {
    return (
      <div
        className="rounded-lg px-3 py-2.5 flex items-center justify-between gap-3"
        style={{
          backgroundColor: "var(--bg-surface-subtle)",
          border: "1px solid var(--border-hairline)",
        }}
      >
        <div className="flex items-center gap-2 min-w-0">
          <span
            className="text-[11px] font-mono-tabular font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            ONT
          </span>
          <svg
            viewBox="0 0 110 18"
            className="w-24 h-4 shrink-0"
            role="img"
            aria-label="Gigabit Ethernet LAN backhaul uplink"
          >
            <line
              x1="4"
              y1="9"
              x2="106"
              y2="9"
              stroke="var(--border-strong)"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
            <line
              x1="4"
              y1="9"
              x2="106"
              y2="9"
              stroke={online ? "var(--accent-text)" : "var(--status-err-text)"}
              strokeWidth="2.5"
              strokeLinecap="round"
              strokeDasharray="6 8"
              className={online && !paused ? "flow-dash" : "flow-paused"}
            />
            <circle cx="4" cy="9" r="3" fill="var(--accent-text)" />
            <circle
              cx="106"
              cy="9"
              r="3"
              fill={online ? "var(--accent-text)" : "var(--status-err-text)"}
            />
          </svg>
          <span
            className="text-[11px] font-mono-tabular font-semibold"
            style={{ color: "var(--text-secondary)" }}
          >
            AP
          </span>
        </div>
        <span
          className="text-[11px] font-mono-tabular"
          style={{ color: "var(--text-muted)" }}
        >
          Ethernet LAN Backhaul
        </span>
      </div>
    );
  }

  const minDbm = -30;
  const maxDbm = -8;
  const rx = pon.rx_power_dbm;
  const ratio =
    rx != null ? Math.min(1, Math.max(0, (rx - minDbm) / (maxDbm - minDbm))) : null;
  const markerX = ratio != null ? 10 + ratio * 300 : null;

  const temp = pon.temperature_c;
  const tempPct = temp != null ? Math.min(100, Math.max(0, (temp / 80) * 100)) : 0;

  return (
    <div
      className="rounded-lg px-3 py-2.5 flex flex-col gap-2"
      style={{
        backgroundColor: "var(--bg-surface-subtle)",
        border: "1px solid var(--border-hairline)",
      }}
    >
      <svg
        viewBox="0 0 320 42"
        className="w-full h-11 block"
        role="img"
        aria-label={
          rx != null
            ? `GPON optical RX power ${rx.toFixed(2)} dBm, signal health ${pon.signal_health}`
            : "GPON optical RX power unavailable"
        }
      >
        <defs>
          <linearGradient id={gradId} x1="10" y1="0" x2="310" y2="0" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="var(--status-err-border)" />
            <stop offset="9%" stopColor="var(--status-err-border)" />
            <stop offset="11%" stopColor="var(--status-warn-border)" />
            <stop offset="22%" stopColor="var(--status-warn-border)" />
            <stop offset="25%" stopColor="var(--accent-primary)" />
            <stop offset="80%" stopColor="var(--accent-primary)" />
            <stop offset="83%" stopColor="var(--status-warn-border)" />
            <stop offset="100%" stopColor="var(--status-warn-border)" />
          </linearGradient>
        </defs>

        {/* Optimal zone highlight pill behind track */}
        <rect
          x="78"
          y="9"
          width="177"
          height="12"
          rx="3"
          fill="var(--accent-soft-bg)"
        />

        {/* Calibrated multi-zone bar */}
        <rect
          x="10"
          y="12"
          width="300"
          height="6"
          rx="3"
          fill={`url(#${gradId})`}
          fillOpacity="0.88"
        />

        {/* Tick marks */}
        {[-30, -25, -18, -12, -8].map((tick) => {
          const x = 10 + ((tick - minDbm) / (maxDbm - minDbm)) * 300;
          return (
            <g key={tick}>
              <line
                x1={x}
                y1="20"
                x2={x}
                y2="24"
                stroke="var(--border-strong)"
                strokeWidth="1"
              />
              <text
                x={x}
                y="35"
                textAnchor={tick === -30 ? "start" : tick === -8 ? "end" : "middle"}
                fill="var(--text-muted)"
                fontSize="9.5"
                className="font-mono-tabular"
              >
                {tick}
              </text>
            </g>
          );
        })}

        <text
          x="166"
          y="7"
          textAnchor="middle"
          fill="var(--accent-text)"
          fontSize="8.5"
          fontWeight="600"
          className="font-mono-tabular"
        >
          OPTIMAL (-25 to -12 dBm)
        </text>

        {/* Animated optical marker */}
        {markerX != null && (
          <g
            transform={`translate(${markerX.toFixed(1)}, 15)`}
            className="gauge-needle"
          >
            <circle
              cx="0"
              cy="0"
              r="7.5"
              fill="var(--accent-text)"
              fillOpacity="0.22"
              className={online && !paused ? "live-ring" : ""}
            />
            <polygon
              points="0,-6 5,0 0,6 -5,0"
              fill="var(--text-primary)"
              stroke="var(--accent-primary)"
              strokeWidth="1.8"
            />
          </g>
        )}
      </svg>

      {temp != null && (
        <div className="flex items-center justify-between gap-3 text-[11px] font-mono-tabular">
          <span style={{ color: "var(--text-muted)" }}>Laser Thermal</span>
          <div className="flex items-center gap-2 flex-1 max-w-[180px]">
            <div
              className="h-1.5 flex-1 rounded-full overflow-hidden"
              style={{ backgroundColor: "var(--bg-surface)" }}
            >
              <div
                className="h-full rounded-full gauge-arc"
                style={{
                  width: `${tempPct}%`,
                  backgroundColor:
                    temp >= 65
                      ? "var(--status-err-border)"
                      : temp >= 55
                        ? "var(--status-warn-border)"
                        : "var(--accent-primary)",
                }}
              />
            </div>
            <span style={{ color: "var(--text-secondary)" }}>
              {temp.toFixed(1)} °C
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
