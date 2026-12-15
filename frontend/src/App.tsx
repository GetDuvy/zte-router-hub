import { useCallback, useEffect, useState } from "react";
import { AlertCircle, ShieldAlert, ShieldCheck } from "lucide-react";
import { api, ApiError } from "./api/client";
import type {
  HealthResponse,
  MergedDeviceList,
  NavSection,
  RouterStatus,
  ThemePreference,
  UnknownDeviceRecord,
} from "./types/api";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { OverviewView } from "./views/OverviewView";
import { TopologyView } from "./views/TopologyView";
import { DevicesView } from "./views/DevicesView";
import { WifiView } from "./views/WifiView";
import { WifiAnalyzerView } from "./views/WifiAnalyzerView";
import { NetworkSafetyView } from "./views/NetworkSafetyView";
import { AuditView } from "./views/AuditView";
import { SettingsView } from "./views/SettingsView";

const SECTION_TITLES: Record<NavSection, string> = {
  overview: "Overview & Optical Telemetry",
  topology: "Interactive Network Topology",
  devices: "Connected Devices",
  wifi: "Wi-Fi Radios & SSIDs",
  analyzer: "Wi-Fi Analyzer & Spectrum Scanner",
  network: "Network, DHCP & Safety",
  audit: "Audit Log & Snapshots",
  settings: "Router Credentials & MCP",
};

function readInitialTheme(): ThemePreference {
  try {
    const saved = localStorage.getItem("zte-hub-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // ignore storage access issues
  }
  return "dark";
}

function applyThemeToDocument(theme: ThemePreference) {
  try {
    localStorage.setItem("zte-hub-theme", theme);
  } catch {
    // ignore storage access issues
  }
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute("content", theme);
  }
  document.documentElement.dataset.theme = theme;
}

export default function App() {
  const [section, setSection] = useState<NavSection>("overview");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [theme, setTheme] = useState<ThemePreference>(readInitialTheme);

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [routers, setRouters] = useState<RouterStatus[]>([]);
  const [devices, setDevices] = useState<MergedDeviceList | null>(null);
  const [unknownDevices, setUnknownDevices] = useState<UnknownDeviceRecord[]>([]);
  const [trustingMac, setTrustingMac] = useState<string | null>(null);
  const [initialLoading, setInitialLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [pollingActionBusy, setPollingActionBusy] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);

  useEffect(() => {
    applyThemeToDocument(theme);
  }, [theme]);

  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === "zte-hub-theme" && (e.newValue === "light" || e.newValue === "dark")) {
        setTheme(e.newValue);
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const loadSnapshot = useCallback(async () => {
    try {
      const [h, r, d, u] = await Promise.all([
        api.getHealth(),
        api.getRouters(),
        api.getDevices(),
        api.getUnknownDevices().catch(() => [] as UnknownDeviceRecord[]),
      ]);
      setHealth(h);
      setRouters(r);
      setDevices(d);
      setUnknownDevices(u);
      setBannerError(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setBannerError(
          `${err.code}: ${err.message}${
            err.retryAfterSeconds ? ` (retry in ${err.retryAfterSeconds}s)` : ""
          }`,
        );
      } else {
        setBannerError(
          err instanceof Error
            ? err.message
            : "Unable to connect to ZTE Router Hub backend.",
        );
      }
    } finally {
      setInitialLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSnapshot();
  }, [loadSnapshot]);

  useEffect(() => {
    const intervalMs = Math.max(3000, (health?.poll_interval_seconds ?? 10) * 1000);
    const id = window.setInterval(() => {
      void loadSnapshot();
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [health?.poll_interval_seconds, loadSnapshot]);

  const handleManualRefresh = async () => {
    setRefreshing(true);
    try {
      await Promise.allSettled(
        routers.map((r) => api.getRouterStatus(r.router_id, true)),
      );
      await loadSnapshot();
    } finally {
      setRefreshing(false);
    }
  };

  const handlePausePolling = async () => {
    setPollingActionBusy(true);
    try {
      await api.pausePolling();
      await loadSnapshot();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : "Failed to pause polling.");
    } finally {
      setPollingActionBusy(false);
    }
  };

  const handleResumePolling = async () => {
    setPollingActionBusy(true);
    try {
      await api.resumePolling();
      await loadSnapshot();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : "Failed to resume polling.");
    } finally {
      setPollingActionBusy(false);
    }
  };

  const handleToggleTheme = () => {
    const root = document.documentElement;
    root.classList.add("theme-switching");
    void root.offsetHeight;
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        root.classList.remove("theme-switching");
      });
    });
  };

  const handleQuickTrust = async (mac: string) => {
    setTrustingMac(mac);
    try {
      await api.trustDevice(mac, true);
      await loadSnapshot();
    } finally {
      setTrustingMac(null);
    }
  };

  return (
    <div
      className="min-h-screen flex"
      style={{
        backgroundColor: "var(--bg-canvas)",
        color: "var(--text-primary)",
      }}
    >
      <Sidebar
        active={section}
        onSelect={setSection}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
        deviceCount={devices?.online_count}
        routerCount={routers.length}
      />

      <div className="flex-1 min-w-0 flex flex-col">
        <TopBar
          title={SECTION_TITLES[section]}
          health={health}
          routers={routers}
          theme={theme}
          onToggleTheme={handleToggleTheme}
          onPausePolling={() => void handlePausePolling()}
          onResumePolling={() => void handleResumePolling()}
          onRefresh={() => void handleManualRefresh()}
          onOpenMobileNav={() => setMobileNavOpen(true)}
          refreshing={refreshing}
          pollingActionBusy={pollingActionBusy}
        />

        <main className="flex-1 px-4 sm:px-6 py-6 max-w-[1440px] w-full mx-auto">
          {bannerError && (
            <div
              role="alert"
              className="mb-5 rounded-xl px-4 py-3 text-xs flex items-center gap-2.5"
              style={{
                backgroundColor: "var(--status-err-bg)",
                border: "1px solid var(--status-err-border)",
                color: "var(--status-err-text)",
              }}
            >
              <AlertCircle className="w-4 h-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
              <span>{bannerError}</span>
            </div>
          )}

          {unknownDevices.length > 0 && (
            <div
              role="status"
              className="mb-5 rounded-xl px-4 py-3 text-xs flex flex-wrap items-center justify-between gap-3"
              style={{
                backgroundColor: "var(--status-warn-bg)",
                border: "1px solid var(--status-warn-border)",
                color: "var(--status-warn-text)",
              }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <ShieldAlert className="w-4 h-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                <span>
                  <strong>{unknownDevices.length} untrusted/new device{unknownDevices.length > 1 ? "s" : ""}</strong>{" "}
                  detected in local registry:
                </span>
                {unknownDevices.slice(0, 3).map((u) => (
                  <button
                    key={u.mac}
                    type="button"
                    disabled={trustingMac === u.mac}
                    onClick={() => void handleQuickTrust(u.mac)}
                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-mono-tabular font-semibold cursor-pointer disabled:opacity-50"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      color: "var(--text-primary)",
                      border: "1px solid var(--border-hairline)",
                    }}
                    title={`Click to mark ${u.mac} trusted`}
                  >
                    <ShieldCheck className="w-3 h-3" aria-hidden="true" />
                    <span>
                      Trust {u.last_hostname || u.vendor || u.mac}
                    </span>
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={() => setSection("devices")}
                className="rounded-lg px-2.5 py-1 text-xs font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                Review in Devices
              </button>
            </div>
          )}

          <div key={section} className="view-enter">
            {section === "overview" && (
              <OverviewView
                routers={routers}
                devices={devices}
                loading={initialLoading}
                theme={theme}
                pollingPaused={health?.polling_paused ?? false}
                onNavigateDevices={() => setSection("devices")}
                onNavigateTopology={() => setSection("topology")}
                onUpdated={loadSnapshot}
              />
            )}

            {section === "topology" && (
              <TopologyView
                onNavigate={setSection}
                pollingPaused={health?.polling_paused ?? false}
                theme={theme}
              />
            )}

            {section === "devices" && (
              <DevicesView
                devices={devices?.devices ?? []}
                routers={routers}
                loading={initialLoading}
                theme={theme}
                onUpdated={loadSnapshot}
              />
            )}

            {section === "wifi" && (
              <WifiView routers={routers} onUpdated={loadSnapshot} />
            )}

            {section === "analyzer" && (
              <WifiAnalyzerView
                routers={routers}
                theme={theme}
                onUpdated={loadSnapshot}
              />
            )}

            {section === "network" && (
              <NetworkSafetyView routers={routers} onUpdated={loadSnapshot} />
            )}

            {section === "audit" && <AuditView routers={routers} />}

            {section === "settings" && (
              <SettingsView onConfigUpdated={loadSnapshot} />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
