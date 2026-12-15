import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  CheckCircle2,
  MapPinOff,
  Radar,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Star,
  Wifi,
} from "lucide-react";
import { api, ApiError } from "../api/client";
import type {
  ChannelScore,
  RouterChannelAssignment,
  RouterStatus,
  ThemePreference,
  WifiAccessPoint,
  WifiChannelRecommendationsResponse,
  WifiScanResponse,
  WifiUpdateRequest,
  WriteResult,
} from "../types/api";
import { ConfirmWriteDialog } from "../components/ConfirmWriteDialog";
import { CardSkeleton } from "../components/Skeleton";
import { StatusPill } from "../components/StatusPill";
import {
  WifiSignalTimelineChart,
  type WifiRssiHistorySample,
} from "../components/WifiSignalTimelineChart";
import { WifiSpectrumChart } from "../components/WifiSpectrumChart";
import { formatTimestamp } from "../utils/format";

interface WifiAnalyzerViewProps {
  routers: RouterStatus[];
  theme: ThemePreference;
  onUpdated?: () => Promise<void>;
}

type BandTab = "2.4GHz" | "5GHz";
type AutoScanMode = "off" | "5s" | "10s";
type SortColumn =
  | "ownership"
  | "ssid"
  | "bssid"
  | "vendor"
  | "band"
  | "channel"
  | "rssi_dbm"
  | "standard"
  | "security";
type SortDir = "ascending" | "descending";

const TEXT_COLLATOR = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

function rssiTone(rssi: number): "ok" | "warn" | "err" {
  if (rssi >= -62) return "ok";
  if (rssi >= -75) return "warn";
  return "err";
}

function rssiBarColor(rssi: number): string {
  if (rssi >= -62) return "var(--accent-primary)";
  if (rssi >= -75) return "var(--status-warn-border)";
  return "var(--status-err-border)";
}

function scoreTone(score: number): "ok" | "warn" | "err" {
  if (score >= 70) return "ok";
  if (score >= 45) return "warn";
  return "err";
}

function StarRating({ stars }: { stars: number }) {
  return (
    <span
      className="inline-flex items-center gap-0.5"
      aria-label={`${stars} out of 5 stars`}
    >
      {[1, 2, 3, 4, 5].map((n) => (
        <Star
          key={n}
          className="w-3.5 h-3.5"
          strokeWidth={1.75}
          aria-hidden="true"
          style={{
            color:
              n <= stars ? "var(--accent-text)" : "var(--border-strong)",
            fill: n <= stars ? "var(--accent-text)" : "transparent",
          }}
        />
      ))}
    </span>
  );
}

export function WifiAnalyzerView({
  routers,
  theme,
  onUpdated,
}: WifiAnalyzerViewProps) {
  const [activeBand, setActiveBand] = useState<BandTab>("2.4GHz");
  const [autoScan, setAutoScan] = useState<AutoScanMode>("off");
  const [allowDfs, setAllowDfs] = useState(false);

  const [scanData, setScanData] = useState<WifiScanResponse | null>(null);
  const [recommendations, setRecommendations] =
    useState<WifiChannelRecommendationsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [errorInfo, setErrorInfo] = useState<{
    code: string;
    message: string;
  } | null>(null);

  // Rolling 120s RSSI history + pinned BSSIDs
  const [history, setHistory] = useState<WifiRssiHistorySample[]>([]);
  const [pinnedBssids, setPinnedBssids] = useState<string[]>([]);
  const initializedPinsRef = useRef(false);

  // Access Points table filtering & sorting
  const [searchQuery, setSearchQuery] = useState("");
  const [tableBandFilter, setTableBandFilter] = useState<
    "all" | "2.4GHz" | "5GHz"
  >("all");
  const [ownershipFilter, setOwnershipFilter] = useState<
    "all" | "owned" | "repeater" | "neighbor"
  >("all");
  const [classifyingBssid, setClassifyingBssid] = useState<string | null>(null);
  const [sortCol, setSortCol] = useState<SortColumn>("rssi_dbm");
  const [sortDir, setSortDir] = useState<SortDir>("descending");
  const [sortAnnouncement, setSortAnnouncement] = useState("");

  // Guarded ConfirmWriteDialog for 1-click best-pair optimizer
  const [optimizerOpen, setOptimizerOpen] = useState(false);
  const [optimizerBand, setOptimizerBand] = useState<BandTab>("2.4GHz");

  const runScan = useCallback(
    async (refresh: boolean, dfsFlag = allowDfs) => {
      setScanning(true);
      try {
        const scanRes = await api.scanWifi({ band: "all", refresh });
        const recRes = await api.getWifiChannelRecommendations(dfsFlag);

        setScanData(scanRes);
        setRecommendations(recRes);
        setErrorInfo(null);

        const nowMs = Date.now();
        const rssiMap: Record<string, number> = {};
        scanRes.access_points.forEach((ap) => {
          rssiMap[ap.bssid] = ap.rssi_dbm;
        });

        setHistory((prev) => {
          const cutoff = nowMs - 120_000;
          const pruned = prev.filter((item) => item.timestampMs >= cutoff);
          return [
            ...pruned,
            {
              timestampMs: nowMs,
              timestampIso: scanRes.scanned_at,
              rssiByBssid: rssiMap,
            },
          ].slice(-60);
        });

        if (!initializedPinsRef.current && scanRes.access_points.length > 0) {
          initializedPinsRef.current = true;
          const owned = scanRes.access_points
            .filter((ap) => ap.ownership !== "neighbor")
            .map((ap) => ap.bssid);
          const topNeighbors = scanRes.access_points
            .filter((ap) => ap.ownership === "neighbor")
            .slice(0, 3)
            .map((ap) => ap.bssid);
          setPinnedBssids(Array.from(new Set([...owned, ...topNeighbors])));
        }
      } catch (err) {
        if (err instanceof ApiError) {
          setErrorInfo({ code: err.code, message: err.message });
        } else {
          setErrorInfo({
            code: "WIFI_SCAN_UNAVAILABLE",
            message:
              err instanceof Error
                ? err.message
                : "Unable to complete Wi-Fi spectrum scan.",
          });
        }
      } finally {
        setLoading(false);
        setScanning(false);
      }
    },
    [allowDfs],
  );

  useEffect(() => {
    void runScan(false, allowDfs);
  }, [runScan, allowDfs]);

  useEffect(() => {
    if (autoScan === "off") return;
    const ms = autoScan === "5s" ? 5000 : 10_000;
    const id = window.setInterval(() => {
      void runScan(true, allowDfs);
    }, ms);
    return () => window.clearInterval(id);
  }, [autoScan, allowDfs, runScan]);

  const handleTogglePin = (bssid: string) => {
    setPinnedBssids((prev) =>
      prev.includes(bssid)
        ? prev.filter((item) => item !== bssid)
        : [...prev, bssid],
    );
  };

  const activeBandRec =
    activeBand === "2.4GHz"
      ? recommendations?.band_24ghz
      : recommendations?.band_5ghz;

  const visibleChannelCards: ChannelScore[] = useMemo(() => {
    const all = activeBandRec?.channels ?? [];
    if (activeBand === "2.4GHz") {
      return all.filter((c) => c.channel === 1 || c.channel === 6 || c.channel === 11);
    }
    return all.filter((c) => allowDfs || !c.is_dfs);
  }, [activeBand, activeBandRec, allowDfs]);

  const optimizerAssignments: RouterChannelAssignment[] = useMemo(() => {
    const rec =
      optimizerBand === "2.4GHz"
        ? recommendations?.band_24ghz
        : recommendations?.band_5ghz;
    return rec?.best_pair ?? [];
  }, [optimizerBand, recommendations]);

  const executeBatchWifiUpdate = async (
    assignments: RouterChannelAssignment[],
    dryRun: boolean,
    confirm: boolean,
  ): Promise<WriteResult> => {
    const targets = assignments.length > 0 ? assignments : [];
    const beforeMap: Record<string, unknown> = {};
    const afterMap: Record<string, unknown> = {};
    const targetPayloadMap: Record<string, unknown> = {};
    const warnings: string[] = [];
    const perRouter: Array<Record<string, unknown>> = [];
    const snapshotIds: string[] = [];
    let allApplied = true;
    let errorCode: string | null = null;

    for (const item of targets) {
      const payload: WifiUpdateRequest = {
        band: item.band,
        channel: String(item.recommended_channel),
        channel_width_mhz: item.recommended_width_mhz,
        dry_run: dryRun,
        confirm,
      };
      const res = await api.updateWifiConfig(item.router_id, payload);
      beforeMap[item.router_id] = res.before;
      afterMap[item.router_id] = res.after;
      targetPayloadMap[item.router_id] = res.target_payload;
      warnings.push(...res.warnings);
      if (res.snapshot_id) snapshotIds.push(res.snapshot_id);
      if (confirm && !res.applied) {
        allApplied = false;
        errorCode = res.error_code ?? "WRITE_NOT_PERSISTED";
      }
      perRouter.push({
        router_id: item.router_id,
        status: res.applied
          ? `Ch ${item.recommended_channel} (${item.recommended_width_mhz} MHz)`
          : res.error_code === "WRITE_NOT_PERSISTED"
            ? "WRITE_NOT_PERSISTED"
            : `preview Ch ${item.recommended_channel}`,
        ok: dryRun ? true : res.applied,
        error: confirm && !res.applied ? (res.error_code ?? "WRITE_NOT_PERSISTED") : undefined,
        snapshot_id: res.snapshot_id,
      });
    }

    return {
      router_id: null,
      module: "wifi",
      action: "wifi.optimize_pair",
      dry_run: dryRun,
      applied: !dryRun && allApplied,
      error_code: !dryRun ? errorCode : null,
      snapshot_id: snapshotIds.join(", ") || null,
      before: beforeMap,
      after: afterMap,
      target_payload: targetPayloadMap,
      warnings: Array.from(new Set(warnings)),
      per_router_results: perRouter,
    };
  };

  const handleClassifyBssid = async (
    ap: WifiAccessPoint,
    nextClass: "owned_repeater" | "neighbor",
  ) => {
    setClassifyingBssid(ap.bssid);
    try {
      await api.classifyWifiBssid(ap.bssid, {
        classification: nextClass,
        label: nextClass === "owned_repeater" ? ap.ssid : null,
      });
      await runScan(false, allowDfs);
      await onUpdated?.();
    } catch (err) {
      setErrorInfo({
        code: err instanceof ApiError ? err.code : "CLASSIFY_ERROR",
        message:
          err instanceof Error ? err.message : "Failed to classify BSSID.",
      });
    } finally {
      setClassifyingBssid(null);
    }
  };

  // Filtered & sorted AP rows
  const filteredSortedAps: WifiAccessPoint[] = useMemo(() => {
    const raw = scanData?.access_points ?? [];
    const q = searchQuery.trim().toLowerCase();

    const filtered = raw.filter((ap) => {
      if (tableBandFilter !== "all" && ap.band !== tableBandFilter) return false;
      if (
        ownershipFilter === "owned" &&
        (ap.ownership === "neighbor" || ap.ownership === "owned_repeater")
      )
        return false;
      if (
        ownershipFilter === "repeater" &&
        ap.ownership !== "owned_repeater"
      )
        return false;
      if (ownershipFilter === "neighbor" && ap.ownership !== "neighbor")
        return false;
      if (q) {
        const hay = `${ap.ssid} ${ap.bssid} ${ap.vendor ?? ""} ${ap.ownership} ${ap.security}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const factor = sortDir === "ascending" ? 1 : -1;
    return filtered.slice().sort((a, b) => {
      switch (sortCol) {
        case "channel":
          return factor * (a.channel - b.channel || a.channel_width_mhz - b.channel_width_mhz);
        case "rssi_dbm":
          return factor * (a.rssi_dbm - b.rssi_dbm);
        case "ownership":
          return factor * TEXT_COLLATOR.compare(a.ownership, b.ownership);
        case "ssid":
          return factor * TEXT_COLLATOR.compare(a.ssid, b.ssid);
        case "bssid":
          return factor * TEXT_COLLATOR.compare(a.bssid, b.bssid);
        case "vendor":
          return (
            factor *
            TEXT_COLLATOR.compare(a.vendor ?? "", b.vendor ?? "")
          );
        case "band":
          return factor * TEXT_COLLATOR.compare(a.band, b.band);
        case "standard":
          return factor * TEXT_COLLATOR.compare(a.standard, b.standard);
        case "security":
          return factor * TEXT_COLLATOR.compare(a.security, b.security);
      }
    });
  }, [
    scanData,
    searchQuery,
    tableBandFilter,
    ownershipFilter,
    sortCol,
    sortDir,
  ]);

  const handleSort = (col: SortColumn, label: string) => {
    const nextDir: SortDir =
      sortCol === col
        ? sortDir === "ascending"
          ? "descending"
          : "ascending"
        : col === "rssi_dbm"
          ? "descending"
          : "ascending";
    setSortCol(col);
    setSortDir(nextDir);
    setSortAnnouncement(
      `Sorted by ${label}, ${nextDir}, ${filteredSortedAps.length} rows`,
    );
  };

  const renderSortHeader = (
    col: SortColumn,
    label: string,
    isNumeric = false,
  ) => {
    const isSorted = sortCol === col;
    return (
      <th
        scope="col"
        aria-sort={isSorted ? sortDir : undefined}
        className="p-0! text-xs font-semibold"
        style={{ color: "var(--text-secondary)" }}
      >
        <button
          type="button"
          aria-description="Sortable"
          onClick={() => handleSort(col, label)}
          className={`w-full min-h-[36px] px-3 py-2 flex items-center gap-1.5 cursor-pointer text-left hover:opacity-90 ${
            isNumeric ? "justify-between" : ""
          }`}
          style={{
            backgroundColor: "transparent",
            color: isSorted ? "var(--accent-text)" : "var(--text-secondary)",
          }}
        >
          <span>{label}</span>
          {isSorted ? (
            sortDir === "ascending" ? (
              <ArrowUp className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            ) : (
              <ArrowDown className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            )
          ) : (
            <ArrowUpDown
              className="w-3 h-3 shrink-0 opacity-45"
              aria-hidden="true"
            />
          )}
        </button>
      </th>
    );
  };

  if (loading && !scanData) {
    return (
      <div className="flex flex-col gap-5">
        <CardSkeleton />
        <CardSkeleton />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      {/* Top Toolbar */}
      <section
        aria-label="Wi-Fi Analyzer controls"
        className="rounded-xl p-4 flex flex-wrap items-center justify-between gap-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center gap-2.5">
          {/* Band Switcher */}
          <div
            role="group"
            aria-label="Spectrum band"
            className="inline-flex rounded-lg p-0.5"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
            }}
          >
            {(["2.4GHz", "5GHz"] as BandTab[]).map((b) => {
              const active = activeBand === b;
              return (
                <button
                  key={b}
                  type="button"
                  onClick={() => setActiveBand(b)}
                  aria-pressed={active}
                  className="rounded-md px-3 py-1.5 text-xs font-semibold cursor-pointer transition-colors"
                  style={{
                    backgroundColor: active
                      ? "var(--accent-primary)"
                      : "transparent",
                    color: active
                      ? "var(--accent-primary-ink)"
                      : "var(--text-secondary)",
                  }}
                >
                  {b === "2.4GHz" ? "2.4 GHz" : "5 GHz"}
                </button>
              );
            })}
          </div>

          {/* Live Auto-Scan Selector */}
          <div className="flex items-center gap-1.5">
            <span
              className="text-xs font-medium"
              style={{ color: "var(--text-muted)" }}
            >
              Auto-Scan:
            </span>
            <div
              role="group"
              aria-label="Live auto-scan interval"
              className="inline-flex rounded-lg p-0.5"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              {(["off", "5s", "10s"] as AutoScanMode[]).map((mode) => {
                const active = autoScan === mode;
                return (
                  <button
                    key={mode}
                    type="button"
                    onClick={() => setAutoScan(mode)}
                    aria-pressed={active}
                    className="rounded-md px-2.5 py-1 text-xs font-mono-tabular font-semibold cursor-pointer"
                    style={{
                      backgroundColor: active
                        ? "var(--bg-surface-elevated)"
                        : "transparent",
                      color: active
                        ? "var(--accent-text)"
                        : "var(--text-muted)",
                      border: active
                        ? "1px solid var(--accent-soft-border)"
                        : "1px solid transparent",
                    }}
                  >
                    {mode === "off" ? "Off" : mode}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Allow DFS toggle */}
          <label
            className="inline-flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-xs cursor-pointer select-none"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-secondary)",
            }}
          >
            <input
              type="checkbox"
              checked={allowDfs}
              onChange={(e) => setAllowDfs(e.target.checked)}
              className="accent-current"
            />
            <span>Allow 5 GHz DFS (52–144)</span>
          </label>
        </div>

        {/* Status pills + Scan Now */}
        <div className="flex flex-wrap items-center gap-2">
          {scanData && (
            <>
              <StatusPill tone="accent" mono>
                {scanData.scanner_backend}
              </StatusPill>
              <StatusPill tone="ok" mono>
                Owned: {scanData.owned_aps}
              </StatusPill>
              {(scanData.repeater_aps ?? 0) > 0 && (
                <StatusPill tone="accent" mono>
                  Repeaters: {scanData.repeater_aps}
                </StatusPill>
              )}
              <StatusPill tone="neutral" mono>
                Neighbors: {scanData.neighbor_aps}
              </StatusPill>
              <span
                className="text-[11px] font-mono-tabular"
                style={{ color: "var(--text-muted)" }}
              >
                {formatTimestamp(scanData.scanned_at)}
              </span>
            </>
          )}

          <button
            type="button"
            disabled={scanning}
            onClick={() => void runScan(true, allowDfs)}
            className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{
              backgroundColor: "var(--accent-primary)",
              color: "var(--accent-primary-ink)",
            }}
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${scanning ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            <span>{scanning ? "Scanning..." : "Scan Now"}</span>
          </button>
        </div>
      </section>

      {/* Location Permission / Scanner Error Banner */}
      {errorInfo && (
        <div
          role="alert"
          className="rounded-xl p-4 flex flex-wrap items-start justify-between gap-3 text-xs"
          style={{
            backgroundColor: "var(--status-err-bg)",
            border: "1px solid var(--status-err-border)",
            color: "var(--status-err-text)",
          }}
        >
          <div className="flex items-start gap-2.5">
            {errorInfo.code === "LOCATION_PERMISSION_REQUIRED" ? (
              <MapPinOff className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            ) : (
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            )}
            <div className="flex flex-col gap-1">
              <strong className="font-mono-tabular">{errorInfo.code}</strong>
              <span>{errorInfo.message}</span>
              {errorInfo.code === "LOCATION_PERMISSION_REQUIRED" && (
                <span className="opacity-90">
                  Windows requires Location Services enabled for desktop apps before{" "}
                  <code className="font-mono-tabular">wlanapi.dll</code> /{" "}
                  <code className="font-mono-tabular">netsh</code> can return nearby BSSIDs.
                </span>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={() => void runScan(true, allowDfs)}
            className="rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer"
            style={{
              backgroundColor: "var(--bg-surface)",
              color: "var(--text-primary)",
              border: "1px solid var(--border-hairline)",
            }}
          >
            Retry Scan
          </button>
        </div>
      )}

      {/* 1. Channel Spectrum Graph */}
      <section aria-label="Channel spectrum graph">
        <div className="folder-tab-header">
          <Radar
            className="w-3.5 h-3.5"
            style={{ color: "var(--accent-text)" }}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold">
            {activeBand} Channel Spectrum Graph
          </span>
        </div>
        <div className="folder-card-body p-4">
          <WifiSpectrumChart
            accessPoints={scanData?.access_points ?? []}
            band={activeBand}
            theme={theme}
          />
        </div>
      </section>

      {/* 2. Channel Ratings & 1-Click Optimizer Bar */}
      <section aria-label="Channel ratings and optimizer">
        <div className="folder-tab-header">
          <Sparkles
            className="w-3.5 h-3.5"
            style={{ color: "var(--accent-text)" }}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold">
            {activeBand} Channel Ratings &amp; 1-Click Pair Optimizer
          </span>
        </div>
        <div className="folder-card-body p-4 flex flex-col gap-4">
          {/* 1-Click Optimizer Bar */}
          {activeBandRec && activeBandRec.best_pair.length > 0 && (
            <div
              className="rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3"
              style={{
                backgroundColor: "var(--bg-surface-elevated)",
                border: "1px solid var(--accent-soft-border)",
              }}
            >
              <div className="flex flex-col gap-1.5">
                <div className="flex items-center gap-2 text-xs font-semibold">
                  <ShieldCheck
                    className="w-4 h-4"
                    style={{ color: "var(--accent-text)" }}
                    aria-hidden="true"
                  />
                  <span>
                    Recommended Non-Overlapping {activeBand} Pair
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  {activeBandRec.best_pair.map((item) => (
                    <span
                      key={item.router_id}
                      className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 font-mono-tabular"
                      style={{
                        backgroundColor: "var(--bg-surface)",
                        border: "1px solid var(--border-hairline)",
                        color: "var(--text-primary)",
                      }}
                    >
                      <strong>{item.router_name}</strong>
                      <span style={{ color: "var(--text-muted)" }}>
                        ({item.model})
                      </span>
                      <span>
                        Ch {item.current_channel ?? "—"} →{" "}
                        <strong style={{ color: "var(--accent-text)" }}>
                          Ch {item.recommended_channel}
                        </strong>{" "}
                        ({item.recommended_width_mhz} MHz)
                      </span>
                      <StatusPill tone={scoreTone(item.score)} mono>
                        {item.score}/100
                      </StatusPill>
                    </span>
                  ))}
                </div>
              </div>

              <button
                type="button"
                disabled={routers.length === 0}
                onClick={() => {
                  setOptimizerBand(activeBand);
                  setOptimizerOpen(true);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: "var(--accent-primary)",
                  color: "var(--accent-primary-ink)",
                }}
              >
                <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Apply Best Pair to Both Routers</span>
              </button>
            </div>
          )}

          {/* Star Rating Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {visibleChannelCards.map((ch) => {
              const isRec = activeBandRec?.best_pair.some(
                (p) => p.recommended_channel === ch.channel,
              );
              return (
                <div
                  key={ch.channel}
                  className="rounded-xl p-3 flex flex-col gap-2"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: isRec
                      ? "1px solid var(--accent-soft-border)"
                      : "1px solid var(--border-hairline)",
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-sm font-bold font-mono-tabular">
                        Ch {ch.channel}
                      </span>
                      {ch.is_dfs && (
                        <StatusPill tone="warn" mono>
                          DFS
                        </StatusPill>
                      )}
                      {isRec && (
                        <StatusPill tone="accent" mono>
                          Best
                        </StatusPill>
                      )}
                    </div>
                    <StatusPill tone={scoreTone(ch.score)} mono>
                      {ch.score}/100
                    </StatusPill>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <StarRating stars={ch.stars} />
                    <span
                      className="text-[11px] font-mono-tabular"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {ch.frequency_mhz} MHz
                    </span>
                  </div>

                  <div
                    className="flex flex-wrap items-center justify-between gap-1 text-[11px] font-mono-tabular"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    <span>
                      Co-ch: {ch.co_channel_aps} · Overlap: {ch.overlapping_aps}
                    </span>
                    <span>
                      {ch.strongest_neighbor_dbm != null
                        ? `Max ${ch.strongest_neighbor_dbm} dBm`
                        : "Clean"}
                    </span>
                  </div>

                  {ch.owned_router_ids.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {ch.owned_router_ids.map((rid) => (
                        <StatusPill key={rid} tone="ok" mono>
                          Active: {rid}
                        </StatusPill>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* All 2.4 GHz Channels 1..13 Strip */}
          {activeBand === "2.4GHz" && activeBandRec && (
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <span
                className="text-[11px] font-medium mr-1"
                style={{ color: "var(--text-muted)" }}
              >
                All 2.4 GHz (1–13):
              </span>
              {activeBandRec.channels.map((c) => (
                <span
                  key={c.channel}
                  className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-mono-tabular"
                  style={{
                    backgroundColor: c.preferred
                      ? "var(--accent-soft-bg)"
                      : "var(--bg-surface-subtle)",
                    border: "1px solid var(--border-hairline)",
                    color: c.preferred
                      ? "var(--accent-text)"
                      : "var(--text-secondary)",
                  }}
                >
                  <span>#{c.channel}</span>
                  <strong>{c.score}</strong>
                </span>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* 3. Time-Series Signal Graph */}
      <section aria-label="Time-series signal graph">
        <div className="folder-tab-header">
          <Wifi
            className="w-3.5 h-3.5"
            style={{ color: "var(--accent-text)" }}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold">
            Time-Series Signal Graph (Rolling 120s)
          </span>
        </div>
        <div className="folder-card-body p-4">
          <WifiSignalTimelineChart
            history={history}
            accessPoints={scanData?.access_points ?? []}
            band={activeBand}
            pinnedBssids={pinnedBssids}
            onTogglePin={handleTogglePin}
            theme={theme}
          />
        </div>
      </section>

      {/* 4. Sortable & Filterable Access Points Table */}
      <section aria-label="Detected access points table">
        <div className="folder-tab-header">
          <Wifi
            className="w-3.5 h-3.5"
            style={{ color: "var(--accent-text)" }}
            aria-hidden="true"
          />
          <span className="text-xs font-semibold">
            Detected Access Points ({filteredSortedAps.length})
          </span>
        </div>
        <div className="folder-card-body p-4 flex flex-col gap-3">
          {/* Filters */}
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="relative flex-1 min-w-[220px] max-w-sm">
              <Search
                className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                style={{ color: "var(--text-muted)" }}
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Filter by SSID, BSSID, vendor, security..."
                aria-label="Filter detected access points"
                className="w-full rounded-lg pl-8 pr-3 py-1.5 text-xs"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              />
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter by band"
                value={tableBandFilter}
                onChange={(e) =>
                  setTableBandFilter(
                    e.target.value as "all" | "2.4GHz" | "5GHz",
                  )
                }
                className="rounded-lg px-2.5 py-1.5 text-xs"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                <option value="all">All Bands</option>
                <option value="2.4GHz">2.4 GHz</option>
                <option value="5GHz">5 GHz</option>
              </select>

              <select
                aria-label="Filter by ownership"
                value={ownershipFilter}
                onChange={(e) =>
                  setOwnershipFilter(
                    e.target.value as "all" | "owned" | "repeater" | "neighbor",
                  )
                }
                className="rounded-lg px-2.5 py-1.5 text-xs"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                <option value="all">All APs</option>
                <option value="owned">Owned Routers</option>
                <option value="repeater">Owned Repeaters</option>
                <option value="neighbor">Neighbors Only</option>
              </select>
            </div>
          </div>

          <div
            role="status"
            className="sr-only"
          >
            {sortAnnouncement}
          </div>

          <div
            className="table-wrapper"
            role="region"
            aria-labelledby="wifi-ap-table-caption"
            tabIndex={0}
          >
            <table className="min-w-[820px] text-xs">
              <caption
                id="wifi-ap-table-caption"
                className="sr-only"
              >
                Detected Wi-Fi Access Points
              </caption>
              <thead>
                <tr>
                  {renderSortHeader("ownership", "Owner")}
                  {renderSortHeader("ssid", "SSID")}
                  {renderSortHeader("bssid", "BSSID")}
                  {renderSortHeader("vendor", "Vendor")}
                  {renderSortHeader("band", "Band")}
                  {renderSortHeader("channel", "Channel / Width", true)}
                  {renderSortHeader("rssi_dbm", "RSSI", true)}
                  {renderSortHeader("standard", "Wi-Fi Gen")}
                  {renderSortHeader("security", "Security")}
                  <th
                    scope="col"
                    className="px-3 py-2 text-right text-xs font-semibold"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    Classification
                  </th>
                </tr>
              </thead>
              <tbody>
                {filteredSortedAps.length === 0 ? (
                  <tr>
                    <td
                      colSpan={10}
                      className="text-center py-8"
                      style={{ color: "var(--text-muted)" }}
                    >
                      No access points match the current filters.
                    </td>
                  </tr>
                ) : (
                  filteredSortedAps.map((ap) => {
                    const isRepeater = ap.ownership === "owned_repeater";
                    const isRouterOwned =
                      ap.ownership !== "neighbor" && !isRepeater;
                    const pct = Math.max(
                      6,
                      Math.min(100, ap.signal_percent),
                    );
                    return (
                      <tr key={ap.bssid}>
                        <td>
                          {isRouterOwned ? (
                            <StatusPill tone="ok" mono>
                              Owned · {ap.ownership}
                            </StatusPill>
                          ) : isRepeater ? (
                            <StatusPill tone="accent" mono>
                              Owned Repeater
                            </StatusPill>
                          ) : (
                            <StatusPill tone="neutral">Neighbor</StatusPill>
                          )}
                        </td>
                        <td className="font-semibold">
                          <span
                            style={{
                              color: ap.hidden
                                ? "var(--text-muted)"
                                : "var(--text-primary)",
                            }}
                          >
                            {ap.ssid}
                          </span>
                        </td>
                        <td
                          className="font-mono-tabular"
                          style={{ color: "var(--text-secondary)" }}
                        >
                          {ap.bssid}
                        </td>
                        <td style={{ color: "var(--text-secondary)" }}>
                          {ap.vendor ?? "—"}
                        </td>
                        <td className="font-mono-tabular">{ap.band}</td>
                        <td className="font-mono-tabular">
                          <div className="flex items-center gap-1.5">
                            <span>
                              Ch {ap.channel} ({ap.channel_width_mhz} MHz)
                            </span>
                            {ap.is_dfs && (
                              <StatusPill tone="warn" mono>
                                DFS
                              </StatusPill>
                            )}
                          </div>
                        </td>
                        <td className="font-mono-tabular">
                          <div className="flex items-center gap-2 min-w-[115px]">
                            <StatusPill tone={rssiTone(ap.rssi_dbm)} mono>
                              {ap.rssi_dbm} dBm
                            </StatusPill>
                            <div
                              className="h-1.5 w-12 rounded-full overflow-hidden shrink-0"
                              style={{
                                backgroundColor: "var(--bg-surface-subtle)",
                              }}
                              aria-hidden="true"
                            >
                              <div
                                className="h-full rounded-full"
                                style={{
                                  width: `${pct}%`,
                                  backgroundColor: rssiBarColor(ap.rssi_dbm),
                                }}
                              />
                            </div>
                          </div>
                        </td>
                        <td style={{ color: "var(--text-secondary)" }}>
                          {ap.standard}
                        </td>
                        <td
                          className="font-mono-tabular"
                          style={{ color: "var(--text-secondary)" }}
                        >
                          {ap.security}
                        </td>
                        <td className="text-right">
                          {ap.ownership === "neighbor" ||
                          ap.ownership === "owned_repeater" ? (
                            <button
                              type="button"
                              disabled={classifyingBssid === ap.bssid}
                              onClick={() =>
                                void handleClassifyBssid(
                                  ap,
                                  ap.ownership === "owned_repeater"
                                    ? "neighbor"
                                    : "owned_repeater",
                                )
                              }
                              className="rounded-md px-2 py-1 text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                              style={{
                                backgroundColor: "var(--bg-surface-subtle)",
                                color:
                                  ap.ownership === "owned_repeater"
                                    ? "var(--text-secondary)"
                                    : "var(--accent-text)",
                                border: "1px solid var(--border-hairline)",
                              }}
                            >
                              {classifyingBssid === ap.bssid
                                ? "Saving…"
                                : ap.ownership === "owned_repeater"
                                  ? "Mark Neighbor"
                                  : "Mark Repeater"}
                            </button>
                          ) : (
                            <span
                              className="text-[11px]"
                              style={{ color: "var(--text-muted)" }}
                            >
                              Managed
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* Guarded Dry-Run + Confirm Modal for 1-Click Best Pair */}
      <ConfirmWriteDialog
        open={optimizerOpen}
        onClose={() => setOptimizerOpen(false)}
        title={`Apply Best ${optimizerBand} Channel Pair`}
        subtitle="Dry-run preview + automatic pre-write snapshot across both routers"
        targetLabel={
          optimizerAssignments.map((a) => `${a.router_name}: Ch ${a.recommended_channel}`).join(" · ") ||
          "Both Routers"
        }
        moduleName="wifi"
        actionLabel="Confirm & Apply Best Pair"
        previewKey={`${optimizerBand}-${optimizerAssignments.map((a) => `${a.router_id}:${a.recommended_channel}`).join(",")}`}
        previewFn={() =>
          executeBatchWifiUpdate(optimizerAssignments, true, false)
        }
        applyFn={() =>
          executeBatchWifiUpdate(optimizerAssignments, false, true)
        }
        onApplied={async () => {
          await runScan(true, allowDfs);
          if (onUpdated) {
            await onUpdated();
          }
        }}
      />
    </div>
  );
}
