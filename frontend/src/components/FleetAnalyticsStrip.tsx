import { useState } from "react";
import type { ConnectedDevice, RouterStatus, ThemePreference } from "../types/api";

interface FleetAnalyticsStripProps {
  devices: ConnectedDevice[];
  routers: RouterStatus[];
  theme: ThemePreference;
  compact?: boolean;
  activeBandFilter?: string;
  activeRouterFilter?: string;
  onSelectBand?: (band: string) => void;
  onSelectRouter?: (routerId: string) => void;
}

interface BandSlice {
  id: "wifi_5" | "wifi_24" | "lan";
  label: string;
  count: number;
  color: string;
}

export function FleetAnalyticsStrip({
  devices,
  routers,
  theme,
  compact = false,
  activeBandFilter,
  activeRouterFilter,
  onSelectBand,
  onSelectRouter,
}: FleetAnalyticsStripProps) {
  const [hoveredBand, setHoveredBand] = useState<string | null>(null);

  const count5g = devices.filter((d) => d.connection_type === "wifi_5").length;
  const count24g = devices.filter((d) => d.connection_type === "wifi_24").length;
  const countLan = devices.filter((d) => d.connection_type === "lan").length;
  const total = devices.length;

  const slices: BandSlice[] = [
    {
      id: "wifi_5",
      label: "5 GHz",
      count: count5g,
      color: theme === "dark" ? "#2DD4A3" : "#09634A",
    },
    {
      id: "wifi_24",
      label: "2.4 GHz",
      count: count24g,
      color: theme === "dark" ? "#38BDF8" : "#0284C7",
    },
    {
      id: "lan",
      label: "Wired LAN",
      count: countLan,
      color: theme === "dark" ? "#86EFD2" : "#1A5643",
    },
  ];

  // Signal quality distribution
  const goodCount = devices.filter(
    (d) => d.connection_type !== "lan" && d.rssi_dbm != null && d.rssi_dbm >= -60,
  ).length;
  const fairCount = devices.filter(
    (d) =>
      d.connection_type !== "lan" &&
      d.rssi_dbm != null &&
      d.rssi_dbm < -60 &&
      d.rssi_dbm >= -72,
  ).length;
  const weakCount = devices.filter(
    (d) => d.connection_type !== "lan" && d.rssi_dbm != null && d.rssi_dbm < -72,
  ).length;

  // Donut geometry
  const size = compact ? 92 : 112;
  const stroke = compact ? 12 : 14;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;

  let cumulative = 0;
  const arcs = slices.map((slice) => {
    const frac = total > 0 ? slice.count / total : 0;
    const len = frac * circumference;
    const offset = -cumulative;
    cumulative += len;
    return {
      ...slice,
      frac,
      len,
      offset,
    };
  });

  const focusedSlice = hoveredBand
    ? arcs.find((a) => a.id === hoveredBand) ?? null
    : null;

  return (
    <section
      aria-label="Fleet analytics and distribution"
      className={`rounded-xl ${compact ? "p-3.5" : "p-4"} grid grid-cols-1 lg:grid-cols-12 gap-4 items-center`}
      style={{
        backgroundColor: "var(--bg-surface)",
        border: "1px solid var(--border-hairline)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      {/* Left: Connection Band Donut */}
      <div className="lg:col-span-5 flex items-center gap-4">
        <div className="relative shrink-0">
          <svg
            viewBox={`0 0 ${size} ${size}`}
            className={compact ? "w-[92px] h-[92px]" : "w-[112px] h-[112px]"}
            role="img"
            aria-label={`Connection band split: ${count5g} on 5 GHz, ${count24g} on 2.4 GHz, ${countLan} on Wired LAN`}
          >
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke="var(--bg-surface-subtle)"
              strokeWidth={stroke}
            />
            {total > 0 &&
              arcs.map((arc) => {
                if (arc.count === 0) return null;
                const isSelected = activeBandFilter === arc.id;
                const isHovered = hoveredBand === arc.id;
                return (
                  <circle
                    key={arc.id}
                    cx={size / 2}
                    cy={size / 2}
                    r={radius}
                    fill="none"
                    stroke={arc.color}
                    strokeWidth={isSelected || isHovered ? stroke + 2.5 : stroke}
                    strokeDasharray={`${Math.max(0, arc.len - 1.5)} ${circumference}`}
                    strokeDashoffset={arc.offset}
                    transform={`rotate(-90 ${size / 2} ${size / 2})`}
                    className={`gauge-arc ${onSelectBand ? "cursor-pointer" : ""}`}
                    onMouseEnter={() => setHoveredBand(arc.id)}
                    onMouseLeave={() => setHoveredBand(null)}
                    onClick={() => {
                      if (onSelectBand) {
                        onSelectBand(activeBandFilter === arc.id ? "all" : arc.id);
                      }
                    }}
                  />
                );
              })}

            <text
              x={size / 2}
              y={size / 2 - 4}
              textAnchor="middle"
              dominantBaseline="central"
              fill="var(--text-primary)"
              fontSize={compact ? "16" : "18"}
              fontWeight="700"
              className="font-mono-tabular pointer-events-none"
            >
              {focusedSlice ? focusedSlice.count : total}
            </text>
            <text
              x={size / 2}
              y={size / 2 + 12}
              textAnchor="middle"
              dominantBaseline="central"
              fill="var(--text-muted)"
              fontSize="9.5"
              className="font-mono-tabular pointer-events-none"
            >
              {focusedSlice ? focusedSlice.label : "clients"}
            </text>
          </svg>
        </div>

        <div className="flex-1 min-w-0 flex flex-col gap-1.5">
          <div
            className="text-xs font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            Band Split {onSelectBand ? "(click to filter)" : ""}
          </div>
          {arcs.map((arc) => {
            const pct = total > 0 ? Math.round(arc.frac * 100) : 0;
            const selected = activeBandFilter === arc.id;
            const interactive = Boolean(onSelectBand);
            const Tag = interactive ? "button" : "div";
            return (
              <Tag
                key={arc.id}
                {...(interactive
                  ? {
                      type: "button" as const,
                      onClick: () =>
                        onSelectBand?.(selected ? "all" : arc.id),
                    }
                  : {})}
                onMouseEnter={() => setHoveredBand(arc.id)}
                onMouseLeave={() => setHoveredBand(null)}
                className={`flex items-center justify-between gap-2 rounded-md px-2 py-1 text-xs text-left ${
                  interactive ? "cursor-pointer btn-press" : ""
                }`}
                style={{
                  backgroundColor: selected
                    ? "var(--accent-soft-bg)"
                    : "transparent",
                  border: selected
                    ? "1px solid var(--accent-soft-border)"
                    : "1px solid transparent",
                }}
              >
                <span className="inline-flex items-center gap-1.5 min-w-0">
                  <span
                    className="w-2.5 h-2.5 rounded-xs shrink-0"
                    style={{ backgroundColor: arc.color }}
                    aria-hidden="true"
                  />
                  <span
                    className="truncate"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    {arc.label}
                  </span>
                </span>
                <span
                  className="font-mono-tabular font-semibold shrink-0"
                  style={{ color: "var(--text-primary)" }}
                >
                  {arc.count}{" "}
                  <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                    ({pct}%)
                  </span>
                </span>
              </Tag>
            );
          })}
        </div>
      </div>

      {/* Right: Signal Health & Router Load Stacked Bars */}
      <div
        className="lg:col-span-7 flex flex-col gap-3.5 lg:pl-4 lg:border-l"
        style={{ borderColor: "var(--border-hairline)" }}
      >
        {/* RSSI Health Distribution */}
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span
              className="font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              Link Signal Quality
            </span>
            <span
              className="font-mono-tabular text-[11px] flex flex-wrap gap-x-2.5"
              style={{ color: "var(--text-muted)" }}
            >
              <span style={{ color: "var(--status-ok-text)" }}>
                ● {goodCount} Good
              </span>
              <span style={{ color: "var(--status-warn-text)" }}>
                ● {fairCount} Fair
              </span>
              <span style={{ color: "var(--status-err-text)" }}>
                ● {weakCount} Weak
              </span>
              <span>● {countLan} Wired</span>
            </span>
          </div>

          <div
            className="h-2.5 rounded-full overflow-hidden flex gap-0.5 p-0.5"
            style={{ backgroundColor: "var(--bg-surface-subtle)" }}
            role="img"
            aria-label={`Signal quality: ${goodCount} good, ${fairCount} fair, ${weakCount} weak, ${countLan} wired`}
          >
            {[
              { count: goodCount, color: "var(--status-ok-text)" },
              { count: fairCount, color: "var(--status-warn-text)" },
              { count: weakCount, color: "var(--status-err-text)" },
              { count: countLan, color: "var(--text-muted)" },
            ].map((seg, i) =>
              seg.count > 0 && total > 0 ? (
                <div
                  key={i}
                  className="h-full rounded-full gauge-arc"
                  style={{
                    width: `${(seg.count / total) * 100}%`,
                    backgroundColor: seg.color,
                  }}
                />
              ) : null,
            )}
          </div>
        </div>

        {/* Router Client Load Distribution */}
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span
              className="font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              Node Client Balance
            </span>
            <span
              className="font-mono-tabular text-[11px]"
              style={{ color: "var(--text-muted)" }}
            >
              {routers.length} active nodes
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {routers.map((r) => {
              const count = devices.filter((d) => d.router_id === r.router_id).length;
              const pct = total > 0 ? Math.round((count / total) * 100) : 0;
              const selected = activeRouterFilter === r.router_id;
              const interactive = Boolean(onSelectRouter);
              const Wrapper = interactive ? "button" : "div";

              return (
                <Wrapper
                  key={r.router_id}
                  {...(interactive
                    ? {
                        type: "button" as const,
                        onClick: () =>
                          onSelectRouter?.(selected ? "all" : r.router_id),
                      }
                    : {})}
                  className={`rounded-lg px-2.5 py-1.5 text-left flex flex-col gap-1 ${
                    interactive ? "cursor-pointer btn-press" : ""
                  }`}
                  style={{
                    backgroundColor: selected
                      ? "var(--accent-soft-bg)"
                      : "var(--bg-surface-subtle)",
                    border: selected
                      ? "1px solid var(--accent-soft-border)"
                      : "1px solid var(--border-hairline)",
                  }}
                >
                  <div className="flex items-center justify-between gap-2 text-[11px]">
                    <span
                      className="font-semibold truncate"
                      style={{ color: "var(--text-primary)" }}
                    >
                      {r.model} · {r.role === "primary_ont" ? "ONT" : "AP"}
                    </span>
                    <span
                      className="font-mono-tabular"
                      style={{ color: "var(--accent-text)" }}
                    >
                      {count} ({pct}%)
                    </span>
                  </div>
                  <div
                    className="h-1.5 rounded-full overflow-hidden"
                    style={{ backgroundColor: "var(--bg-surface)" }}
                  >
                    <div
                      className="h-full rounded-full gauge-arc"
                      style={{
                        width: `${pct}%`,
                        backgroundColor:
                          r.role === "primary_ont"
                            ? "var(--accent-primary)"
                            : theme === "dark"
                              ? "#38BDF8"
                              : "#0284C7",
                      }}
                    />
                  </div>
                </Wrapper>
              );
            })}
          </div>
        </div>
      </div>
    </section>
  );
}
