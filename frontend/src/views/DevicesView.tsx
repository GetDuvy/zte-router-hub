import { useEffect, useMemo, useState } from "react";
import {
  Ban,
  Check,
  Copy,
  Pencil,
  Router,
  Search,
  ShieldAlert,
  ShieldCheck,
  Unlock,
} from "lucide-react";
import { api } from "../api/client";
import type { ConnectedDevice, RouterStatus, ThemePreference } from "../types/api";
import { ConfirmWriteDialog } from "../components/ConfirmWriteDialog";
import { FleetAnalyticsStrip } from "../components/FleetAnalyticsStrip";
import { ModalDialog } from "../components/ModalDialog";
import { StatusPill } from "../components/StatusPill";
import { SkeletonBlock } from "../components/Skeleton";
import {
  connectionLabel,
  formatLeaseRemaining,
  signalBarsFromRssi,
} from "../utils/format";

interface DevicesViewProps {
  devices: ConnectedDevice[];
  routers: RouterStatus[];
  loading: boolean;
  theme?: ThemePreference;
  onUpdated: () => Promise<void>;
}

function SignalBars({ rssi }: { rssi: number | null }) {
  const bars = signalBarsFromRssi(rssi);
  return (
    <span
      className="inline-flex items-end gap-0.5 h-3.5"
      aria-hidden="true"
      title={rssi != null ? `${rssi} dBm` : "Wired LAN"}
    >
      {[1, 2, 3, 4].map((level) => (
        <span
          key={level}
          className="w-1 rounded-xs"
          style={{
            height: `${level * 25}%`,
            backgroundColor:
              level <= bars ? "var(--accent-text)" : "var(--border-hairline)",
          }}
        />
      ))}
    </span>
  );
}

export function DevicesView({
  devices,
  routers,
  loading,
  theme = "dark",
  onUpdated,
}: DevicesViewProps) {
  const [search, setSearch] = useState("");
  const [routerFilter, setRouterFilter] = useState<string>("all");
  const [bandFilter, setBandFilter] = useState<string>("all");
  const [onlyBlocked, setOnlyBlocked] = useState(false);
  const [showUplinks, setShowUplinks] = useState(false);
  const [uplinkList, setUplinkList] = useState<ConnectedDevice[] | null>(null);
  const [trustBusyMac, setTrustBusyMac] = useState<string | null>(null);
  const [copiedValue, setCopiedValue] = useState<string | null>(null);

  // Edit nickname/tags dialog state
  const [editingDevice, setEditingDevice] = useState<ConnectedDevice | null>(
    null,
  );
  const [nicknameDraft, setNicknameDraft] = useState("");
  const [tagsDraft, setTagsDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Guarded Block/Unblock dialog state
  const [macDialog, setMacDialog] = useState<{
    device: ConnectedDevice;
    action: "block" | "unblock";
  } | null>(null);
  const [macScope, setMacScope] = useState<string>("all");
  const [macReason, setMacReason] = useState<string>("");

  useEffect(() => {
    if (!showUplinks) {
      setUplinkList(null);
      return;
    }
    let cancelled = false;
    void api
      .getDevices({ include_uplinks: true })
      .then((res) => {
        if (!cancelled) setUplinkList(res.devices);
      })
      .catch(() => {
        if (!cancelled) setUplinkList(null);
      });
    return () => {
      cancelled = true;
    };
  }, [showUplinks, devices]);

  const effectiveDevices = useMemo(
    () => (showUplinks && uplinkList ? uplinkList : devices),
    [showUplinks, uplinkList, devices],
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return effectiveDevices.filter((d) => {
      if (!showUplinks && d.device_role === "router_uplink") return false;
      if (routerFilter !== "all" && d.router_id !== routerFilter) return false;
      if (bandFilter !== "all" && d.connection_type !== bandFilter) return false;
      if (onlyBlocked && d.blocked_on_routers.length === 0) return false;
      if (q) {
        const hay = [
          d.nickname ?? "",
          d.hostname,
          d.vendor ?? "",
          d.interface_label ?? "",
          d.ip ?? "",
          d.mac,
          d.ssid ?? "",
          ...d.tags,
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [effectiveDevices, showUplinks, search, routerFilter, bandFilter, onlyBlocked]);

  const handleToggleTrust = async (device: ConnectedDevice) => {
    setTrustBusyMac(device.mac);
    try {
      await api.trustDevice(device.mac, !device.trusted);
      await onUpdated();
    } finally {
      setTrustBusyMac(null);
    }
  };

  const handleCopy = async (val: string) => {
    try {
      await navigator.clipboard.writeText(val);
      setCopiedValue(val);
      window.setTimeout(() => {
        setCopiedValue((prev) => (prev === val ? null : prev));
      }, 1500);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  };

  const openEditModal = (device: ConnectedDevice) => {
    setEditingDevice(device);
    setNicknameDraft(device.nickname ?? "");
    setTagsDraft(device.tags.join(", "));
    setSaveError(null);
  };

  const openMacFilterDialog = (
    device: ConnectedDevice,
    action: "block" | "unblock",
  ) => {
    setMacScope("all");
    setMacReason("");
    setMacDialog({ device, action });
  };

  const handleSaveMetadata = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingDevice) return;
    setSaving(true);
    setSaveError(null);
    try {
      const parsedTags = tagsDraft
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      await api.updateDeviceMetadata(editingDevice.mac, {
        nickname: nicknameDraft.trim() || null,
        tags: parsedTags,
      });
      await onUpdated();
      setEditingDevice(null);
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Failed to save device metadata");
    } finally {
      setSaving(false);
    }
  };

  const chipStyle = (active: boolean) => ({
    backgroundColor: active ? "var(--accent-primary)" : "var(--bg-surface)",
    color: active ? "var(--accent-primary-ink)" : "var(--text-secondary)",
    border: active
      ? "1px solid var(--accent-primary)"
      : "1px solid var(--border-hairline)",
  });

  return (
    <div className="flex flex-col gap-5">
      {/* Interactive Fleet Distribution Visual */}
      {effectiveDevices.length > 0 && (
        <FleetAnalyticsStrip
          devices={effectiveDevices.filter((d) => showUplinks || d.device_role !== "router_uplink")}
          routers={routers}
          theme={theme}
          compact
          activeBandFilter={bandFilter}
          activeRouterFilter={routerFilter}
          onSelectBand={setBandFilter}
          onSelectRouter={setRouterFilter}
        />
      )}

      {/* Filter & Search Bar */}
      <div
        className="rounded-xl p-4 flex flex-col gap-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative flex-1 min-w-[220px] max-w-md">
            <Search
              className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              style={{ color: "var(--text-muted)" }}
              aria-hidden="true"
            />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search hostname, nickname, IP, MAC, or tag..."
              aria-label="Search connected devices"
              className="w-full rounded-lg pl-9 pr-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            />
          </div>

          <StatusPill
            tone="accent"
            icon={<ShieldCheck className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
          >
            MAC Block/Unblock: Dry-Run Guarded
          </StatusPill>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {/* Router filter */}
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by router">
            <button
              type="button"
              onClick={() => setRouterFilter("all")}
              className="rounded-full px-3 py-1 font-medium cursor-pointer btn-press"
              style={chipStyle(routerFilter === "all")}
            >
              All Routers
            </button>
            {routers.map((r) => (
              <button
                key={r.router_id}
                type="button"
                onClick={() => setRouterFilter(r.router_id)}
                className="rounded-full px-3 py-1 font-medium cursor-pointer btn-press"
                style={chipStyle(routerFilter === r.router_id)}
              >
                {r.model} ({r.router_id})
              </button>
            ))}
          </div>

          <span
            className="h-4 w-px mx-1 hidden sm:inline-block"
            style={{ backgroundColor: "var(--border-hairline)" }}
            aria-hidden="true"
          />

          {/* Band filter */}
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by band">
            {[
              { id: "all", label: "All Bands" },
              { id: "wifi_5", label: "5 GHz" },
              { id: "wifi_24", label: "2.4 GHz" },
              { id: "lan", label: "LAN" },
            ].map((b) => (
              <button
                key={b.id}
                type="button"
                onClick={() => setBandFilter(b.id)}
                className="rounded-full px-3 py-1 font-medium cursor-pointer btn-press"
                style={chipStyle(bandFilter === b.id)}
              >
                {b.label}
              </button>
            ))}
          </div>

          <span
            className="h-4 w-px mx-1 hidden sm:inline-block"
            style={{ backgroundColor: "var(--border-hairline)" }}
            aria-hidden="true"
          />

          <button
            type="button"
            onClick={() => setOnlyBlocked((v) => !v)}
            className="rounded-full px-3 py-1 font-medium cursor-pointer inline-flex items-center gap-1 btn-press"
            style={chipStyle(onlyBlocked)}
          >
            <Ban className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
            <span>Blocked</span>
          </button>

          <button
            type="button"
            role="switch"
            aria-checked={showUplinks}
            onClick={() => setShowUplinks((v) => !v)}
            className="rounded-full px-3 py-1 font-medium cursor-pointer inline-flex items-center gap-1.5 btn-press"
            style={chipStyle(showUplinks)}
          >
            <Router className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
            <span>Show infrastructure/uplinks</span>
          </button>
        </div>
      </div>

      {/* Devices Table */}
      {loading && devices.length === 0 ? (
        <div className="flex flex-col gap-2">
          <SkeletonBlock className="h-12" />
          <SkeletonBlock className="h-12" />
          <SkeletonBlock className="h-12" />
        </div>
      ) : filtered.length === 0 ? (
        <div
          className="rounded-xl p-10 text-center flex flex-col items-center gap-3 bg-horizon-grid"
          style={{
            backgroundColor: "var(--bg-surface)",
            border: "1px solid var(--border-hairline)",
          }}
        >
          <svg viewBox="0 0 96 64" className="w-24 h-16" aria-hidden="true">
            <circle
              cx="48"
              cy="32"
              r="24"
              fill="var(--accent-soft-bg)"
              stroke="var(--accent-soft-border)"
              strokeWidth="1.2"
              strokeDasharray="3 3"
            />
            <circle
              cx="48"
              cy="32"
              r="14"
              fill="none"
              stroke="var(--border-strong)"
              strokeWidth="1.2"
            />
            <circle cx="48" cy="32" r="4" fill="var(--accent-text)" />
            <path
              d="M48 32L66 18"
              stroke="var(--accent-text)"
              strokeWidth="1.8"
              strokeLinecap="round"
            />
          </svg>
          <div className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
            No matching devices found
          </div>
          <p className="text-xs m-0 max-w-md" style={{ color: "var(--text-muted)" }}>
            Adjust your search query or router/band filters to view deduplicated clients across F6600P and F670L.
          </p>
        </div>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="devices-table-caption"
          className="table-wrapper"
        >
          <table className="text-xs">
            <caption
              id="devices-table-caption"
              className="text-left px-4 py-2.5 text-xs font-medium border-b"
              style={{
                color: "var(--text-muted)",
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface)",
              }}
            >
              Showing {filtered.length} of {devices.length} deduplicated clients
            </caption>
            <thead>
              <tr style={{ color: "var(--text-secondary)" }}>
                <th scope="col">Device</th>
                <th scope="col">IP &amp; MAC</th>
                <th scope="col">Attachment</th>
                <th scope="col">Signal &amp; Rate</th>
                <th scope="col">Lease</th>
                <th scope="col" className="text-right">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((device) => {
                const isBlocked = device.blocked_on_routers.length > 0;
                const displayName = device.nickname || device.hostname || device.mac;
                return (
                  <tr key={device.mac}>
                    <th scope="row" className="font-normal">
                      <div className="flex flex-col gap-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className="font-semibold text-sm"
                            style={{ color: "var(--text-primary)" }}
                          >
                            {displayName}
                          </span>
                          {device.device_role === "router_uplink" ? (
                            <StatusPill tone="accent" mono>
                              Router Uplink
                            </StatusPill>
                          ) : device.trusted ? (
                            <StatusPill
                              tone="ok"
                              icon={<ShieldCheck className="w-3 h-3" aria-hidden="true" />}
                            >
                              Trusted
                            </StatusPill>
                          ) : (
                            <StatusPill
                              tone="warn"
                              icon={<ShieldAlert className="w-3 h-3" aria-hidden="true" />}
                            >
                              Untrusted
                            </StatusPill>
                          )}
                          {isBlocked && (
                            <StatusPill tone="err">
                              Blocked
                              {device.blocked_on_routers.length > 0
                                ? ` (${device.blocked_on_routers.join(", ")})`
                                : ""}
                            </StatusPill>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {device.vendor && (
                            <span
                              className="px-1.5 py-0.5 rounded text-[10px] font-medium"
                              style={{
                                backgroundColor: "var(--bg-surface-subtle)",
                                color: "var(--text-secondary)",
                                border: "1px solid var(--border-hairline)",
                              }}
                            >
                              {device.vendor}
                            </span>
                          )}
                          {device.interface_label && (
                            <span
                              className="px-1.5 py-0.5 rounded text-[10px] font-mono-tabular"
                              style={{
                                backgroundColor: "var(--bg-surface-subtle)",
                                color: "var(--text-muted)",
                                border: "1px solid var(--border-hairline)",
                              }}
                            >
                              {device.interface_label}
                            </span>
                          )}
                          {device.nickname && device.hostname && (
                            <span
                              className="font-mono-tabular text-[11px]"
                              style={{ color: "var(--text-muted)" }}
                            >
                              {device.hostname}
                            </span>
                          )}
                          {device.tags.map((tag) => (
                            <span
                              key={tag}
                              className="px-1.5 py-0.5 rounded text-[10px] font-medium"
                              style={{
                                backgroundColor: "var(--accent-soft-bg)",
                                color: "var(--accent-text)",
                                border: "1px solid var(--accent-soft-border)",
                              }}
                            >
                              {tag}
                            </span>
                          ))}
                        </div>
                      </div>
                    </th>

                    <td className="font-mono-tabular">
                      <div className="flex flex-col gap-1">
                        <button
                          type="button"
                          onClick={() => device.ip && handleCopy(device.ip)}
                          disabled={!device.ip}
                          title={device.ip ? "Click to copy IP" : "No IP assigned"}
                          className="inline-flex items-center gap-1.5 text-left font-medium cursor-pointer disabled:cursor-default"
                          style={{ color: "var(--text-primary)" }}
                        >
                          <span>{device.ip || "—"}</span>
                          {device.ip &&
                            (copiedValue === device.ip ? (
                              <Check
                                className="w-3 h-3"
                                style={{ color: "var(--accent-text)" }}
                                aria-hidden="true"
                              />
                            ) : (
                              <Copy
                                className="w-3 h-3 opacity-60"
                                aria-hidden="true"
                              />
                            ))}
                        </button>
                        <button
                          type="button"
                          onClick={() => handleCopy(device.mac)}
                          title="Click to copy MAC"
                          className="inline-flex items-center gap-1.5 text-left text-[11px] cursor-pointer"
                          style={{ color: "var(--text-muted)" }}
                        >
                          <span>{device.mac}</span>
                          {copiedValue === device.mac ? (
                            <Check
                              className="w-3 h-3"
                              style={{ color: "var(--accent-text)" }}
                              aria-hidden="true"
                            />
                          ) : (
                            <Copy className="w-3 h-3 opacity-60" aria-hidden="true" />
                          )}
                        </button>
                      </div>
                    </td>

                    <td>
                      <div className="flex flex-col gap-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusPill
                            tone={
                              device.connection_type === "wifi_5"
                                ? "accent"
                                : device.connection_type === "wifi_24"
                                  ? "ok"
                                  : "neutral"
                            }
                            mono
                          >
                            {connectionLabel(device.connection_type)}
                          </StatusPill>
                          <span
                            className="font-medium"
                            style={{ color: "var(--text-primary)" }}
                          >
                            {device.router_name}
                          </span>
                        </div>
                        <div
                          className="text-[11px] font-mono-tabular"
                          style={{ color: "var(--text-muted)" }}
                        >
                          {device.ssid || "Ethernet Port"}
                          {device.seen_on_routers.length > 1
                            ? ` · seen on ${device.seen_on_routers.join(", ")}`
                            : ""}
                        </div>
                      </div>
                    </td>

                    <td className="font-mono-tabular">
                      {device.connection_type === "lan" ? (
                        <span style={{ color: "var(--text-secondary)" }}>
                          {device.link_rate_mbps
                            ? `${device.link_rate_mbps} Mbps GbE`
                            : "Wired"}
                        </span>
                      ) : (
                        <div className="flex items-center gap-2">
                          <SignalBars rssi={device.rssi_dbm} />
                          <div>
                            <div style={{ color: "var(--text-primary)" }}>
                              {device.rssi_dbm != null ? `${device.rssi_dbm} dBm` : "—"}
                            </div>
                            <div
                              className="text-[11px]"
                              style={{ color: "var(--text-muted)" }}
                            >
                              {device.link_rate_mbps != null
                                ? `${device.link_rate_mbps} Mbps`
                                : "—"}
                            </div>
                          </div>
                        </div>
                      )}
                    </td>

                    <td className="font-mono-tabular" style={{ color: "var(--text-muted)" }}>
                      {formatLeaseRemaining(device.lease_expires_seconds)}
                    </td>

                    <td>
                      <div className="flex items-center justify-end gap-1.5">
                        {device.device_role !== "router_uplink" && (
                          <button
                            type="button"
                            disabled={trustBusyMac === device.mac}
                            onClick={() => void handleToggleTrust(device)}
                            aria-label={device.trusted ? `Untrust ${displayName}` : `Trust ${displayName}`}
                            className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50"
                            style={{
                              backgroundColor: device.trusted
                                ? "var(--bg-surface-subtle)"
                                : "var(--status-ok-bg)",
                              color: device.trusted
                                ? "var(--text-secondary)"
                                : "var(--status-ok-text)",
                              border: device.trusted
                                ? "1px solid var(--border-hairline)"
                                : "1px solid var(--status-ok-border)",
                            }}
                          >
                            <ShieldCheck className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
                            <span>{device.trusted ? "Untrust" : "Trust"}</span>
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={() => openEditModal(device)}
                          aria-label={`Edit nickname and tags for ${displayName}`}
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: "var(--bg-surface-subtle)",
                            color: "var(--text-primary)",
                            border: "1px solid var(--border-hairline)",
                          }}
                        >
                          <Pencil className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
                          <span>Edit</span>
                        </button>

                        <button
                          type="button"
                          onClick={() =>
                            openMacFilterDialog(
                              device,
                              isBlocked ? "unblock" : "block",
                            )
                          }
                          aria-label={
                            isBlocked
                              ? `Unblock ${displayName}`
                              : `Block ${displayName}`
                          }
                          className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                          style={{
                            backgroundColor: isBlocked
                              ? "var(--status-ok-bg)"
                              : "var(--status-err-bg)",
                            color: isBlocked
                              ? "var(--status-ok-text)"
                              : "var(--status-err-text)",
                            border: isBlocked
                              ? "1px solid var(--status-ok-border)"
                              : "1px solid var(--status-err-border)",
                          }}
                        >
                          {isBlocked ? (
                            <Unlock className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
                          ) : (
                            <Ban className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
                          )}
                          <span>{isBlocked ? "Unblock" : "Block"}</span>
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Edit Nickname & Tags <dialog> */}
      <ModalDialog
        open={editingDevice !== null}
        onClose={() => setEditingDevice(null)}
        title="Edit Device Metadata"
        subtitle={
          editingDevice
            ? `${editingDevice.mac} · ${editingDevice.hostname || "Unnamed host"}`
            : undefined
        }
      >
        <form onSubmit={handleSaveMetadata} className="flex flex-col gap-4">
          <div>
            <label
              htmlFor="device-nickname"
              className="block text-xs font-medium mb-1.5"
              style={{ color: "var(--text-secondary)" }}
            >
              Custom Nickname
            </label>
            <input
              id="device-nickname"
              type="text"
              autoFocus
              value={nicknameDraft}
              onChange={(e) => setNicknameDraft(e.target.value)}
              placeholder="e.g. Studio Workstation"
              className="w-full rounded-lg px-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>

          <div>
            <label
              htmlFor="device-tags"
              className="block text-xs font-medium mb-1.5"
              style={{ color: "var(--text-secondary)" }}
            >
              Tags (comma-separated)
            </label>
            <input
              id="device-tags"
              type="text"
              value={tagsDraft}
              onChange={(e) => setTagsDraft(e.target.value)}
              placeholder="e.g. workstation, trusted, iot"
              className="w-full rounded-lg px-3 py-2 text-sm"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            />
          </div>

          {saveError && (
            <div
              role="alert"
              className="rounded-lg px-3 py-2 text-xs"
              style={{
                backgroundColor: "var(--status-err-bg)",
                border: "1px solid var(--status-err-border)",
                color: "var(--status-err-text)",
              }}
            >
              {saveError}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setEditingDevice(null)}
              className="rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-secondary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer disabled:opacity-60"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              {saving ? "Saving..." : "Save Metadata"}
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Guarded Block / Unblock MAC Filter <dialog> */}
      {macDialog && (
        <ConfirmWriteDialog
          open={macDialog !== null}
          onClose={() => setMacDialog(null)}
          title={
            macDialog.action === "block"
              ? `Block Device (${macDialog.device.nickname || macDialog.device.hostname || macDialog.device.mac})`
              : `Unblock Device (${macDialog.device.nickname || macDialog.device.hostname || macDialog.device.mac})`
          }
          subtitle={`MAC ${macDialog.device.mac} · Guarded MAC filter rule`}
          targetLabel={
            macScope === "all"
              ? "Both Routers (Default)"
              : (() => {
                  const r = routers.find((x) => x.router_id === macScope);
                  return r ? `${r.name} (${r.model})` : macScope;
                })()
          }
          moduleName="mac_filter"
          actionLabel={
            macDialog.action === "block" ? "Confirm & Block" : "Confirm & Unblock"
          }
          dangerTone={macDialog.action === "block"}
          previewKey={`${macDialog.device.mac}:${macDialog.action}:${macScope}`}
          extraControls={
            <div
              className="rounded-xl p-3.5 flex flex-col gap-3 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <div className="flex flex-col gap-1.5">
                <span className="font-semibold" style={{ color: "var(--text-secondary)" }}>
                  Router Scope
                </span>
                <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="MAC filter router scope">
                  <button
                    type="button"
                    role="radio"
                    aria-checked={macScope === "all"}
                    onClick={() => setMacScope("all")}
                    className="rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
                    style={chipStyle(macScope === "all")}
                  >
                    Both Routers (Default)
                  </button>
                  {routers.map((r) => (
                    <button
                      key={r.router_id}
                      type="button"
                      role="radio"
                      aria-checked={macScope === r.router_id}
                      onClick={() => setMacScope(r.router_id)}
                      className="rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
                      style={chipStyle(macScope === r.router_id)}
                    >
                      {r.name} ({r.model})
                    </button>
                  ))}
                </div>
              </div>

              {macDialog.action === "block" && (
                <div>
                  <label
                    htmlFor="mac-block-reason"
                    className="block font-semibold mb-1"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    Reason (optional)
                  </label>
                  <input
                    id="mac-block-reason"
                    type="text"
                    value={macReason}
                    onChange={(e) => setMacReason(e.target.value)}
                    placeholder="e.g. Unrecognized client"
                    className="w-full rounded-lg px-3 py-1.5 text-xs"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  />
                </div>
              )}
            </div>
          }
          previewFn={() => {
            const payload = {
              dry_run: true,
              confirm: false,
              router_id: macScope === "all" ? null : macScope,
              reason: macReason.trim() || null,
            };
            return macDialog.action === "block"
              ? api.blockDevice(macDialog.device.mac, payload)
              : api.unblockDevice(macDialog.device.mac, payload);
          }}
          applyFn={() => {
            const payload = {
              dry_run: false,
              confirm: true,
              router_id: macScope === "all" ? null : macScope,
              reason: macReason.trim() || null,
            };
            return macDialog.action === "block"
              ? api.blockDevice(macDialog.device.mac, payload)
              : api.unblockDevice(macDialog.device.mac, payload);
          }}
          onApplied={async () => {
            await onUpdated();
          }}
        />
      )}
    </div>
  );
}
