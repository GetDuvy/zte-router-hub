import { useId } from "react";
import {
  Laptop,
  Monitor,
  Router as RouterIcon,
  ShieldAlert,
  Smartphone,
  Tv,
  Wifi,
  Zap,
} from "lucide-react";
import type {
  NetworkTopologyResponse,
  ThemePreference,
  TopologyEdge,
  TopologyNode,
} from "../types/api";

interface TopologyGraphSvgProps {
  topology: NetworkTopologyResponse;
  selectedNodeId: string | null;
  onSelectNode: (id: string) => void;
  flowAnimating: boolean;
  theme: ThemePreference;
}

function inferDeviceKind(label: string): "phone" | "tv" | "desktop" | "wifi" | "laptop" {
  const l = label.toLowerCase();
  if (/iphone|android|pixel|galaxy|phone|mobile|ipad|tablet/.test(l)) return "phone";
  if (/tv|roku|chromecast|appletv|firetv|shield|bravia|lgwebos/.test(l)) return "tv";
  if (/imac|desktop|workstation|pc|server|nas|ubuntu|proxmox/.test(l)) return "desktop";
  if (/esp|tuya|shelly|hue|camera|plug|cam|iot|sensor|sonoff|printer/.test(l)) return "wifi";
  return "laptop";
}

function ClientCategoryIcon({ label, color }: { label: string; color: string }) {
  const kind = inferDeviceKind(label);
  const props = { width: 14, height: 14, color, strokeWidth: 1.8 };
  switch (kind) {
    case "phone":
      return <Smartphone {...props} />;
    case "tv":
      return <Tv {...props} />;
    case "desktop":
      return <Monitor {...props} />;
    case "wifi":
      return <Wifi {...props} />;
    default:
      return <Laptop {...props} />;
  }
}

function edgeColor(edge: TopologyEdge, theme: ThemePreference): string {
  if (edge.link_type === "fiber") return theme === "dark" ? "#2DD4A3" : "#09634A";
  if (edge.link_type === "lan_uplink" || edge.link_type === "lan") {
    return theme === "dark" ? "#86EFD2" : "#1A5643";
  }
  switch (edge.signal_quality) {
    case "good":
      return theme === "dark" ? "#2DD4A3" : "#065F46";
    case "fair":
      return theme === "dark" ? "#FBBF24" : "#B45309";
    case "weak":
      return theme === "dark" ? "#F87171" : "#DC2626";
    default:
      return theme === "dark" ? "#2DD4A3" : "#09634A";
  }
}

function shortLabel(text: string, max = 18): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function TopologyGraphSvg({
  topology,
  selectedNodeId,
  onSelectNode,
  flowAnimating,
  theme,
}: TopologyGraphSvgProps) {
  const uid = useId().replace(/:/g, "");
  const fiberGradId = `topo-fiber-${uid}`;

  const nodes = topology.nodes;
  const edges = topology.edges;

  const fiberNode = nodes.find((n) => n.kind === "fiber_wan");
  const primaryNode = nodes.find((n) => n.kind === "primary_ont");
  const secondaryNodes = nodes.filter((n) => n.kind === "secondary_ap");
  const routerNodes = [
    ...(primaryNode ? [primaryNode] : []),
    ...secondaryNodes,
  ];
  const clientNodes = nodes.filter((n) => n.kind === "client");

  // Group clients under their parent router
  const clientsByRouter = new Map<string, TopologyNode[]>();
  routerNodes.forEach((r) => clientsByRouter.set(r.id, []));
  clientNodes.forEach((c) => {
    const parentRouter = routerNodes.find((r) => r.router_id === c.router_id);
    if (parentRouter) {
      clientsByRouter.get(parentRouter.id)?.push(c);
    }
  });

  // Compute responsive SVG coordinate system
  const colsPerRouter = 2;
  const maxRouterClients = Math.max(
    1,
    ...routerNodes.map((r) => clientsByRouter.get(r.id)?.length ?? 0),
  );
  const rowsNeeded = Math.ceil(maxRouterClients / colsPerRouter);

  const svgWidth = Math.max(820, routerNodes.length * 420);
  const fiberY = 46;
  const routerY = 166;
  const clientStartY = 300;
  const rowStepY = 82;
  const svgHeight = Math.max(390, clientStartY + rowsNeeded * rowStepY + 24);

  const fiberX = svgWidth / 2;

  const routerPositions = new Map<string, { x: number; y: number }>();
  routerNodes.forEach((r, idx) => {
    const slotW = svgWidth / Math.max(1, routerNodes.length);
    routerPositions.set(r.id, {
      x: slotW * (idx + 0.5),
      y: routerY,
    });
  });

  const clientPositions = new Map<string, { x: number; y: number; parentX: number; parentY: number }>();
  routerNodes.forEach((r) => {
    const rPos = routerPositions.get(r.id);
    if (!rPos) return;
    const attached = clientsByRouter.get(r.id) ?? [];
    attached.forEach((c, idx) => {
      const col = idx % colsPerRouter;
      const row = Math.floor(idx / colsPerRouter);
      const offsetX = attached.length === 1 ? 0 : col === 0 ? -96 : 96;
      clientPositions.set(c.id, {
        x: Math.max(92, Math.min(svgWidth - 92, rPos.x + offsetX)),
        y: clientStartY + row * rowStepY,
        parentX: rPos.x,
        parentY: rPos.y,
      });
    });
  });

  const flowClass = flowAnimating ? "flow-dash" : "flow-dash flow-paused";
  const slowFlowClass = flowAnimating ? "flow-dash-slow" : "flow-dash-slow flow-paused";

  const handleNodeKey = (e: React.KeyboardEvent, id: string) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onSelectNode(id);
    }
  };

  return (
    <div
      className="rounded-xl overflow-x-auto bg-horizon-grid"
      style={{
        backgroundColor: "var(--bg-surface-subtle)",
        border: "1px solid var(--border-hairline)",
      }}
    >
      <svg
        viewBox={`0 0 ${svgWidth} ${svgHeight}`}
        className="w-full min-w-[680px] h-auto block"
        role="group"
        aria-label="Interactive mesh and optical network map"
      >
        <defs>
          <linearGradient id={fiberGradId} x1="0" y1={fiberY} x2="0" y2={routerY} gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="var(--accent-primary)" />
            <stop offset="100%" stopColor="var(--accent-text)" />
          </linearGradient>
        </defs>

        {/* Edge: Fiber WAN -> Primary ONT */}
        {fiberNode && primaryNode && (() => {
          const pPos = routerPositions.get(primaryNode.id);
          if (!pPos) return null;
          const d = `M ${fiberX} ${fiberY + 26} C ${fiberX} ${(fiberY + routerY) / 2}, ${pPos.x} ${(fiberY + routerY) / 2}, ${pPos.x} ${pPos.y - 32}`;
          return (
            <g>
              <path d={d} fill="none" stroke="var(--border-strong)" strokeWidth="3.2" />
              <path
                d={d}
                fill="none"
                stroke={`url(#${fiberGradId})`}
                strokeWidth="3.2"
                strokeDasharray="8 10"
                strokeLinecap="round"
                className={flowClass}
              />
              <rect
                x={(fiberX + pPos.x) / 2 - 38}
                y={(fiberY + routerY) / 2 - 11}
                width="76"
                height="20"
                rx="10"
                fill="var(--bg-surface)"
                stroke="var(--accent-soft-border)"
                strokeWidth="1"
              />
              <text
                x={(fiberX + pPos.x) / 2}
                y={(fiberY + routerY) / 2 + 2.5}
                textAnchor="middle"
                fill="var(--accent-text)"
                fontSize="10"
                fontWeight="600"
                className="font-mono-tabular"
              >
                GPON Fiber
              </text>
            </g>
          );
        })()}

        {/* Edge: Primary ONT -> Secondary APs (LAN Uplink) */}
        {primaryNode &&
          secondaryNodes.map((sec) => {
            const pPos = routerPositions.get(primaryNode.id);
            const sPos = routerPositions.get(sec.id);
            if (!pPos || !sPos) return null;
            const d = `M ${pPos.x + 116} ${pPos.y} L ${sPos.x - 116} ${sPos.y}`;
            return (
              <g key={`uplink-${sec.id}`}>
                <path d={d} fill="none" stroke="var(--border-strong)" strokeWidth="2.8" />
                <path
                  d={d}
                  fill="none"
                  stroke="var(--accent-text)"
                  strokeWidth="2.8"
                  strokeDasharray="7 9"
                  strokeLinecap="round"
                  className={flowClass}
                />
                <rect
                  x={(pPos.x + sPos.x) / 2 - 42}
                  y={pPos.y - 22}
                  width="84"
                  height="18"
                  rx="9"
                  fill="var(--bg-surface)"
                  stroke="var(--border-hairline)"
                  strokeWidth="1"
                />
                <text
                  x={(pPos.x + sPos.x) / 2}
                  y={pPos.y - 10}
                  textAnchor="middle"
                  fill="var(--text-secondary)"
                  fontSize="9.5"
                  fontWeight="600"
                  className="font-mono-tabular"
                >
                  LAN Uplink
                </text>
              </g>
            );
          })}

        {/* Edges: Routers -> Clients */}
        {clientNodes.map((client) => {
          const pos = clientPositions.get(client.id);
          if (!pos) return null;
          const edge = edges.find((e) => e.target === client.id);
          const color = edge ? edgeColor(edge, theme) : "var(--border-strong)";
          const midY = pos.parentY + 34 + (pos.y - pos.parentY - 34) * 0.45;
          const d = `M ${pos.parentX} ${pos.parentY + 32} C ${pos.parentX} ${midY}, ${pos.x} ${midY}, ${pos.x} ${pos.y - 28}`;

          return (
            <g key={`edge-${client.id}`}>
              <path
                d={d}
                fill="none"
                stroke={color}
                strokeOpacity={client.online ? 0.3 : 0.14}
                strokeWidth="1.8"
              />
              {client.online && (
                <path
                  d={d}
                  fill="none"
                  stroke={color}
                  strokeOpacity={0.85}
                  strokeWidth="1.8"
                  strokeDasharray={client.connection_type === "lan" ? "8 10" : "4 9"}
                  strokeLinecap="round"
                  className={slowFlowClass}
                />
              )}
            </g>
          );
        })}

        {/* Fiber WAN Node */}
        {fiberNode && (() => {
          const isSelected = selectedNodeId === fiberNode.id;
          return (
            <g
              role="button"
              tabIndex={0}
              aria-label={`Select ${fiberNode.label} (${fiberNode.subtitle})`}
              onClick={() => onSelectNode(fiberNode.id)}
              onKeyDown={(e) => handleNodeKey(e, fiberNode.id)}
              className="cursor-pointer focus:outline-none"
            >
              <rect
                x={fiberX - 96}
                y={fiberY - 26}
                width="192"
                height="52"
                rx="14"
                fill={isSelected ? "var(--bg-surface-elevated)" : "var(--bg-surface)"}
                stroke={isSelected ? "var(--accent-primary)" : "var(--accent-soft-border)"}
                strokeWidth={isSelected ? 2.2 : 1.4}
              />
              <g transform={`translate(${fiberX - 80}, ${fiberY - 8})`}>
                <Zap width={16} height={16} color="var(--accent-text)" strokeWidth={1.85} />
              </g>
              <text
                x={fiberX - 56}
                y={fiberY - 4}
                fill="var(--text-primary)"
                fontSize="12"
                fontWeight="600"
              >
                {fiberNode.label}
              </text>
              <text
                x={fiberX - 56}
                y={fiberY + 13}
                fill="var(--accent-text)"
                fontSize="10.5"
                className="font-mono-tabular"
              >
                {shortLabel(fiberNode.subtitle, 22)}
              </text>
            </g>
          );
        })()}

        {/* Router Nodes */}
        {routerNodes.map((r) => {
          const pos = routerPositions.get(r.id);
          if (!pos) return null;
          const isSelected = selectedNodeId === r.id;
          const clientCount = clientsByRouter.get(r.id)?.length ?? 0;

          return (
            <g
              key={r.id}
              role="button"
              tabIndex={0}
              aria-label={`Select ${r.label} (${r.subtitle}), ${clientCount} clients`}
              onClick={() => onSelectNode(r.id)}
              onKeyDown={(e) => handleNodeKey(e, r.id)}
              className="cursor-pointer focus:outline-none"
            >
              <rect
                x={pos.x - 116}
                y={pos.y - 32}
                width="232"
                height="64"
                rx="14"
                fill={isSelected ? "var(--bg-surface-elevated)" : "var(--bg-surface)"}
                stroke={isSelected ? "var(--accent-primary)" : "var(--accent-soft-border)"}
                strokeWidth={isSelected ? 2.2 : 1.4}
              />
              {/* Status pulse dot */}
              {r.online && flowAnimating && (
                <circle
                  cx={pos.x + 96}
                  cy={pos.y - 14}
                  r="6"
                  fill="var(--accent-text)"
                  fillOpacity="0.25"
                  className="live-ring"
                />
              )}
              <circle
                cx={pos.x + 96}
                cy={pos.y - 14}
                r="3.5"
                fill={r.online ? "var(--accent-text)" : "var(--status-err-text)"}
              />

              <g transform={`translate(${pos.x - 100}, ${pos.y - 16})`}>
                <RouterIcon width={18} height={18} color="var(--accent-text)" strokeWidth={1.8} />
              </g>
              <text
                x={pos.x - 74}
                y={pos.y - 5}
                fill="var(--text-primary)"
                fontSize="12.5"
                fontWeight="700"
              >
                {shortLabel(r.label, 20)}
              </text>
              <text
                x={pos.x - 74}
                y={pos.y + 13}
                fill="var(--text-muted)"
                fontSize="10.5"
                className="font-mono-tabular"
              >
                {r.ip || r.subtitle} · {clientCount} clients
              </text>
            </g>
          );
        })}

        {/* Client Nodes */}
        {clientNodes.map((client) => {
          const pos = clientPositions.get(client.id);
          if (!pos) return null;
          const isSelected = selectedNodeId === client.id;
          const edge = edges.find((e) => e.target === client.id);
          const color = edge ? edgeColor(edge, theme) : "var(--border-hairline)";
          const untrusted = client.trusted === false;

          return (
            <g
              key={client.id}
              role="button"
              tabIndex={0}
              aria-label={`Select client ${client.label}, ${client.band ?? "LAN"}${client.rssi_dbm != null ? `, ${client.rssi_dbm} dBm` : ""}`}
              onClick={() => onSelectNode(client.id)}
              onKeyDown={(e) => handleNodeKey(e, client.id)}
              className="cursor-pointer focus:outline-none"
              opacity={client.online ? 1 : 0.65}
            >
              {untrusted && (
                <rect
                  x={pos.x - 89}
                  y={pos.y - 31}
                  width="178"
                  height="62"
                  rx="13"
                  fill="none"
                  stroke="var(--status-warn-border)"
                  strokeWidth="1.2"
                  strokeDasharray="4 3"
                />
              )}
              <rect
                x={pos.x - 85}
                y={pos.y - 27}
                width="170"
                height="54"
                rx="11"
                fill={isSelected ? "var(--bg-surface-elevated)" : "var(--bg-surface)"}
                stroke={isSelected ? "var(--accent-primary)" : color}
                strokeWidth={isSelected ? 2 : 1.2}
              />

              {/* Category Icon */}
              <g transform={`translate(${pos.x - 73}, ${pos.y - 14})`}>
                <ClientCategoryIcon label={client.label} color={color} />
              </g>

              {/* Device label */}
              <text
                x={pos.x - 53}
                y={pos.y - 3}
                fill="var(--text-primary)"
                fontSize="11.2"
                fontWeight="600"
              >
                {shortLabel(client.label, 15)}
              </text>

              {/* Untrusted icon indicator */}
              {untrusted && (
                <g transform={`translate(${pos.x + 62}, ${pos.y - 17})`}>
                  <ShieldAlert width={13} height={13} color="var(--status-warn-text)" />
                </g>
              )}

              {/* Bottom meta: band + RSSI */}
              <text
                x={pos.x - 73}
                y={pos.y + 16}
                fill="var(--text-muted)"
                fontSize="10"
                className="font-mono-tabular"
              >
                {client.band ?? "LAN"}
                {client.rssi_dbm != null ? ` · ${client.rssi_dbm} dBm` : ` · ${client.ip ?? ""}`}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
