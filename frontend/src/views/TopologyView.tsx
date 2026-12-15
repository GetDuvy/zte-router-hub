import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  GitBranch,
  Laptop,
  ListTree,
  Network,
  Pause,
  Play,
  Radio,
  Router,
  ShieldAlert,
  ShieldCheck,
  Zap,
} from "lucide-react";
import { api } from "../api/client";
import type {
  NavSection,
  NetworkTopologyResponse,
  ThemePreference,
  TopologyEdge,
  TopologyNode,
} from "../types/api";
import { StatusPill } from "../components/StatusPill";
import { CardSkeleton } from "../components/Skeleton";
import { TopologyGraphSvg } from "../components/TopologyGraphSvg";
import { ZteRouterIllustration } from "../components/ZteRouterIllustration";

interface TopologyViewProps {
  onNavigate: (section: NavSection) => void;
  pollingPaused?: boolean;
  theme?: ThemePreference;
}

function edgeStrokeColor(edge: TopologyEdge): string {
  if (edge.link_type === "fiber") return "var(--accent-text)";
  if (edge.link_type === "lan_uplink" || edge.link_type === "lan") {
    return "var(--text-secondary)";
  }
  switch (edge.signal_quality) {
    case "good":
      return "var(--status-ok-text)";
    case "fair":
      return "var(--status-warn-text)";
    case "weak":
      return "var(--status-err-text)";
    default:
      return "var(--accent-text)";
  }
}

function qualityTone(
  q: TopologyNode["signal_quality"],
): "ok" | "warn" | "err" | "accent" | "neutral" {
  switch (q) {
    case "good":
      return "ok";
    case "fair":
      return "warn";
    case "weak":
      return "err";
    case "optical":
      return "accent";
    default:
      return "neutral";
  }
}

function bandTone(
  conn: TopologyNode["connection_type"],
): "accent" | "ok" | "neutral" {
  if (conn === "wifi_5") return "accent";
  if (conn === "wifi_24") return "ok";
  return "neutral";
}

export function TopologyView({
  onNavigate,
  pollingPaused = false,
  theme = "dark",
}: TopologyViewProps) {
  const [topology, setTopology] = useState<NetworkTopologyResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [trustBusy, setTrustBusy] = useState(false);
  const [viewMode, setViewMode] = useState<"map" | "tree">("map");
  const [flowPaused, setFlowPaused] = useState(false);

  const flowAnimating = !pollingPaused && !flowPaused;

  const loadTopology = useCallback(async () => {
    try {
      const data = await api.getTopology();
      setTopology(data);
      setError(null);
      setSelectedNodeId((prev) => prev ?? data.nodes[0]?.id ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load network topology.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTopology();
    const id = window.setInterval(() => {
      void loadTopology();
    }, 10000);
    return () => window.clearInterval(id);
  }, [loadTopology]);

  if (loading && !topology) {
    return (
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <div className="xl:col-span-2">
          <CardSkeleton />
        </div>
        <CardSkeleton />
      </div>
    );
  }

  const nodes = topology?.nodes ?? [];
  const edges = topology?.edges ?? [];
  const fiberNode = nodes.find((n) => n.kind === "fiber_wan");
  const primaryNode = nodes.find((n) => n.kind === "primary_ont");
  const secondaryNodes = nodes.filter((n) => n.kind === "secondary_ap");
  const clientNodes = nodes.filter((n) => n.kind === "client");
  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? primaryNode ?? null;

  const routerIdsWithClients = [
    ...(primaryNode?.router_id ? [primaryNode] : []),
    ...secondaryNodes,
  ];

  const handleToggleTrust = async (node: TopologyNode) => {
    if (!node.mac) return;
    setTrustBusy(true);
    try {
      await api.trustDevice(node.mac, !node.trusted);
      await loadTopology();
    } finally {
      setTrustBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-5">
      {error && (
        <div
          role="alert"
          className="rounded-xl px-4 py-3 text-xs"
          style={{
            backgroundColor: "var(--status-err-bg)",
            border: "1px solid var(--status-err-border)",
            color: "var(--status-err-text)",
          }}
        >
          {error}
        </div>
      )}

      {/* Legend & Summary Bar */}
      <section
        className="rounded-xl p-4 flex flex-wrap items-center justify-between gap-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <StatusPill tone="accent" mono>
            5 GHz ({topology?.summary.wifi_5 ?? 0})
          </StatusPill>
          <StatusPill tone="ok" mono>
            2.4 GHz ({topology?.summary.wifi_24 ?? 0})
          </StatusPill>
          <StatusPill tone="neutral" mono>
            Wired LAN ({topology?.summary.lan ?? 0})
          </StatusPill>
          {(topology?.summary.weak_signals ?? 0) > 0 && (
            <StatusPill tone="err" mono>
              Weak &lt; -72 dBm ({topology?.summary.weak_signals})
            </StatusPill>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
          <span>RSSI Quality:</span>
          <span style={{ color: "var(--status-ok-text)" }}>● Good (≥ -60 dBm)</span>
          <span style={{ color: "var(--status-warn-text)" }}>● Fair (-61..-72 dBm)</span>
          <span style={{ color: "var(--status-err-text)" }}>● Weak (&lt; -72 dBm)</span>

          <div
            className="inline-flex items-center rounded-lg p-0.5 ml-1"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
            }}
            role="group"
            aria-label="Topology display mode"
          >
            <button
              type="button"
              onClick={() => setViewMode("map")}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium cursor-pointer btn-press"
              style={{
                backgroundColor: viewMode === "map" ? "var(--accent-primary)" : "transparent",
                color: viewMode === "map" ? "var(--accent-primary-ink)" : "var(--text-secondary)",
              }}
            >
              <GitBranch className="w-3 h-3" aria-hidden="true" />
              <span>Visual Map</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode("tree")}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium cursor-pointer btn-press"
              style={{
                backgroundColor: viewMode === "tree" ? "var(--accent-primary)" : "transparent",
                color: viewMode === "tree" ? "var(--accent-primary-ink)" : "var(--text-secondary)",
              }}
            >
              <ListTree className="w-3 h-3" aria-hidden="true" />
              <span>Tree List</span>
            </button>
          </div>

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
                ? "Flow animation paused while polling is paused"
                : flowPaused
                  ? "Resume topology link animation"
                  : "Pause topology link animation"
            }
          >
            {flowAnimating ? (
              <Pause className="w-3 h-3" aria-hidden="true" />
            ) : (
              <Play className="w-3 h-3" aria-hidden="true" />
            )}
            <span>{flowAnimating ? "Pause flow" : "Play flow"}</span>
          </button>
        </div>
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5 items-start">
        {/* Visual Hierarchy: Interactive SVG Graph or Tree List */}
        {viewMode === "map" && topology ? (
          <section
            aria-label="Interactive network topology graph"
            className="xl:col-span-2 rounded-xl p-4 flex flex-col gap-3"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              boxShadow: "var(--shadow-card)",
            }}
          >
            <TopologyGraphSvg
              topology={topology}
              selectedNodeId={selectedNodeId}
              onSelectNode={setSelectedNodeId}
              flowAnimating={flowAnimating}
              theme={theme}
            />
          </section>
        ) : (
        <section
          aria-label="Interactive network topology tree"
          className="xl:col-span-2 rounded-xl p-5 flex flex-col gap-5"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          {/* Layer 1: Fiber WAN */}
          {fiberNode && (
            <div className="flex flex-col items-center gap-2">
              <button
                type="button"
                onClick={() => setSelectedNodeId(fiberNode.id)}
                className="rounded-xl px-4 py-2.5 flex items-center gap-2.5 text-xs cursor-pointer transition-colors"
                style={{
                  backgroundColor:
                    selectedNodeId === fiberNode.id
                      ? "var(--bg-surface-elevated)"
                      : "var(--bg-surface-subtle)",
                  border:
                    selectedNodeId === fiberNode.id
                      ? "1.5px solid var(--accent-primary)"
                      : "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                <Zap className="w-4 h-4" style={{ color: "var(--accent-text)" }} aria-hidden="true" />
                <div className="text-left">
                  <div className="font-semibold">{fiberNode.label}</div>
                  <div className="text-[11px] font-mono-tabular" style={{ color: "var(--text-muted)" }}>
                    {fiberNode.subtitle}
                  </div>
                </div>
              </button>
              <div
                className="w-0.5 h-5"
                style={{ backgroundColor: "var(--accent-soft-border)" }}
                aria-hidden="true"
              />
            </div>
          )}

          {/* Layer 2 & 3: Primary ONT -> Secondary APs + Attached Clients */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-5 items-start">
            {routerIdsWithClients.map((routerNode) => {
              const rid = routerNode.router_id!;
              const attached = clientNodes.filter((c) => c.router_id === rid);
              const uplinkEdge = edges.find((e) => e.target === routerNode.id);
              const isSelected = selectedNodeId === routerNode.id;

              return (
                <div
                  key={routerNode.id}
                  className="rounded-xl p-4 flex flex-col gap-3"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: isSelected
                      ? "1.5px solid var(--accent-primary)"
                      : "1px solid var(--border-hairline)",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setSelectedNodeId(routerNode.id)}
                    className="text-left flex items-start justify-between gap-2 cursor-pointer"
                  >
                    <div className="flex items-start gap-2.5 min-w-0">
                      <Router
                        className="w-4 h-4 mt-0.5 shrink-0"
                        style={{ color: "var(--accent-text)" }}
                        aria-hidden="true"
                      />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold truncate" style={{ color: "var(--text-primary)" }}>
                            {routerNode.label}
                          </span>
                          <span
                            className="w-2 h-2 rounded-full shrink-0"
                            style={{
                              backgroundColor: routerNode.online
                                ? "var(--accent-text)"
                                : "var(--status-err-text)",
                            }}
                          />
                        </div>
                        <div className="text-[11px] font-mono-tabular mt-0.5" style={{ color: "var(--text-muted)" }}>
                          {routerNode.subtitle}
                          {routerNode.ip ? ` · ${routerNode.ip}` : ""}
                        </div>
                      </div>
                    </div>

                    {uplinkEdge && (
                      <StatusPill tone="neutral" mono>
                        {uplinkEdge.label}
                      </StatusPill>
                    )}
                  </button>

                  {/* Client Branches */}
                  <div
                    className="pl-3 border-l-2 flex flex-col gap-2"
                    style={{ borderColor: "var(--border-hairline)" }}
                  >
                    {attached.length === 0 ? (
                      <div className="text-[11px] py-2" style={{ color: "var(--text-muted)" }}>
                        No active clients attached to this node.
                      </div>
                    ) : (
                      attached.map((client) => {
                        const edge = edges.find((e) => e.target === client.id);
                        const cSelected = selectedNodeId === client.id;
                        const linkColor = edge ? edgeStrokeColor(edge) : "var(--border-hairline)";
                        return (
                          <button
                            key={client.id}
                            type="button"
                            onClick={() => setSelectedNodeId(client.id)}
                            className="text-left rounded-lg px-3 py-2 flex items-center justify-between gap-2 cursor-pointer transition-colors"
                            style={{
                              backgroundColor: cSelected
                                ? "var(--bg-surface-elevated)"
                                : "var(--bg-surface)",
                              border: cSelected
                                ? "1.5px solid var(--accent-primary)"
                                : `1px solid ${linkColor}`,
                              opacity: client.online ? 1 : 0.65,
                            }}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <span
                                className="w-2 h-2 rounded-full shrink-0"
                                style={{ backgroundColor: linkColor }}
                                aria-hidden="true"
                              />
                              <div className="min-w-0">
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className="text-xs font-semibold truncate"
                                    style={{ color: "var(--text-primary)" }}
                                  >
                                    {client.label}
                                  </span>
                                  {client.trusted === false && (
                                    <ShieldAlert
                                      className="w-3 h-3 shrink-0"
                                      style={{ color: "var(--status-warn-text)" }}
                                      aria-label="Untrusted device"
                                    />
                                  )}
                                </div>
                                <div
                                  className="text-[11px] font-mono-tabular truncate"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  {client.ip || client.mac}
                                  {client.vendor ? ` · ${client.vendor}` : ""}
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-1.5 shrink-0">
                              <StatusPill tone={bandTone(client.connection_type)} mono>
                                {client.band ?? "LAN"}
                              </StatusPill>
                              {client.rssi_dbm != null && (
                                <StatusPill tone={qualityTone(client.signal_quality)} mono>
                                  {client.rssi_dbm} dBm
                                </StatusPill>
                              )}
                            </div>
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
        )}

        {/* Node Inspector Panel */}
        <aside
          aria-label="Selected node details"
          className="rounded-xl p-5 flex flex-col gap-4 sticky top-20"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold m-0" style={{ color: "var(--text-primary)" }}>
              Node Inspector
            </h2>
            {selectedNode && (
              <StatusPill tone={qualityTone(selectedNode.signal_quality)} mono>
                {selectedNode.kind.replace("_", " ")}
              </StatusPill>
            )}
          </div>

          {!selectedNode ? (
            <p className="text-xs m-0" style={{ color: "var(--text-muted)" }}>
              Click any node in the topology tree to inspect link quality and jump to controls.
            </p>
          ) : (
            <>
              <div>
                {(selectedNode.kind === "primary_ont" || selectedNode.kind === "secondary_ap") && (
                  <div className="mb-3 flex justify-center rounded-lg py-2 bg-horizon-grid" style={{ backgroundColor: "var(--bg-surface-subtle)", border: "1px solid var(--border-hairline)" }}>
                    <ZteRouterIllustration
                      model={selectedNode.model ?? (selectedNode.kind === "primary_ont" ? "F6600P" : "F670L")}
                      role={selectedNode.kind === "primary_ont" ? "primary_ont" : "secondary_ap"}
                      online={selectedNode.online}
                    />
                  </div>
                )}

                <div className="text-base font-semibold" style={{ color: "var(--text-primary)" }}>
                  {selectedNode.label}
                </div>
                <div className="text-xs font-mono-tabular mt-1" style={{ color: "var(--text-muted)" }}>
                  {selectedNode.subtitle}
                </div>

                {selectedNode.kind === "client" && selectedNode.rssi_dbm != null && (
                  <div className="mt-3 flex flex-col gap-1">
                    <div className="flex items-center justify-between text-[11px] font-mono-tabular">
                      <span style={{ color: "var(--text-muted)" }}>RSSI Strength</span>
                      <span style={{ color: "var(--text-primary)" }}>
                        {selectedNode.rssi_dbm} dBm
                      </span>
                    </div>
                    <div
                      className="h-1.5 rounded-full overflow-hidden"
                      style={{ backgroundColor: "var(--bg-surface-subtle)" }}
                    >
                      <div
                        className="h-full rounded-full gauge-arc"
                        style={{
                          width: `${Math.min(100, Math.max(8, ((selectedNode.rssi_dbm + 95) / 60) * 100))}%`,
                          backgroundColor:
                            selectedNode.signal_quality === "weak"
                              ? "var(--status-err-text)"
                              : selectedNode.signal_quality === "fair"
                                ? "var(--status-warn-text)"
                                : "var(--status-ok-text)",
                        }}
                      />
                    </div>
                  </div>
                )}
              </div>

              <dl className="grid grid-cols-2 gap-3 m-0 text-xs font-mono-tabular py-3 border-y" style={{ borderColor: "var(--border-hairline)" }}>
                {selectedNode.ip && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>IP Address</dt>
                    <dd className="m-0 font-semibold mt-0.5">{selectedNode.ip}</dd>
                  </div>
                )}
                {selectedNode.mac && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>MAC</dt>
                    <dd className="m-0 font-semibold mt-0.5">{selectedNode.mac}</dd>
                  </div>
                )}
                {selectedNode.vendor && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>Vendor (OUI)</dt>
                    <dd className="m-0 font-semibold mt-0.5">{selectedNode.vendor}</dd>
                  </div>
                )}
                {selectedNode.ssid && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>SSID</dt>
                    <dd className="m-0 font-semibold mt-0.5">{selectedNode.ssid}</dd>
                  </div>
                )}
                {selectedNode.rssi_dbm != null && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>RSSI</dt>
                    <dd className="m-0 font-semibold mt-0.5">
                      {selectedNode.rssi_dbm} dBm ({selectedNode.signal_quality})
                    </dd>
                  </div>
                )}
                {typeof selectedNode.metadata?.clients_count === "number" && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>Clients</dt>
                    <dd className="m-0 font-semibold mt-0.5">{String(selectedNode.metadata.clients_count)}</dd>
                  </div>
                )}
                {typeof selectedNode.metadata?.cpu_percent === "number" && (
                  <div>
                    <dt style={{ color: "var(--text-muted)" }}>CPU / RAM</dt>
                    <dd className="m-0 font-semibold mt-0.5">
                      {Number(selectedNode.metadata.cpu_percent).toFixed(0)}% /{" "}
                      {Number(selectedNode.metadata.ram_percent ?? 0).toFixed(0)}%
                    </dd>
                  </div>
                )}
              </dl>

              <div className="flex flex-wrap gap-2">
                {selectedNode.kind === "client" && selectedNode.mac && (
                  <button
                    type="button"
                    disabled={trustBusy}
                    onClick={() => void handleToggleTrust(selectedNode)}
                    className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
                    style={{
                      backgroundColor: selectedNode.trusted
                        ? "var(--bg-surface-subtle)"
                        : "var(--accent-primary)",
                      color: selectedNode.trusted
                        ? "var(--text-primary)"
                        : "var(--accent-primary-ink)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    {selectedNode.trusted ? (
                      <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                    ) : (
                      <ShieldCheck className="w-3.5 h-3.5" aria-hidden="true" />
                    )}
                    <span>{selectedNode.trusted ? "Trusted (Revoke)" : "Trust Device"}</span>
                  </button>
                )}

                {(selectedNode.kind === "primary_ont" || selectedNode.kind === "secondary_ap") && (
                  <>
                    <button
                      type="button"
                      onClick={() => onNavigate("wifi")}
                      className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
                      style={{
                        backgroundColor: "var(--accent-primary)",
                        color: "var(--accent-primary-ink)",
                      }}
                    >
                      <Radio className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Wi-Fi Controls</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => onNavigate("network")}
                      className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        color: "var(--text-primary)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    >
                      <Network className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>DHCP / Safety</span>
                    </button>
                  </>
                )}

                {selectedNode.kind === "client" && (
                  <button
                    type="button"
                    onClick={() => onNavigate("devices")}
                    className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
                    style={{
                      backgroundColor: "var(--bg-surface-subtle)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    <Laptop className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Open in Devices</span>
                  </button>
                )}

                {selectedNode.kind === "fiber_wan" && (
                  <button
                    type="button"
                    onClick={() => onNavigate("overview")}
                    className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
                    style={{
                      backgroundColor: "var(--bg-surface-subtle)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    <Cpu className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Optical Telemetry</span>
                  </button>
                )}
              </div>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}
