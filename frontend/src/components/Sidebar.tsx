import {
  Activity,
  ChevronLeft,
  ChevronRight,
  GitBranch,
  Laptop,
  Network,
  Radar,
  Radio,
  ScrollText,
  Settings,
  X,
} from "lucide-react";
import type { NavSection } from "../types/api";
import { BrandMark } from "./BrandMark";

interface SidebarProps {
  active: NavSection;
  onSelect: (section: NavSection) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  deviceCount?: number;
  routerCount?: number;
}

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  icon: typeof Activity;
}> = [
  { id: "overview", label: "Overview", icon: Activity },
  { id: "topology", label: "Topology", icon: GitBranch },
  { id: "devices", label: "Connected Devices", icon: Laptop },
  { id: "wifi", label: "Wi-Fi", icon: Radio },
  { id: "analyzer", label: "Wi-Fi Analyzer", icon: Radar },
  { id: "network", label: "Network & Safety", icon: Network },
  { id: "audit", label: "Audit Log", icon: ScrollText },
  { id: "settings", label: "Settings", icon: Settings },
];

export function Sidebar({
  active,
  onSelect,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  deviceCount,
  routerCount,
}: SidebarProps) {
  const handleSelect = (id: NavSection) => {
    onSelect(id);
    onCloseMobile();
  };

  const navContent = (isMobile: boolean) => (
    <div className="flex flex-col h-full justify-between py-4 px-3">
      <div className="flex flex-col gap-5">
        {/* Brand lockup */}
        <div className="flex items-center justify-between gap-2 px-1.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <div
              className="w-8 h-8 rounded-lg flex items-center justify-center shrink-0"
              style={{
                backgroundColor: "var(--accent-soft-bg)",
                border: "1px solid var(--accent-soft-border)",
                color: "var(--accent-text)",
              }}
            >
              <BrandMark className="w-6 h-6" />
            </div>
            {(!collapsed || isMobile) && (
              <div className="min-w-0">
                <div
                  className="text-sm font-semibold tracking-tight truncate"
                  style={{ color: "var(--text-primary)" }}
                >
                  ZTE Router Hub
                </div>
                <div
                  className="text-[11px] font-mono-tabular truncate"
                  style={{ color: "var(--text-muted)" }}
                >
                  {routerCount ?? 0} nodes · ONT + AP
                </div>
              </div>
            )}
          </div>

          {isMobile ? (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Close navigation menu"
              className="p-1.5 rounded-lg cursor-pointer btn-press"
              style={{
                color: "var(--text-secondary)",
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <X className="w-4 h-4" strokeWidth={1.75} aria-hidden="true" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onToggleCollapse}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="hidden lg:inline-flex p-1.5 rounded-lg cursor-pointer btn-press"
              style={{
                color: "var(--text-muted)",
                border: "1px solid transparent",
              }}
            >
              {collapsed ? (
                <ChevronRight className="w-4 h-4" strokeWidth={1.75} aria-hidden="true" />
              ) : (
                <ChevronLeft className="w-4 h-4" strokeWidth={1.75} aria-hidden="true" />
              )}
            </button>
          )}
        </div>

        {/* Navigation list */}
        <nav aria-label="Primary navigation" className="flex flex-col gap-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const isActive = active === item.id;
            const showCount = item.id === "devices" && typeof deviceCount === "number";

            return (
              <button
                key={item.id}
                type="button"
                onClick={() => handleSelect(item.id)}
                aria-current={isActive ? "page" : undefined}
                title={collapsed && !isMobile ? item.label : undefined}
                className="relative flex items-center justify-between gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium cursor-pointer text-left btn-press"
                style={{
                  backgroundColor: isActive
                    ? "var(--bg-surface-elevated)"
                    : "transparent",
                  color: isActive
                    ? "var(--accent-text)"
                    : "var(--text-secondary)",
                  border: isActive
                    ? "1px solid var(--accent-soft-border)"
                    : "1px solid transparent",
                }}
              >
                {isActive && (
                  <span
                    className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full"
                    style={{ backgroundColor: "var(--accent-primary)" }}
                    aria-hidden="true"
                  />
                )}
                <span className="flex items-center gap-2.5 min-w-0">
                  <Icon
                    className="w-4 h-4 shrink-0"
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  {(!collapsed || isMobile) && (
                    <span className="truncate">{item.label}</span>
                  )}
                </span>
                {(!collapsed || isMobile) && showCount && (
                  <span
                    className="font-mono-tabular text-[11px] rounded-full px-1.5 py-0.5"
                    style={{
                      backgroundColor: "var(--accent-soft-bg)",
                      color: "var(--accent-text)",
                    }}
                  >
                    {deviceCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Footer session guarantee note */}
      {(!collapsed || isMobile) && (
        <div
          className="rounded-lg p-3 text-xs leading-relaxed"
          style={{
            backgroundColor: "var(--bg-surface-subtle)",
            border: "1px solid var(--border-hairline)",
            color: "var(--text-muted)",
          }}
        >
          <div
            className="font-semibold mb-1"
            style={{ color: "var(--text-secondary)" }}
          >
            Single-Session Guard
          </div>
          Per-router lock serializes auth & halts immediately on lockout.
        </div>
      )}
    </div>
  );

  return (
    <>
      {/* Desktop rail */}
      <aside
        className={`hidden lg:block shrink-0 border-r transition-[width] duration-200 ${
          collapsed ? "w-[68px]" : "w-[236px]"
        }`}
        style={{
          backgroundColor: "var(--bg-shell)",
          borderColor: "var(--border-hairline)",
        }}
      >
        <div className="sticky top-0 h-screen overflow-y-auto">
          {navContent(false)}
        </div>
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div
            className="fixed inset-0"
            style={{ backgroundColor: "rgba(4, 20, 15, 0.65)" }}
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside
            className="relative z-50 w-[260px] max-w-[85vw] h-full border-r overflow-y-auto"
            style={{
              backgroundColor: "var(--bg-shell)",
              borderColor: "var(--border-hairline)",
            }}
          >
            {navContent(true)}
          </aside>
        </div>
      )}
    </>
  );
}
