import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Lock,
  Network,
  Pause,
  Play,
  Radio,
  RefreshCw,
  Router,
  ShieldCheck,
  Wifi,
  Zap,
} from "lucide-react";
import { api } from "../api/client";
import type {
  AuditFinding,
  MergedDeviceList,
  NetworkHealthAuditResponse,
  RouterStatus,
  SuggestedFix,
  ThemePreference,
} from "../types/api";
import { ConfirmWriteDialog } from "../components/ConfirmWriteDialog";
import { FleetAnalyticsStrip } from "../components/FleetAnalyticsStrip";
import { OpticalSignalGauge } from "../components/OpticalSignalGauge";
import { ResourceRadialGauges } from "../components/ResourceRadialGauges";
import { StatusPill } from "../components/StatusPill";
import { CardSkeleton } from "../components/Skeleton";
import { ThroughputSparkline } from "../components/ThroughputSparkline";
import { ZteRouterIllustration } from "../components/ZteRouterIllustration";
import { formatBps, formatBytes, formatUptime } from "../utils/format";

interface OverviewViewProps {
  routers: RouterStatus[];
  devices: MergedDeviceList | null;
  loading: boolean;
  theme: ThemePreference;
  pollingPaused?: boolean;
  onNavigateDevices: () => void;
  onNavigateTopology?: () => void;
  onUpdated?: () => Promise<void>;
}

function healthTone(
  health: RouterStatus["pon"]["signal_health"],
): "ok" | "warn" | "err" | "neutral" {
  switch (health) {
    case "optimal":
      return "ok";
    case "warning":
      return "warn";
    case "critical":
      return "err";
    default:
      return "neutral";
  }
}

function severityTone(
  severity: AuditFinding["severity"],
): "ok" | "warn" | "err" | "neutral" {
  switch (severity) {
    case "high":
      return "err";
    case "medium":
      return "warn";
    case "low":
      return "neutral";
    default:
      return "ok";
  }
}

export function OverviewView({
  routers,
  devices,
  loading,
  theme,
  pollingPaused = false,
  onNavigateDevices,
  onNavigateTopology,
  onUpdated,
}: OverviewViewProps) {
  const [auditReport, setAuditReport] = useState<NetworkHealthAuditResponse | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [flowPaused, setFlowPaused] = useState(false);
  const [pendingFix, setPendingFix] = useState<{
    finding: AuditFinding;
    fix: SuggestedFix;
  } | null>(null);

  const flowAnimating = !pollingPaused && !flowPaused;

  const loadHealthAudit = useCallback(async () => {
    if (routers.length === 0) return;
    setAuditLoading(true);
    try {
      const report = await api.getNetworkHealthAudit();
      setAuditReport(report);
    } catch {
      // non-fatal on overview
    } finally {
      setAuditLoading(false);
    }
  }, [routers.length]);

  useEffect(() => {
    void loadHealthAudit();
  }, [loadHealthAudit]);

  if (loading && routers.length === 0) {
    return (
      <div className="flex flex-col gap-5">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <CardSkeleton />
          <CardSkeleton />
        </div>
      </div>
    );
  }

  const primary = routers.find((r) => r.role === "primary_ont") ?? routers[0];
  const secondary =
    routers.find((r) => r.role === "secondary_ap") ?? routers[1];

  const allDevices = devices?.devices ?? [];
  const count5g = allDevices.filter((d) => d.connection_type === "wifi_5").length;
  const count24g = allDevices.filter((d) => d.connection_type === "wifi_24").length;
  const countLan = allDevices.filter((d) => d.connection_type === "lan").length;
  const combinedRx = routers.reduce((acc, r) => acc + r.rx_bps, 0);
  const combinedTx = routers.reduce((acc, r) => acc + r.tx_bps, 0);

  const anyLocked = routers.some((r) => r.session.state === "locked");
  const anyPaused = routers.some((r) => r.session.paused);
  const anyError = routers.some((r) => r.session.state === "error");
  const topologyWarnings = routers
    .filter((r) => Boolean(r.topology_warning))
    .map((r) => ({ id: r.router_id, name: r.name, warning: r.topology_warning! }));

  return (
    <div className="flex flex-col gap-6">
      {/* Compact Topology Strip */}
      <section
        aria-label="Network topology"
        className="rounded-xl p-4 bg-horizon-grid"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
          <div className="flex items-center gap-2.5">
            <h2
              className="text-sm font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Mesh &amp; Optical Topology
            </h2>
            {onNavigateTopology && (
              <button
                type="button"
                onClick={onNavigateTopology}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-[11px] font-medium cursor-pointer btn-press"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--accent-text)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                <Network className="w-3 h-3" aria-hidden="true" />
                <span>Open Interactive Map</span>
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setFlowPaused((p) => !p)}
              disabled={pollingPaused}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-medium cursor-pointer disabled:opacity-50 btn-press"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
              title={
                pollingPaused
                  ? "Link flow animation paused while polling is paused"
                  : flowPaused
                    ? "Resume link flow animation"
                    : "Pause link flow animation"
              }
            >
              {flowAnimating ? (
                <Pause className="w-3 h-3" aria-hidden="true" />
              ) : (
                <Play className="w-3 h-3" aria-hidden="true" />
              )}
              <span>{flowAnimating ? "Pause flow" : "Play flow"}</span>
            </button>

            {topologyWarnings.length > 0 ? (
              <StatusPill
                tone="warn"
                icon={<AlertTriangle className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
              >
                Topology Warning: Double-DHCP Detected
              </StatusPill>
            ) : (
              <StatusPill
                tone="ok"
                icon={<CheckCircle2 className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
              >
                Single-DHCP Bridge Healthy
              </StatusPill>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 sm:gap-3 text-xs">
          {/* GPON Fiber Node */}
          <div
            className="inline-flex items-center gap-2 rounded-lg px-3 py-2 font-medium"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-primary)",
            }}
          >
            <Zap
              className="w-3.5 h-3.5"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>GPON Fiber</span>
            {primary?.pon.supported && primary.pon.rx_power_dbm != null && (
              <span
                className="font-mono-tabular"
                style={{ color: "var(--accent-text)" }}
              >
                {primary.pon.rx_power_dbm.toFixed(2)} dBm
              </span>
            )}
          </div>

          <svg viewBox="0 0 40 12" className="w-9 h-3 shrink-0" aria-hidden="true">
            <line
              x1="2"
              y1="6"
              x2="36"
              y2="6"
              stroke="var(--border-strong)"
              strokeWidth="2"
              strokeLinecap="round"
            />
            <line
              x1="2"
              y1="6"
              x2="36"
              y2="6"
              stroke="var(--accent-text)"
              strokeWidth="2"
              strokeDasharray="6 7"
              strokeLinecap="round"
              className={flowAnimating ? "flow-dash" : "flow-dash flow-paused"}
            />
            <polyline
              points="32,2.5 37,6 32,9.5"
              fill="none"
              stroke="var(--accent-text)"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>

          {/* Router 1 */}
          {primary && (
            <div
              className="inline-flex items-center gap-2.5 rounded-lg px-3 py-1.5"
              style={{
                backgroundColor: "var(--bg-surface-elevated)",
                border: "1px solid var(--accent-soft-border)",
                color: "var(--text-primary)",
              }}
            >
              <ZteRouterIllustration
                model={primary.model}
                role={primary.role}
                online={primary.online}
                ponHealth={primary.pon.signal_health}
                compact
              />
              <span
                className="w-2 h-2 rounded-full"
                style={{
                  backgroundColor: primary.online
                    ? "var(--accent-text)"
                    : "var(--status-err-text)",
                }}
                aria-hidden="true"
              />
              <span className="font-semibold">
                Router 1: {primary.model}
              </span>
              <span
                className="font-mono-tabular text-[11px]"
                style={{ color: "var(--text-muted)" }}
              >
                ONT · DHCP ON
              </span>
            </div>
          )}

          {secondary && (
            <>
              <div className="inline-flex items-center gap-1.5">
                <svg viewBox="0 0 28 12" className="w-6 h-3 shrink-0" aria-hidden="true">
                  <line
                    x1="2"
                    y1="6"
                    x2="26"
                    y2="6"
                    stroke="var(--border-strong)"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                  <line
                    x1="2"
                    y1="6"
                    x2="26"
                    y2="6"
                    stroke="var(--accent-text)"
                    strokeWidth="2"
                    strokeDasharray="5 7"
                    strokeLinecap="round"
                    className={flowAnimating ? "flow-dash" : "flow-dash flow-paused"}
                  />
                </svg>
                <span
                  className="font-mono-tabular text-[11px] px-2 py-0.5 rounded"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-muted)",
                    border: "1px solid var(--border-hairline)",
                  }}
                >
                  LAN Uplink
                </span>
                <svg viewBox="0 0 28 12" className="w-6 h-3 shrink-0" aria-hidden="true">
                  <line
                    x1="2"
                    y1="6"
                    x2="25"
                    y2="6"
                    stroke="var(--border-strong)"
                    strokeWidth="2"
                    strokeLinecap="round"
                  />
                  <line
                    x1="2"
                    y1="6"
                    x2="25"
                    y2="6"
                    stroke="var(--accent-text)"
                    strokeWidth="2"
                    strokeDasharray="5 7"
                    strokeLinecap="round"
                    className={flowAnimating ? "flow-dash" : "flow-dash flow-paused"}
                  />
                  <polyline
                    points="21,2.5 26,6 21,9.5"
                    fill="none"
                    stroke="var(--accent-text)"
                    strokeWidth="1.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </div>

              {/* Router 2 */}
              <div
                className="inline-flex items-center gap-2.5 rounded-lg px-3 py-1.5"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: secondary.topology_warning
                    ? "1px solid var(--status-warn-border)"
                    : "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                <ZteRouterIllustration
                  model={secondary.model}
                  role={secondary.role}
                  online={secondary.online}
                  compact
                />
                <span
                  className="w-2 h-2 rounded-full"
                  style={{
                    backgroundColor: secondary.online
                      ? "var(--accent-text)"
                      : "var(--status-err-text)",
                  }}
                  aria-hidden="true"
                />
                <span className="font-semibold">
                  Router 2: {secondary.model}
                </span>
                <span
                  className="font-mono-tabular text-[11px]"
                  style={{ color: "var(--text-muted)" }}
                >
                  AP · {secondary.dhcp_server_enabled ? "DHCP ON (!)" : "DHCP OFF"}
                </span>
              </div>
            </>
          )}
        </div>

        {topologyWarnings.map((w) => (
          <div
            key={w.id}
            className="mt-3 rounded-lg px-3 py-2 text-xs flex items-center gap-2"
            style={{
              backgroundColor: "var(--status-warn-bg)",
              border: "1px solid var(--status-warn-border)",
              color: "var(--status-warn-text)",
            }}
          >
            <AlertTriangle className="w-4 h-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
            <span>
              <strong>{w.name}:</strong> {w.warning}
            </span>
          </div>
        ))}
      </section>

      {/* KPI Summary Strip */}
      <section
        aria-label="Fleet summary metrics"
        className="grid grid-cols-2 lg:grid-cols-4 gap-3"
      >
        <button
          type="button"
          onClick={onNavigateDevices}
          className="text-left rounded-xl p-4 cursor-pointer card-interactive btn-press"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex items-center justify-between text-xs mb-1.5"
            style={{ color: "var(--text-muted)" }}
          >
            <span>Total Clients</span>
            <Wifi className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <div
            className="text-xl font-semibold font-mono-tabular"
            style={{ color: "var(--text-primary)" }}
          >
            {devices?.online_count ?? allDevices.length}
            <span
              className="text-xs font-normal ml-1.5"
              style={{ color: "var(--text-muted)" }}
            >
              / {devices?.total ?? allDevices.length} seen
            </span>
          </div>
        </button>

        <div
          className="rounded-xl p-4 card-interactive"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex items-center justify-between text-xs mb-1.5"
            style={{ color: "var(--text-muted)" }}
          >
            <span>Band Split</span>
            <Radio className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <div
            className="text-sm font-semibold font-mono-tabular flex flex-wrap gap-x-2.5 gap-y-0.5 pt-1"
            style={{ color: "var(--text-primary)" }}
          >
            <span>{count5g} 5GHz</span>
            <span style={{ color: "var(--text-muted)" }}>·</span>
            <span>{count24g} 2.4G</span>
            <span style={{ color: "var(--text-muted)" }}>·</span>
            <span>{countLan} LAN</span>
          </div>
          {allDevices.length > 0 && (
            <div
              className="h-1.5 rounded-full overflow-hidden flex gap-0.5 mt-2"
              style={{ backgroundColor: "var(--bg-surface-subtle)" }}
              aria-hidden="true"
            >
              {count5g > 0 && (
                <div
                  className="h-full rounded-full"
                  style={{
                    width: `${(count5g / allDevices.length) * 100}%`,
                    backgroundColor: "var(--accent-primary)",
                  }}
                />
              )}
              {count24g > 0 && (
                <div
                  className="h-full rounded-full"
                  style={{
                    width: `${(count24g / allDevices.length) * 100}%`,
                    backgroundColor: theme === "dark" ? "#38BDF8" : "#0284C7",
                  }}
                />
              )}
              {countLan > 0 && (
                <div
                  className="h-full rounded-full"
                  style={{
                    width: `${(countLan / allDevices.length) * 100}%`,
                    backgroundColor: "var(--text-muted)",
                  }}
                />
              )}
            </div>
          )}
        </div>

        <div
          className="rounded-xl p-4 card-interactive"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex items-center justify-between text-xs mb-1.5"
            style={{ color: "var(--text-muted)" }}
          >
            <span>Combined Throughput</span>
            <Network className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <div
            className="text-sm font-semibold font-mono-tabular pt-1"
            style={{ color: "var(--text-primary)" }}
          >
            <span style={{ color: "var(--accent-text)" }}>↓ {formatBps(combinedRx)}</span>
            <span className="mx-2" style={{ color: "var(--text-muted)" }}>
              /
            </span>
            <span>↑ {formatBps(combinedTx)}</span>
          </div>
        </div>

        <div
          className="rounded-xl p-4 card-interactive"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex items-center justify-between text-xs mb-1.5"
            style={{ color: "var(--text-muted)" }}
          >
            <span>Session Lock Health</span>
            <ShieldCheck className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <div className="pt-0.5">
            {anyLocked ? (
              <StatusPill tone="err" icon={<Lock className="w-3 h-3" aria-hidden="true" />}>
                Backoff Active
              </StatusPill>
            ) : anyPaused ? (
              <StatusPill tone="warn">Logged Out (Paused)</StatusPill>
            ) : anyError ? (
              <StatusPill tone="err">Session Error</StatusPill>
            ) : (
              <StatusPill tone="ok">Serialized · Ready</StatusPill>
            )}
          </div>
        </div>
      </section>

      {/* Fleet Analytics Strip */}
      {allDevices.length > 0 && (
        <FleetAnalyticsStrip
          devices={allDevices}
          routers={routers}
          theme={theme}
        />
      )}

      {/* Network Health & Conflict Auditor */}
      {auditReport && (
        <section
          aria-label="Network health and conflict auditor"
          className="rounded-xl p-5 flex flex-col gap-3.5"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <ShieldCheck
                className="w-4 h-4"
                style={{ color: "var(--accent-text)" }}
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <h2
                className="text-sm font-semibold m-0"
                style={{ color: "var(--text-primary)" }}
              >
                Network Health &amp; Conflict Audit
              </h2>
              <StatusPill tone={severityTone(auditReport.overall_status)} mono>
                {auditReport.overall_status.toUpperCase()}
              </StatusPill>
            </div>

            <button
              type="button"
              onClick={() => void loadHealthAudit()}
              disabled={auditLoading}
              className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer disabled:opacity-50 btn-press"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <RefreshCw
                className={`w-3 h-3 ${auditLoading ? "motion-safe:animate-spin" : ""}`}
                aria-hidden="true"
              />
              <span>Re-run Audit</span>
            </button>
          </div>

          <div className="flex flex-col gap-2">
            {auditReport.findings.map((finding) => (
              <div
                key={finding.id}
                className="rounded-lg px-3.5 py-2.5 flex flex-wrap items-start justify-between gap-3 text-xs"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                <div className="flex-1 min-w-[240px] flex flex-col gap-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusPill tone={severityTone(finding.severity)} mono>
                      {finding.severity.toUpperCase()}
                    </StatusPill>
                    <span
                      className="font-semibold"
                      style={{ color: "var(--text-primary)" }}
                    >
                      {finding.title}
                    </span>
                  </div>
                  <p className="m-0" style={{ color: "var(--text-secondary)" }}>
                    {finding.description}
                  </p>
                  <p
                    className="m-0 text-[11px]"
                    style={{ color: "var(--text-muted)" }}
                  >
                    Recommendation: {finding.recommendation}
                  </p>
                </div>

                {finding.suggested_fix && (
                  <button
                    type="button"
                    onClick={() =>
                      setPendingFix({ finding, fix: finding.suggested_fix! })
                    }
                    className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold shrink-0 cursor-pointer btn-press"
                    style={{
                      backgroundColor: "var(--accent-primary)",
                      color: "var(--accent-primary-ink)",
                    }}
                  >
                    <span>{finding.suggested_fix.label}</span>
                  </button>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Side-by-side Router Cards with Folder-Tabbed Silhouette */}
      <section aria-label="Managed routers" className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        {routers.map((router) => (
          <article key={router.router_id} className="flex flex-col">
            {/* Tactile Folder-Tab Header */}
            <div className="flex items-end justify-between gap-2">
              <div className="folder-tab-header">
                <Router
                  className="w-3.5 h-3.5"
                  style={{ color: "var(--accent-text)" }}
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
                <span
                  className="text-xs font-semibold tracking-tight"
                  style={{ color: "var(--text-primary)" }}
                >
                  {router.model}
                </span>
                <span
                  className="font-mono-tabular text-[11px]"
                  style={{ color: "var(--text-muted)" }}
                >
                  {router.role === "primary_ont" ? "Primary ONT" : "Secondary AP"}
                </span>
              </div>

              <div className="pb-1.5 pr-1 flex items-center gap-2">
                <span
                  className="font-mono-tabular text-[11px]"
                  style={{ color: "var(--text-muted)" }}
                >
                  {router.base_url.replace(/^https?:\/\//, "")}
                </span>
              </div>
            </div>

            {/* Folder Card Body */}
            <div className="folder-card-body p-5 flex flex-col gap-5">
              {/* Router Header Row with Hardware Illustration */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3.5 min-w-0">
                  <ZteRouterIllustration
                    model={router.model}
                    role={router.role}
                    online={router.online}
                    ponHealth={router.pon.signal_health}
                    className="w-20 h-14 shrink-0"
                  />
                  <div className="min-w-0">
                    <h2
                      className="text-base font-semibold tracking-tight m-0 truncate"
                      style={{ color: "var(--text-primary)" }}
                    >
                      {router.name}
                    </h2>
                    <p
                      className="text-xs font-mono-tabular mt-1 m-0"
                      style={{ color: "var(--text-muted)" }}
                    >
                      FW {router.firmware_version || "—"} · Uptime{" "}
                      {formatUptime(router.uptime_seconds)} · {router.connected_clients_count}{" "}
                      clients
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  {router.online ? (
                    <StatusPill
                      tone="ok"
                      icon={
                        <span
                          className="w-2 h-2 rounded-full inline-block"
                          style={{ backgroundColor: "var(--accent-text)" }}
                          aria-hidden="true"
                        />
                      }
                    >
                      Online
                    </StatusPill>
                  ) : (
                    <StatusPill tone="err">Offline</StatusPill>
                  )}
                </div>
              </div>

              {/* CPU / RAM radial gauges + WAN / Traffic tabular strip */}
              <div
                className="grid grid-cols-2 sm:grid-cols-4 gap-4 py-3 border-y items-center"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <ResourceRadialGauges
                  cpuPercent={router.cpu_percent}
                  ramPercent={router.ram_percent}
                />

                <div>
                  <div className="text-[11px] mb-1" style={{ color: "var(--text-muted)" }}>
                    WAN IP
                  </div>
                  <div
                    className="font-mono-tabular text-xs font-semibold truncate"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {router.wan_ip || "Bridge / AP"}
                  </div>
                  <div
                    className="font-mono-tabular text-[11px] mt-1"
                    style={{ color: "var(--text-muted)" }}
                  >
                    {router.wan_status || "LAN Uplink"}
                  </div>
                </div>

                <div>
                  <div className="text-[11px] mb-1" style={{ color: "var(--text-muted)" }}>
                    Session Total
                  </div>
                  <div
                    className="font-mono-tabular text-xs font-semibold"
                    style={{ color: "var(--text-primary)" }}
                  >
                    ↓ {formatBytes(router.rx_bytes)}
                  </div>
                  <div
                    className="font-mono-tabular text-[11px] mt-1"
                    style={{ color: "var(--text-muted)" }}
                  >
                    ↑ {formatBytes(router.tx_bytes)}
                  </div>
                </div>
              </div>

              {/* 10s Rolling Throughput Sparkline */}
              <ThroughputSparkline
                samples={router.history}
                currentRxBps={router.rx_bps}
                currentTxBps={router.tx_bps}
                theme={theme}
              />

              {/* GPON Optical Panel (or Ethernet AP Uplink state) */}
              <div
                className="pt-3 border-t flex flex-col gap-2.5"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span
                    className="text-xs font-semibold"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    GPON Optical Telemetry
                  </span>
                  {router.pon.supported ? (
                    <StatusPill tone={healthTone(router.pon.signal_health)} mono>
                      {router.pon.signal_health.toUpperCase()}
                      {router.pon.onu_state ? ` · ${router.pon.onu_state}` : ""}
                    </StatusPill>
                  ) : (
                    <StatusPill tone="neutral" mono>
                      Optical N/A
                    </StatusPill>
                  )}
                </div>

                <OpticalSignalGauge
                  pon={router.pon}
                  online={router.online}
                  paused={pollingPaused}
                />

                {router.pon.supported ? (
                  <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 m-0 font-mono-tabular text-xs">
                    <div>
                      <dt style={{ color: "var(--text-muted)" }}>RX Optical</dt>
                      <dd
                        className="m-0 font-semibold mt-0.5"
                        style={{ color: "var(--accent-text)" }}
                      >
                        {router.pon.rx_power_dbm != null
                          ? `${router.pon.rx_power_dbm.toFixed(2)} dBm`
                          : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt style={{ color: "var(--text-muted)" }}>TX Optical</dt>
                      <dd
                        className="m-0 font-semibold mt-0.5"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {router.pon.tx_power_dbm != null
                          ? `${router.pon.tx_power_dbm.toFixed(2)} dBm`
                          : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt style={{ color: "var(--text-muted)" }}>Laser Temp</dt>
                      <dd
                        className="m-0 font-semibold mt-0.5"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {router.pon.temperature_c != null
                          ? `${router.pon.temperature_c.toFixed(1)} °C`
                          : "—"}
                      </dd>
                    </div>
                    <div>
                      <dt style={{ color: "var(--text-muted)" }}>Supply / Bias</dt>
                      <dd
                        className="m-0 font-semibold mt-0.5"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {router.pon.voltage_v != null
                          ? `${router.pon.voltage_v.toFixed(2)} V`
                          : "—"}
                        {router.pon.bias_current_ma != null
                          ? ` · ${router.pon.bias_current_ma.toFixed(1)} mA`
                          : ""}
                      </dd>
                    </div>
                  </dl>
                ) : (
                  <div
                    className="text-xs font-mono-tabular py-1"
                    style={{ color: "var(--text-muted)" }}
                  >
                    Ethernet AP Uplink — Optical N/A
                  </div>
                )}
              </div>
            </div>
          </article>
        ))}
      </section>

      <ConfirmWriteDialog
        open={pendingFix !== null}
        onClose={() => setPendingFix(null)}
        title={pendingFix?.fix.label ?? "Apply Health Audit Fix"}
        subtitle={pendingFix?.finding.title}
        targetLabel={pendingFix?.fix.router_id ?? "router"}
        moduleName={pendingFix?.fix.module ?? "wifi"}
        actionLabel="Confirm & Apply Fix"
        previewFn={() =>
          pendingFix
            ? api.applySuggestedFix(pendingFix.fix, {
                dry_run: true,
                confirm: false,
              })
            : Promise.reject(new Error("No fix selected"))
        }
        applyFn={() =>
          pendingFix
            ? api.applySuggestedFix(pendingFix.fix, {
                dry_run: false,
                confirm: true,
              })
            : Promise.reject(new Error("No fix selected"))
        }
        onApplied={async () => {
          await loadHealthAudit();
          if (onUpdated) await onUpdated();
        }}
      />
    </div>
  );
}
