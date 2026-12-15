import { useCallback, useEffect, useState } from "react";
import QRCode from "qrcode";
import {
  Check,
  Clock,
  Copy,
  Eye,
  EyeOff,
  Lock,
  Pencil,
  QrCode,
  Radio,
  Shield,
  SlidersHorizontal,
  Timer,
  Users,
  Wifi,
} from "lucide-react";
import { api } from "../api/client";
import type {
  GuestWifiTimer,
  RouterStatus,
  WifiConfig,
  WifiQrResponse,
  WifiRadio,
  WifiSsid,
  WifiUpdateRequest,
  WriteResult,
} from "../types/api";
import { ConfirmWriteDialog } from "../components/ConfirmWriteDialog";
import { ModalDialog } from "../components/ModalDialog";
import { StatusPill } from "../components/StatusPill";
import { CardSkeleton } from "../components/Skeleton";

interface WifiViewProps {
  routers: RouterStatus[];
  onUpdated?: () => Promise<void>;
}

const CHANNELS_24 = [
  "Auto",
  "1",
  "2",
  "3",
  "4",
  "5",
  "6",
  "7",
  "8",
  "9",
  "10",
  "11",
  "12",
  "13",
];

const CHANNELS_5 = [
  "Auto",
  "36",
  "40",
  "44",
  "48",
  "52",
  "56",
  "60",
  "64",
  "100",
  "104",
  "108",
  "112",
  "116",
  "120",
  "124",
  "128",
  "132",
  "136",
  "140",
  "144",
  "149",
  "153",
  "157",
  "161",
  "165",
];

const CHANNEL_WIDTHS: Array<20 | 40 | 80 | 160> = [20, 40, 80, 160];

interface PendingWifiWrite {
  routerId: string;
  routerLabel: string;
  title: string;
  subtitle: string;
  payload?: Omit<WifiUpdateRequest, "dry_run" | "confirm">;
  previewFn?: () => Promise<WriteResult>;
  applyFn?: () => Promise<WriteResult>;
}

function formatCountdown(totalSec: number): string {
  const s = Math.max(0, Math.floor(totalSec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}

export function WifiView({ routers, onUpdated }: WifiViewProps) {
  const [configs, setConfigs] = useState<Record<string, WifiConfig>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // QR dialog state
  const [qrOpen, setQrOpen] = useState(false);
  const [qrLoading, setQrLoading] = useState(false);
  const [qrError, setQrError] = useState<string | null>(null);
  const [qrData, setQrData] = useState<WifiQrResponse | null>(null);
  const [qrSvg, setQrSvg] = useState<string>("");
  const [copiedPayload, setCopiedPayload] = useState(false);

  // Edit Radio dialog state
  const [editingRadio, setEditingRadio] = useState<{
    router: RouterStatus;
    radio: WifiRadio;
  } | null>(null);
  const [radioEnabled, setRadioEnabled] = useState(true);
  const [radioChannel, setRadioChannel] = useState("Auto");
  const [radioWidth, setRadioWidth] = useState<20 | 40 | 80 | 160>(80);
  const [radioTxPower, setRadioTxPower] = useState(100);

  // Edit SSID dialog state
  const [editingSsid, setEditingSsid] = useState<{
    router: RouterStatus;
    ssid: WifiSsid;
  } | null>(null);
  const [ssidName, setSsidName] = useState("");
  const [ssidPassword, setSsidPassword] = useState("");
  const [showSsidPassword, setShowSsidPassword] = useState(false);
  const [ssidEnabled, setSsidEnabled] = useState(true);
  const [ssidHidden, setSsidHidden] = useState(false);

  // Guarded ConfirmWriteDialog state
  const [pendingWrite, setPendingWrite] = useState<PendingWifiWrite | null>(
    null,
  );

  // Timed Guest Wi-Fi state
  const [guestTimers, setGuestTimers] = useState<GuestWifiTimer[]>([]);
  const [guestRouterId, setGuestRouterId] = useState<string>("");
  const [guestDuration, setGuestDuration] = useState<"1h" | "2h" | "4h" | "8h">("2h");
  const [guestSsidDraft, setGuestSsidDraft] = useState("");
  const [guestPassDraft, setGuestPassDraft] = useState("");
  const [tickOffset, setTickOffset] = useState(0);

  const loadWifi = useCallback(async () => {
    if (routers.length === 0) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [results, timersRes] = await Promise.all([
        Promise.allSettled(
          routers.map((r) => api.getWifiConfig(r.router_id, false)),
        ),
        api.getGuestWifiTimers().catch(() => [] as GuestWifiTimer[]),
      ]);
      const next: Record<string, WifiConfig> = {};
      results.forEach((res, idx) => {
        const rid = routers[idx].router_id;
        if (res.status === "fulfilled") {
          next[rid] = res.value;
        }
      });
      setConfigs(next);
      setGuestTimers(timersRes);
      setTickOffset(0);
      if (Object.keys(next).length === 0) {
        setError("Unable to load Wi-Fi radio configuration from routers.");
      }
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to load Wi-Fi settings",
      );
    } finally {
      setLoading(false);
    }
  }, [routers]);

  useEffect(() => {
    void loadWifi();
  }, [loadWifi]);

  useEffect(() => {
    if (guestTimers.length === 0) return;
    const id = window.setInterval(() => {
      setTickOffset((t) => t + 1);
    }, 1000);
    return () => window.clearInterval(id);
  }, [guestTimers.length]);

  const effectiveGuestRouterId =
    guestRouterId || routers[0]?.router_id || "";

  const handleEnableGuestWifi = (e: React.FormEvent) => {
    e.preventDefault();
    const targetRouter = routers.find((r) => r.router_id === effectiveGuestRouterId);
    if (!targetRouter) return;
    const customSsid = guestSsidDraft.trim() || undefined;
    const customPass = guestPassDraft.trim() || undefined;
    setPendingWrite({
      routerId: targetRouter.router_id,
      routerLabel: `${targetRouter.name} (${targetRouter.model})`,
      title: `Enable Timed Guest Wi-Fi (${guestDuration})`,
      subtitle: `${targetRouter.name} · Auto-disables after ${guestDuration}`,
      previewFn: () =>
        api.enableGuestWifi(targetRouter.router_id, {
          duration: guestDuration,
          ssid: customSsid,
          password: customPass,
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.enableGuestWifi(targetRouter.router_id, {
          duration: guestDuration,
          ssid: customSsid,
          password: customPass,
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleDisableGuestTimer = (timer: GuestWifiTimer) => {
    const targetRouter = routers.find((r) => r.router_id === timer.router_id);
    setPendingWrite({
      routerId: timer.router_id,
      routerLabel: targetRouter
        ? `${targetRouter.name} (${targetRouter.model})`
        : timer.router_id,
      title: `Disable Guest Wi-Fi '${timer.ssid}'`,
      subtitle: `Stops timer & disables SSID #${timer.ssid_index}`,
      previewFn: () =>
        api.disableGuestWifi(timer.router_id, timer.ssid_index, {
          dry_run: true,
          confirm: false,
        }),
      applyFn: () =>
        api.disableGuestWifi(timer.router_id, timer.ssid_index, {
          dry_run: false,
          confirm: true,
        }),
    });
  };

  const handleOpenQr = async (routerId: string, ssidIndex: number) => {
    setQrOpen(true);
    setQrLoading(true);
    setQrError(null);
    setQrData(null);
    setQrSvg("");
    setCopiedPayload(false);
    try {
      const data = await api.getWifiQr(routerId, ssidIndex);
      const svg = await QRCode.toString(data.wifi_qr_payload, {
        type: "svg",
        margin: 2,
        width: 220,
        color: {
          dark: "#04140F",
          light: "#FFFFFF",
        },
      });
      setQrData(data);
      setQrSvg(svg);
    } catch (err) {
      setQrError(
        err instanceof Error ? err.message : "Failed to generate Wi-Fi QR",
      );
    } finally {
      setQrLoading(false);
    }
  };

  const handleCopyPayload = async () => {
    if (!qrData) return;
    try {
      await navigator.clipboard.writeText(qrData.wifi_qr_payload);
      setCopiedPayload(true);
      window.setTimeout(() => setCopiedPayload(false), 1600);
    } catch {
      // ignore clipboard errors
    }
  };

  const openEditRadio = (router: RouterStatus, radio: WifiRadio) => {
    setEditingRadio({ router, radio });
    setRadioEnabled(radio.enabled);
    setRadioChannel(radio.channel || "Auto");
    const validWidth = CHANNEL_WIDTHS.includes(
      radio.channel_width_mhz as 20 | 40 | 80 | 160,
    )
      ? (radio.channel_width_mhz as 20 | 40 | 80 | 160)
      : 40;
    setRadioWidth(validWidth);
    setRadioTxPower(radio.tx_power_percent);
  };

  const handleSubmitRadio = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingRadio) return;
    const { router, radio } = editingRadio;
    setEditingRadio(null);
    setPendingWrite({
      routerId: router.router_id,
      routerLabel: `${router.name} (${router.model})`,
      title: `Update ${radio.band} Radio`,
      subtitle: `${router.name} · Channel ${radioChannel}, ${radioWidth} MHz, ${radioTxPower}% Tx`,
      payload: {
        band: radio.band,
        radio_enabled: radioEnabled,
        channel: radioChannel,
        channel_width_mhz: radioWidth,
        tx_power_percent: radioTxPower,
      },
    });
  };

  const openEditSsid = (router: RouterStatus, ssid: WifiSsid) => {
    setEditingSsid({ router, ssid });
    setSsidName(ssid.ssid);
    setSsidPassword("");
    setShowSsidPassword(false);
    setSsidEnabled(ssid.enabled);
    setSsidHidden(ssid.hidden);
  };

  const handleSubmitSsid = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingSsid) return;
    const { router, ssid } = editingSsid;
    const trimmedSsid = ssidName.trim();
    if (!trimmedSsid) return;
    const trimmedPassword = ssidPassword.trim();
    setEditingSsid(null);
    setPendingWrite({
      routerId: router.router_id,
      routerLabel: `${router.name} (${router.model})`,
      title: `Update SSID #${ssid.index} (${ssid.band})`,
      subtitle: `${router.name} · ${trimmedSsid}`,
      payload: {
        ssid_index: ssid.index,
        ssid: trimmedSsid,
        ...(trimmedPassword ? { password: trimmedPassword } : {}),
        ssid_enabled: ssidEnabled,
        hidden: ssidHidden,
      },
    });
  };

  const handleToggleBandSteering = (router: RouterStatus, cfg: WifiConfig) => {
    const nextState = !cfg.band_steering_enabled;
    setPendingWrite({
      routerId: router.router_id,
      routerLabel: `${router.name} (${router.model})`,
      title: `${nextState ? "Enable" : "Disable"} Band Steering`,
      subtitle: `${router.name} (${router.model}) · Smart 2.4/5 GHz client steering`,
      payload: {
        band_steering_enabled: nextState,
      },
    });
  };

  if (loading && Object.keys(configs).length === 0) {
    return (
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <CardSkeleton />
        <CardSkeleton />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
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

      {/* Timed Guest Wi-Fi Card */}
      <section
        aria-label="Timed Guest Wi-Fi"
        className="rounded-xl p-5 flex flex-col gap-4"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Timer
              className="w-4 h-4"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <h2
              className="text-sm font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Timed Guest Wi-Fi
            </h2>
          </div>
          <StatusPill tone={guestTimers.length > 0 ? "ok" : "neutral"} mono>
            {guestTimers.length > 0
              ? `${guestTimers.length} active timer${guestTimers.length > 1 ? "s" : ""}`
              : "No active guest timers"}
          </StatusPill>
        </div>

        <form
          onSubmit={handleEnableGuestWifi}
          className="grid grid-cols-1 md:grid-cols-5 gap-3 items-end text-xs"
        >
          <label className="flex flex-col gap-1">
            <span style={{ color: "var(--text-secondary)" }}>Router</span>
            <select
              value={effectiveGuestRouterId}
              onChange={(e) => setGuestRouterId(e.target.value)}
              className="rounded-lg px-2.5 py-2 text-xs font-mono-tabular"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              {routers.map((r) => (
                <option key={r.router_id} value={r.router_id}>
                  {r.name} ({r.model})
                </option>
              ))}
            </select>
          </label>

          <div className="flex flex-col gap-1">
            <span style={{ color: "var(--text-secondary)" }}>Duration</span>
            <div className="grid grid-cols-4 gap-1">
              {(["1h", "2h", "4h", "8h"] as const).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setGuestDuration(d)}
                  className="rounded-lg py-2 text-xs font-mono-tabular font-semibold cursor-pointer"
                  style={{
                    backgroundColor:
                      guestDuration === d
                        ? "var(--accent-primary)"
                        : "var(--bg-surface-subtle)",
                    color:
                      guestDuration === d
                        ? "var(--accent-primary-ink)"
                        : "var(--text-primary)",
                    border: "1px solid var(--border-hairline)",
                  }}
                >
                  {d}
                </button>
              ))}
            </div>
          </div>

          <label className="flex flex-col gap-1">
            <span style={{ color: "var(--text-secondary)" }}>
              SSID Override (Optional)
            </span>
            <input
              type="text"
              value={guestSsidDraft}
              onChange={(e) => setGuestSsidDraft(e.target.value)}
              placeholder="Keep existing Guest SSID"
              className="rounded-lg px-2.5 py-2 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            />
          </label>

          <label className="flex flex-col gap-1">
            <span style={{ color: "var(--text-secondary)" }}>
              Passphrase Override (Optional)
            </span>
            <input
              type="password"
              value={guestPassDraft}
              onChange={(e) => setGuestPassDraft(e.target.value)}
              placeholder="Keep existing passphrase"
              className="rounded-lg px-2.5 py-2 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            />
          </label>

          <button
            type="submit"
            disabled={!effectiveGuestRouterId}
            className="rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{
              backgroundColor: "var(--accent-primary)",
              color: "var(--accent-primary-ink)",
            }}
          >
            Enable Guest ({guestDuration})
          </button>
        </form>

        {guestTimers.length > 0 && (
          <div className="flex flex-col gap-2 pt-2 border-t" style={{ borderColor: "var(--border-hairline)" }}>
            {guestTimers.map((timer) => {
              const rem = Math.max(0, timer.remaining_seconds - tickOffset);
              return (
                <div
                  key={`${timer.router_id}-${timer.ssid_index}`}
                  className="rounded-lg px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-3 text-xs"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--accent-soft-border)",
                  }}
                >
                  <div className="flex flex-wrap items-center gap-2.5">
                    <Clock className="w-4 h-4" style={{ color: "var(--accent-text)" }} aria-hidden="true" />
                    <span className="font-semibold" style={{ color: "var(--text-primary)" }}>
                      {timer.ssid}
                    </span>
                    <StatusPill tone="neutral" mono>
                      {timer.router_id} · SSID #{timer.ssid_index}
                    </StatusPill>
                    <StatusPill tone="ok" mono>
                      Expires in {formatCountdown(rem)}
                    </StatusPill>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => void handleOpenQr(timer.router_id, timer.ssid_index)}
                      className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold cursor-pointer"
                      style={{
                        backgroundColor: "var(--accent-primary)",
                        color: "var(--accent-primary-ink)",
                      }}
                    >
                      <QrCode className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Guest QR</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDisableGuestTimer(timer)}
                      className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                      style={{
                        backgroundColor: "var(--status-err-bg)",
                        color: "var(--status-err-text)",
                        border: "1px solid var(--status-err-border)",
                      }}
                    >
                      <span>Disable Early</span>
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        {routers.map((router) => {
          const cfg = configs[router.router_id];
          return (
            <section
              key={router.router_id}
              className="rounded-xl p-5 flex flex-col gap-5"
              style={{
                backgroundColor: "var(--bg-surface)",
                border: "1px solid var(--border-hairline)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2
                    className="text-base font-semibold m-0"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {router.name} ({router.model})
                  </h2>
                  <p
                    className="text-xs font-mono-tabular mt-1 m-0"
                    style={{ color: "var(--text-muted)" }}
                  >
                    {router.role === "primary_ont"
                      ? "Primary Gateway Wireless"
                      : "Secondary AP Wireless"}
                  </p>
                </div>

                {cfg && (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={cfg.band_steering_enabled}
                    aria-label={`Toggle band steering for ${router.name}`}
                    onClick={() => handleToggleBandSteering(router, cfg)}
                    className="inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium cursor-pointer transition-colors"
                    style={{
                      backgroundColor: cfg.band_steering_enabled
                        ? "var(--status-ok-bg)"
                        : "var(--bg-surface-subtle)",
                      color: cfg.band_steering_enabled
                        ? "var(--status-ok-text)"
                        : "var(--text-secondary)",
                      border: cfg.band_steering_enabled
                        ? "1px solid var(--status-ok-border)"
                        : "1px solid var(--border-hairline)",
                    }}
                  >
                    <span>
                      Band Steering: {cfg.band_steering_enabled ? "ON" : "OFF"}
                    </span>
                  </button>
                )}
              </div>

              {!cfg ? (
                <div
                  className="text-xs py-6 text-center"
                  style={{ color: "var(--text-muted)" }}
                >
                  Wi-Fi configuration unavailable for this router.
                </div>
              ) : (
                <>
                  {/* Radios rows */}
                  <div className="flex flex-col gap-2">
                    <h3
                      className="text-xs font-semibold m-0"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      Radio Interfaces
                    </h3>
                    <div
                      className="rounded-lg divide-y"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    >
                      {cfg.radios.map((radio) => (
                        <div
                          key={radio.band}
                          className="p-3.5 flex flex-wrap items-center justify-between gap-3"
                          style={{ borderColor: "var(--border-hairline)" }}
                        >
                          <div className="flex items-center gap-2.5">
                            <Radio
                              className="w-4 h-4 shrink-0"
                              style={{ color: "var(--accent-text)" }}
                              strokeWidth={1.75}
                              aria-hidden="true"
                            />
                            <div>
                              <div className="flex items-center gap-2">
                                <span
                                  className="text-sm font-semibold"
                                  style={{ color: "var(--text-primary)" }}
                                >
                                  {radio.band}
                                </span>
                                <span
                                  className="text-xs font-mono-tabular"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  {radio.standard}
                                </span>
                              </div>
                              <div
                                className="text-xs font-mono-tabular mt-0.5"
                                style={{ color: "var(--text-muted)" }}
                              >
                                Ch {radio.channel} · Tx {radio.tx_power_percent}%
                              </div>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <StatusPill tone="accent" mono>
                              {radio.channel_width_mhz} MHz
                            </StatusPill>
                            <StatusPill tone={radio.enabled ? "ok" : "neutral"}>
                              {radio.enabled ? "Enabled" : "Disabled"}
                            </StatusPill>
                            <button
                              type="button"
                              onClick={() => openEditRadio(router, radio)}
                              aria-label={`Edit ${radio.band} radio on ${router.name}`}
                              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                              style={{
                                backgroundColor: "var(--bg-surface)",
                                color: "var(--text-primary)",
                                border: "1px solid var(--border-hairline)",
                              }}
                            >
                              <SlidersHorizontal
                                className="w-3 h-3"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Edit Radio</span>
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* SSIDs list */}
                  <div className="flex flex-col gap-2">
                    <h3
                      className="text-xs font-semibold m-0"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      Broadcast SSIDs ({cfg.ssids.length})
                    </h3>
                    <div
                      className="rounded-lg divide-y"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    >
                      {cfg.ssids.map((ssid) => (
                        <div
                          key={`${ssid.index}-${ssid.ssid}`}
                          className="p-3.5 flex flex-wrap items-center justify-between gap-3"
                          style={{ borderColor: "var(--border-hairline)" }}
                        >
                          <div className="min-w-0 flex flex-col gap-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Wifi
                                className="w-3.5 h-3.5 shrink-0"
                                style={{ color: "var(--accent-text)" }}
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span
                                className="text-sm font-semibold truncate"
                                style={{ color: "var(--text-primary)" }}
                              >
                                {ssid.ssid}
                              </span>
                              <StatusPill tone="neutral" mono>
                                {ssid.band}
                              </StatusPill>
                              {!ssid.enabled && (
                                <StatusPill tone="err">Disabled</StatusPill>
                              )}
                              {ssid.is_guest && (
                                <StatusPill tone="warn">Guest</StatusPill>
                              )}
                              {ssid.hidden && (
                                <StatusPill
                                  tone="neutral"
                                  icon={
                                    <EyeOff
                                      className="w-3 h-3"
                                      aria-hidden="true"
                                    />
                                  }
                                >
                                  Hidden
                                </StatusPill>
                              )}
                            </div>

                            <div
                              className="flex flex-wrap items-center gap-3 text-xs font-mono-tabular"
                              style={{ color: "var(--text-muted)" }}
                            >
                              <span className="inline-flex items-center gap-1">
                                <Shield className="w-3 h-3" aria-hidden="true" />
                                {ssid.security_mode}
                              </span>
                              <span className="inline-flex items-center gap-1">
                                <Lock className="w-3 h-3" aria-hidden="true" />
                                {ssid.password_masked}
                              </span>
                              <span className="inline-flex items-center gap-1">
                                <Users className="w-3 h-3" aria-hidden="true" />
                                {ssid.associated_clients} clients
                              </span>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => openEditSsid(router, ssid)}
                              aria-label={`Edit SSID ${ssid.ssid} on ${router.name}`}
                              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer"
                              style={{
                                backgroundColor: "var(--bg-surface)",
                                color: "var(--text-primary)",
                                border: "1px solid var(--border-hairline)",
                              }}
                            >
                              <Pencil
                                className="w-3 h-3"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Edit</span>
                            </button>

                            <button
                              type="button"
                              disabled={!ssid.password_available}
                              onClick={() =>
                                handleOpenQr(router.router_id, ssid.index)
                              }
                              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
                              style={{
                                backgroundColor: "var(--accent-primary)",
                                color: "var(--accent-primary-ink)",
                              }}
                            >
                              <QrCode
                                className="w-3.5 h-3.5"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                              <span>Show QR Code</span>
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </section>
          );
        })}
      </div>

      {/* Edit Radio Form <dialog> */}
      <ModalDialog
        open={editingRadio !== null}
        onClose={() => setEditingRadio(null)}
        title={
          editingRadio
            ? `Edit ${editingRadio.radio.band} Radio`
            : "Edit Wi-Fi Radio"
        }
        subtitle={
          editingRadio
            ? `${editingRadio.router.name} (${editingRadio.router.model}) · Opens dry-run preview before applying`
            : undefined
        }
      >
        {editingRadio && (
          <form onSubmit={handleSubmitRadio} className="flex flex-col gap-4">
            <label className="flex items-center justify-between gap-3 text-xs cursor-pointer">
              <span
                className="font-semibold"
                style={{ color: "var(--text-secondary)" }}
              >
                Radio Enabled
              </span>
              <input
                type="checkbox"
                checked={radioEnabled}
                onChange={(e) => setRadioEnabled(e.target.checked)}
                className="w-4 h-4"
              />
            </label>

            <div>
              <div className="flex items-center justify-between gap-2 mb-1.5">
                <label
                  htmlFor="wifi-radio-channel"
                  className="block text-xs font-semibold"
                  style={{ color: "var(--text-secondary)" }}
                >
                  Channel
                </label>
                {editingRadio.radio.country_code && (
                  <span
                    className="text-[11px] font-mono-tabular px-2 py-0.5 rounded-md"
                    style={{
                      backgroundColor: "var(--bg-surface-subtle)",
                      color: "var(--text-muted)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    Region: {editingRadio.radio.country_code}
                  </span>
                )}
              </div>
              <select
                id="wifi-radio-channel"
                value={radioChannel}
                onChange={(e) => setRadioChannel(e.target.value)}
                className="w-full rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-strong)",
                }}
              >
                {(() => {
                  const allowed = editingRadio.radio.allowed_channels ?? [];
                  const base =
                    allowed.length > 0
                      ? ["Auto", ...allowed.map(String)]
                      : editingRadio.radio.band === "2.4GHz"
                        ? CHANNELS_24
                        : CHANNELS_5;
                  const opts = base.some(
                    (c) => c.toLowerCase() === radioChannel.toLowerCase(),
                  )
                    ? base
                    : [radioChannel, ...base];
                  return opts.map((ch) => (
                    <option key={ch} value={ch}>
                      {ch === "Auto" ? "Auto" : `Channel ${ch}`}
                    </option>
                  ));
                })()}
              </select>
            </div>

            <div>
              <span
                className="block text-xs font-semibold mb-1.5"
                style={{ color: "var(--text-secondary)" }}
              >
                Channel Width (MHz)
              </span>
              <div className="grid grid-cols-4 gap-2">
                {CHANNEL_WIDTHS.map((w) => {
                  const active = radioWidth === w;
                  return (
                    <button
                      key={w}
                      type="button"
                      onClick={() => setRadioWidth(w)}
                      className="rounded-lg py-2 text-xs font-mono-tabular font-semibold cursor-pointer"
                      style={{
                        backgroundColor: active
                          ? "var(--accent-primary)"
                          : "var(--bg-surface-subtle)",
                        color: active
                          ? "var(--accent-primary-ink)"
                          : "var(--text-primary)",
                        border: active
                          ? "1px solid var(--accent-primary)"
                          : "1px solid var(--border-hairline)",
                      }}
                    >
                      {w} MHz
                    </button>
                  );
                })}
              </div>
              {editingRadio.radio.supported_widths_mhz.length > 0 && (
                <p
                  className="text-[11px] font-mono-tabular mt-1.5 m-0"
                  style={{ color: "var(--text-muted)" }}
                >
                  Reported supported widths:{" "}
                  {editingRadio.radio.supported_widths_mhz.join(" / ")} MHz
                </p>
              )}
            </div>

            <div>
              <div className="flex items-center justify-between text-xs mb-1.5">
                <label
                  htmlFor="wifi-radio-txpower"
                  className="font-semibold"
                  style={{ color: "var(--text-secondary)" }}
                >
                  Transmit Power
                </label>
                <span
                  className="font-mono-tabular font-semibold"
                  style={{ color: "var(--accent-text)" }}
                >
                  {radioTxPower}%
                </span>
              </div>
              <input
                id="wifi-radio-txpower"
                type="range"
                min={10}
                max={100}
                step={5}
                value={radioTxPower}
                onChange={(e) => setRadioTxPower(Number(e.target.value))}
                className="w-full"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingRadio(null)}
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
                className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                Preview Changes
              </button>
            </div>
          </form>
        )}
      </ModalDialog>

      {/* Edit SSID Form <dialog> */}
      <ModalDialog
        open={editingSsid !== null}
        onClose={() => setEditingSsid(null)}
        title={
          editingSsid
            ? `Edit SSID #${editingSsid.ssid.index}`
            : "Edit SSID"
        }
        subtitle={
          editingSsid
            ? `${editingSsid.router.name} (${editingSsid.ssid.band}) · Opens dry-run preview before applying`
            : undefined
        }
      >
        {editingSsid && (
          <form onSubmit={handleSubmitSsid} className="flex flex-col gap-4">
            <div>
              <label
                htmlFor="wifi-ssid-name"
                className="block text-xs font-semibold mb-1.5"
                style={{ color: "var(--text-secondary)" }}
              >
                SSID Network Name
              </label>
              <input
                id="wifi-ssid-name"
                type="text"
                required
                maxLength={32}
                value={ssidName}
                onChange={(e) => setSsidName(e.target.value)}
                placeholder="e.g. Lab-Net-5G"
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
                htmlFor="wifi-ssid-password"
                className="block text-xs font-semibold mb-1.5"
                style={{ color: "var(--text-secondary)" }}
              >
                New Wi-Fi Password (optional)
              </label>
              <div className="relative">
                <input
                  id="wifi-ssid-password"
                  type={showSsidPassword ? "text" : "password"}
                  minLength={8}
                  maxLength={63}
                  value={ssidPassword}
                  onChange={(e) => setSsidPassword(e.target.value)}
                  placeholder="Leave blank to keep existing passphrase"
                  autoComplete="new-password"
                  className="w-full rounded-lg pl-3 pr-10 py-2 text-sm"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    color: "var(--text-primary)",
                    border: "1px solid var(--border-strong)",
                  }}
                />
                <button
                  type="button"
                  onClick={() => setShowSsidPassword((v) => !v)}
                  aria-label={
                    showSsidPassword ? "Hide password" : "Show password"
                  }
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 cursor-pointer"
                  style={{ color: "var(--text-muted)" }}
                >
                  {showSsidPassword ? (
                    <EyeOff className="w-4 h-4" aria-hidden="true" />
                  ) : (
                    <Eye className="w-4 h-4" aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            <div className="flex flex-col gap-2.5">
              <label className="flex items-center justify-between gap-3 text-xs cursor-pointer">
                <span
                  className="font-semibold"
                  style={{ color: "var(--text-secondary)" }}
                >
                  SSID Enabled
                </span>
                <input
                  type="checkbox"
                  checked={ssidEnabled}
                  onChange={(e) => setSsidEnabled(e.target.checked)}
                  className="w-4 h-4"
                />
              </label>

              <label className="flex items-center justify-between gap-3 text-xs cursor-pointer">
                <span
                  className="font-semibold"
                  style={{ color: "var(--text-secondary)" }}
                >
                  Hide SSID Broadcast
                </span>
                <input
                  type="checkbox"
                  checked={ssidHidden}
                  onChange={(e) => setSsidHidden(e.target.checked)}
                  className="w-4 h-4"
                />
              </label>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingSsid(null)}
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
                className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                Preview Changes
              </button>
            </div>
          </form>
        )}
      </ModalDialog>

      {/* Guarded Dry-Run -> Confirm Dialog */}
      {pendingWrite && (
        <ConfirmWriteDialog
          open={pendingWrite !== null}
          onClose={() => setPendingWrite(null)}
          title={pendingWrite.title}
          subtitle={pendingWrite.subtitle}
          targetLabel={pendingWrite.routerLabel}
          moduleName="wifi"
          actionLabel="Confirm & Apply Wi-Fi"
          previewFn={() =>
            pendingWrite.previewFn
              ? pendingWrite.previewFn()
              : api.updateWifiConfig(pendingWrite.routerId, {
                  ...(pendingWrite.payload ?? {}),
                  dry_run: true,
                  confirm: false,
                })
          }
          applyFn={() =>
            pendingWrite.applyFn
              ? pendingWrite.applyFn()
              : api.updateWifiConfig(pendingWrite.routerId, {
                  ...(pendingWrite.payload ?? {}),
                  dry_run: false,
                  confirm: true,
                })
          }
          onApplied={async () => {
            await loadWifi();
            await onUpdated?.();
          }}
        />
      )}

      {/* Wi-Fi QR Code Modal (<dialog>) */}
      <ModalDialog
        open={qrOpen}
        onClose={() => setQrOpen(false)}
        title={qrData ? `Join ${qrData.ssid}` : "Wi-Fi QR Code"}
        subtitle={
          qrData
            ? `${qrData.router_id} · ${qrData.security_mode}${qrData.hidden ? " · Hidden SSID" : ""}`
            : "Local SVG QR code (zero external requests)"
        }
      >
        {qrLoading ? (
          <div
            className="py-10 text-center text-xs"
            style={{ color: "var(--text-muted)" }}
          >
            Generating local SVG QR code...
          </div>
        ) : qrError ? (
          <div
            role="alert"
            className="rounded-lg p-3 text-xs"
            style={{
              backgroundColor: "var(--status-err-bg)",
              border: "1px solid var(--status-err-border)",
              color: "var(--status-err-text)",
            }}
          >
            {qrError}
          </div>
        ) : qrData ? (
          <div className="flex flex-col items-center gap-4">
            <div
              className="p-4 rounded-xl bg-white"
              style={{ border: "1px solid var(--border-strong)" }}
              // Local SVG generated strictly by npm `qrcode` package
              dangerouslySetInnerHTML={{ __html: qrSvg }}
            />

            <div className="w-full flex flex-col gap-2">
              <div
                className="text-[11px] font-medium"
                style={{ color: "var(--text-muted)" }}
              >
                Wi-Fi QR Payload
              </div>
              <div
                className="flex items-center justify-between gap-2 rounded-lg px-3 py-2 font-mono-tabular text-xs break-all"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                <span>{qrData.wifi_qr_payload}</span>
                <button
                  type="button"
                  onClick={handleCopyPayload}
                  aria-label="Copy Wi-Fi QR payload"
                  className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium shrink-0 cursor-pointer"
                  style={{
                    backgroundColor: "var(--bg-surface)",
                    border: "1px solid var(--border-hairline)",
                    color: "var(--accent-text)",
                  }}
                >
                  {copiedPayload ? (
                    <>
                      <Check className="w-3 h-3" aria-hidden="true" />
                      <span>Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3 h-3" aria-hidden="true" />
                      <span>Copy</span>
                    </>
                  )}
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </ModalDialog>
    </div>
  );
}
