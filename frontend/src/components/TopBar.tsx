import {
  AlertTriangle,
  FlaskConical,
  Lock,
  Menu,
  Moon,
  Pause,
  Play,
  RefreshCw,
  Sun,
} from "lucide-react";
import type { HealthResponse, RouterStatus, ThemePreference } from "../types/api";
import { StatusPill } from "./StatusPill";
import { formatTimestamp } from "../utils/format";

interface TopBarProps {
  title: string;
  health: HealthResponse | null;
  routers: RouterStatus[];
  theme: ThemePreference;
  onToggleTheme: () => void;
  onPausePolling: () => void;
  onResumePolling: () => void;
  onRefresh: () => void;
  onOpenMobileNav: () => void;
  refreshing: boolean;
  pollingActionBusy: boolean;
}

export function TopBar({
  title,
  health,
  routers,
  theme,
  onToggleTheme,
  onPausePolling,
  onResumePolling,
  onRefresh,
  onOpenMobileNav,
  refreshing,
  pollingActionBusy,
}: TopBarProps) {
  const isPaused = health?.polling_paused ?? false;
  const pollInterval = health?.poll_interval_seconds ?? 10;
  const isMock = health?.mock_mode ?? false;
  const hasLockedRouter = routers.some((r) => r.session.state === "locked");

  const latestPollAt = routers
    .map((r) => r.session.last_poll_at)
    .filter((v): v is string => Boolean(v))
    .sort()
    .at(-1);

  return (
    <header
      className="sticky top-0 z-30 border-b"
      style={{
        backgroundColor: "var(--bg-shell)",
        backgroundImage: "var(--horizon-gradient)",
        borderColor: "var(--border-hairline)",
      }}
    >
      <div className="px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
        {/* Left: mobile menu + current section title */}
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={onOpenMobileNav}
            aria-label="Open navigation menu"
            className="lg:hidden inline-flex items-center justify-center p-2 rounded-lg cursor-pointer btn-press"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-primary)",
            }}
          >
            <Menu className="w-4 h-4" strokeWidth={1.75} aria-hidden="true" />
          </button>

          <div className="min-w-0">
            <h1
              className="text-lg font-semibold tracking-tight truncate m-0"
              style={{ color: "var(--text-primary)" }}
            >
              {title}
            </h1>
          </div>
        </div>

        {/* Right: telemetry badges + polling controls + refresh + theme toggle */}
        <div className="flex flex-wrap items-center gap-2">
          {isMock && (
            <StatusPill
              tone="accent"
              mono
              icon={<FlaskConical className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
            >
              MOCK
            </StatusPill>
          )}

          {hasLockedRouter ? (
            <StatusPill
              tone="err"
              mono
              icon={<Lock className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
            >
              AUTH LOCKED
            </StatusPill>
          ) : isPaused ? (
            <StatusPill
              tone="warn"
              mono
              icon={<Pause className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />}
            >
              Paused
            </StatusPill>
          ) : (
            <StatusPill
              tone="ok"
              mono
              icon={
                <span
                  className="w-2 h-2 rounded-full inline-block motion-safe:animate-pulse"
                  style={{ backgroundColor: "var(--accent-text)" }}
                  aria-hidden="true"
                />
              }
            >
              {pollInterval}s poll
              {latestPollAt ? ` · ${formatTimestamp(latestPollAt)}` : ""}
            </StatusPill>
          )}

          {isPaused ? (
            <button
              type="button"
              disabled={pollingActionBusy}
              onClick={onResumePolling}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-60 btn-press"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              <Play className="w-3.5 h-3.5" strokeWidth={2} aria-hidden="true" />
              <span>Resume Polling</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={pollingActionBusy}
              onClick={onPausePolling}
              className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer disabled:opacity-60 btn-press"
              style={{
                backgroundColor: "var(--bg-surface)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-strong)",
              }}
            >
              <Pause className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
              <span>Pause Polling</span>
            </button>
          )}

          <button
            type="button"
            onClick={onRefresh}
            disabled={refreshing || isPaused}
            title={
              isPaused
                ? "Resume polling before refreshing live router state"
                : "Force fresh poll (?fresh=true)"
            }
            aria-label="Refresh router telemetry"
            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer disabled:opacity-50 btn-press"
            style={{
              backgroundColor: "var(--bg-surface)",
              color: "var(--text-secondary)",
              border: "1px solid var(--border-hairline)",
            }}
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${refreshing ? "motion-safe:animate-spin" : ""}`}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span className="hidden sm:inline">Refresh</span>
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={
              theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
            }
            title={
              theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
            }
            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium cursor-pointer btn-press"
            style={{
              backgroundColor: "var(--bg-surface)",
              color: "var(--text-secondary)",
              border: "1px solid var(--border-hairline)",
            }}
          >
            {theme === "dark" ? (
              <Sun className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <Moon className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
            )}
            <span className="hidden md:inline">
              {theme === "dark" ? "Light" : "Dark"}
            </span>
          </button>
        </div>
      </div>

      {/* High-visibility amber safety banner when paused */}
      {isPaused && (
        <div
          role="status"
          className="px-4 sm:px-6 py-2.5 border-t flex flex-wrap items-center justify-between gap-3 text-xs"
          style={{
            backgroundColor: "var(--status-warn-bg)",
            borderColor: "var(--status-warn-border)",
            color: "var(--status-warn-text)",
          }}
        >
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle
              className="w-4 h-4 shrink-0"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>
              Polling paused &amp; router sessions logged out — safe to open stock
              192.168.1.x web UI
            </span>
          </div>
          <button
            type="button"
            disabled={pollingActionBusy}
            onClick={onResumePolling}
            className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-semibold cursor-pointer btn-press"
            style={{
              backgroundColor: "var(--accent-primary)",
              color: "var(--accent-primary-ink)",
            }}
          >
            <Play className="w-3 h-3" strokeWidth={2} aria-hidden="true" />
            <span>Resume Polling</span>
          </button>
        </div>
      )}
    </header>
  );
}
