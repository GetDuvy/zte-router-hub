import { useCallback, useEffect, useState } from "react";
import {
  Archive,
  Bell,
  Check,
  Copy,
  Download,
  KeyRound,
  Save,
  Server,
  Terminal,
} from "lucide-react";
import { api } from "../api/client";
import type {
  AutomationConfig,
  RouterConfigItem,
  StoredBackupItem,
} from "../types/api";
import { StatusPill } from "../components/StatusPill";
import { CardSkeleton } from "../components/Skeleton";
import { formatBytes } from "../utils/format";

interface SettingsViewProps {
  onConfigUpdated: () => Promise<void>;
}

interface RouterDraft {
  name: string;
  base_url: string;
  username: string;
  password: string;
}

export function SettingsView({ onConfigUpdated }: SettingsViewProps) {
  const [configs, setConfigs] = useState<RouterConfigItem[]>([]);
  const [drafts, setDrafts] = useState<Record<string, RouterDraft>>({});
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [credSavingId, setCredSavingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<
    Record<string, { tone: "ok" | "err"; text: string }>
  >({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [automation, setAutomation] = useState<AutomationConfig | null>(null);
  const [autoBackupEnabled, setAutoBackupEnabled] = useState(false);
  const [retentionCount, setRetentionCount] = useState("5");
  const [webhookUrlDraft, setWebhookUrlDraft] = useState("");
  const [automationSaving, setAutomationSaving] = useState(false);
  const [automationMsg, setAutomationMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [storedBackups, setStoredBackups] = useState<StoredBackupItem[]>([]);

  const loadConfigs = useCallback(async () => {
    setLoading(true);
    try {
      const [items, autoRes, backupsRes] = await Promise.all([
        api.getRouterConfigs(),
        api.getAutomationConfig().catch(() => null),
        api.getBackups().catch(() => [] as StoredBackupItem[]),
      ]);
      setConfigs(items);
      const nextDrafts: Record<string, RouterDraft> = {};
      for (const item of items) {
        nextDrafts[item.id] = {
          name: item.name,
          base_url: item.base_url,
          username: item.username,
          password: "",
        };
      }
      setDrafts(nextDrafts);
      if (autoRes) {
        setAutomation(autoRes);
        setAutoBackupEnabled(autoRes.auto_weekly_backup_enabled);
        setRetentionCount(String(autoRes.backup_retention_per_router));
        setWebhookUrlDraft(autoRes.webhook_url ?? "");
      }
      setStoredBackups(backupsRes);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadConfigs();
  }, [loadConfigs]);

  const updateDraft = (id: string, patch: Partial<RouterDraft>) => {
    setDrafts((prev) => ({
      ...prev,
      [id]: { ...prev[id], ...patch },
    }));
  };

  const handleSaveRouter = async (id: string, e: React.FormEvent) => {
    e.preventDefault();
    const draft = drafts[id];
    if (!draft) return;
    setSavingId(id);
    try {
      const updated = await api.updateRouterConfig(id, {
        name: draft.name.trim(),
        base_url: draft.base_url.trim(),
        username: draft.username.trim(),
      });
      setConfigs((prev) => prev.map((c) => (c.id === id ? updated : c)));
      setFeedback((prev) => ({
        ...prev,
        [id]: { tone: "ok", text: "Router configuration saved to data/config.yaml." },
      }));
      await onConfigUpdated();
    } catch (err) {
      setFeedback((prev) => ({
        ...prev,
        [id]: {
          tone: "err",
          text: err instanceof Error ? err.message : "Failed to save router config.",
        },
      }));
    } finally {
      setSavingId(null);
    }
  };

  const handleSaveCredentials = async (id: string, e: React.FormEvent) => {
    e.preventDefault();
    const draft = drafts[id];
    if (!draft || !draft.password) return;
    setCredSavingId(id);
    try {
      const res = await api.updateRouterCredentials(id, {
        username: draft.username.trim() || undefined,
        password: draft.password,
      });
      updateDraft(id, { password: "" });
      setConfigs((prev) =>
        prev.map((c) =>
          c.id === id ? { ...c, has_credentials: res.has_credentials } : c,
        ),
      );
      setFeedback((prev) => ({
        ...prev,
        [id]: {
          tone: "ok",
          text: `Credentials stored in ${res.backend}.`,
        },
      }));
      await onConfigUpdated();
    } catch (err) {
      setFeedback((prev) => ({
        ...prev,
        [id]: {
          tone: "err",
          text:
            err instanceof Error ? err.message : "Failed to save credentials.",
        },
      }));
    } finally {
      setCredSavingId(null);
    }
  };

  const handleCopySnippet = async (key: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 1500);
    } catch {
      // ignore clipboard restriction
    }
  };

  const handleSaveAutomation = async (e: React.FormEvent) => {
    e.preventDefault();
    setAutomationSaving(true);
    setAutomationMsg(null);
    try {
      const trimmedWebhook = webhookUrlDraft.trim();
      const updated = await api.updateAutomationConfig({
        auto_weekly_backup_enabled: autoBackupEnabled,
        backup_retention_per_router: Math.max(1, Number(retentionCount) || 5),
        webhook_url: trimmedWebhook || null,
        clear_webhook: !trimmedWebhook,
      });
      setAutomation(updated);
      setAutomationMsg({
        tone: "ok",
        text: "Automation & alert settings saved to data/config.yaml.",
      });
    } catch (err) {
      setAutomationMsg({
        tone: "err",
        text: err instanceof Error ? err.message : "Failed to save automation settings.",
      });
    } finally {
      setAutomationSaving(false);
    }
  };

  if (loading && configs.length === 0) {
    return (
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <CardSkeleton />
        <CardSkeleton />
      </div>
    );
  }

  const origin =
    typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8000";

  const agentEndpoints = [
    {
      key: "mcp",
      label: "Streamable HTTP MCP Endpoint",
      value: `${origin}/mcp`,
    },
    {
      key: "docs",
      label: "FastAPI OpenAPI Swagger Docs",
      value: `${origin}/docs`,
    },
    {
      key: "cli_devices",
      label: "CLI: List Deduplicated Devices",
      value: "ztectl --json devices",
    },
    {
      key: "cli_pause",
      label: "CLI: Pause Polling & Logout",
      value: "ztectl --json polling pause",
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        {configs.map((cfg) => {
          const draft = drafts[cfg.id];
          const msg = feedback[cfg.id];
          if (!draft) return null;

          return (
            <section
              key={cfg.id}
              className="rounded-xl p-5 flex flex-col gap-5"
              style={{
                backgroundColor: "var(--bg-surface)",
                border: "1px solid var(--border-hairline)",
                boxShadow: "var(--shadow-card)",
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Server
                    className="w-4 h-4"
                    style={{ color: "var(--accent-text)" }}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <h2
                    className="text-base font-semibold m-0"
                    style={{ color: "var(--text-primary)" }}
                  >
                    {cfg.name} ({cfg.model})
                  </h2>
                </div>
                <StatusPill tone={cfg.has_credentials ? "ok" : "warn"} mono>
                  {cfg.has_credentials ? "Credentials Stored" : "No Password"}
                </StatusPill>
              </div>

              {/* Router connection settings */}
              <form
                onSubmit={(e) => void handleSaveRouter(cfg.id, e)}
                className="flex flex-col gap-3"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="flex flex-col gap-1 text-xs">
                    <span style={{ color: "var(--text-secondary)" }}>
                      Display Name
                    </span>
                    <input
                      type="text"
                      value={draft.name}
                      onChange={(e) =>
                        updateDraft(cfg.id, { name: e.target.value })
                      }
                      className="rounded-lg px-3 py-2 text-sm"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        color: "var(--text-primary)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    />
                  </label>

                  <label className="flex flex-col gap-1 text-xs">
                    <span style={{ color: "var(--text-secondary)" }}>
                      Base URL
                    </span>
                    <input
                      type="url"
                      value={draft.base_url}
                      onChange={(e) =>
                        updateDraft(cfg.id, { base_url: e.target.value })
                      }
                      placeholder="http://192.168.1.1"
                      className="rounded-lg px-3 py-2 text-sm font-mono-tabular"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        color: "var(--text-primary)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    />
                  </label>
                </div>

                <div className="flex items-end justify-between gap-3">
                  <label className="flex-1 flex flex-col gap-1 text-xs">
                    <span style={{ color: "var(--text-secondary)" }}>
                      Web UI Username
                    </span>
                    <input
                      type="text"
                      value={draft.username}
                      onChange={(e) =>
                        updateDraft(cfg.id, { username: e.target.value })
                      }
                      className="rounded-lg px-3 py-2 text-sm font-mono-tabular"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        color: "var(--text-primary)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    />
                  </label>

                  <button
                    type="submit"
                    disabled={savingId === cfg.id}
                    className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer disabled:opacity-60"
                    style={{
                      backgroundColor: "var(--accent-primary)",
                      color: "var(--accent-primary-ink)",
                    }}
                  >
                    <Save className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
                    <span>{savingId === cfg.id ? "Saving..." : "Save Router"}</span>
                  </button>
                </div>
              </form>

              {/* Write-only Credentials Form (Windows Credential Manager) */}
              <form
                onSubmit={(e) => void handleSaveCredentials(cfg.id, e)}
                className="pt-4 border-t flex flex-col gap-3"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="flex items-center gap-1.5 text-xs font-semibold">
                  <KeyRound
                    className="w-3.5 h-3.5"
                    style={{ color: "var(--accent-text)" }}
                    strokeWidth={1.75}
                    aria-hidden="true"
                  />
                  <span style={{ color: "var(--text-primary)" }}>
                    Update Router Password (Write-Only)
                  </span>
                </div>

                <div className="flex flex-wrap items-end gap-3">
                  <label className="flex-1 min-w-[200px] flex flex-col gap-1 text-xs">
                    <span style={{ color: "var(--text-muted)" }}>
                      Stored securely in Windows Credential Manager (never returned to UI)
                    </span>
                    <input
                      type="password"
                      autoComplete="new-password"
                      value={draft.password}
                      onChange={(e) =>
                        updateDraft(cfg.id, { password: e.target.value })
                      }
                      placeholder="Enter router admin password"
                      className="rounded-lg px-3 py-2 text-sm"
                      style={{
                        backgroundColor: "var(--bg-surface-subtle)",
                        color: "var(--text-primary)",
                        border: "1px solid var(--border-hairline)",
                      }}
                    />
                  </label>

                  <button
                    type="submit"
                    disabled={!draft.password || credSavingId === cfg.id}
                    className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer disabled:opacity-50"
                    style={{
                      backgroundColor: "var(--bg-surface-elevated)",
                      color: "var(--accent-text)",
                      border: "1px solid var(--accent-soft-border)",
                    }}
                  >
                    <KeyRound className="w-3.5 h-3.5" strokeWidth={1.75} aria-hidden="true" />
                    <span>
                      {credSavingId === cfg.id ? "Storing..." : "Store Credential"}
                    </span>
                  </button>
                </div>
              </form>

              {msg && (
                <div
                  role={msg.tone === "err" ? "alert" : "status"}
                  className="rounded-lg px-3 py-2 text-xs"
                  style={{
                    backgroundColor:
                      msg.tone === "ok"
                        ? "var(--status-ok-bg)"
                        : "var(--status-err-bg)",
                    border: `1px solid ${
                      msg.tone === "ok"
                        ? "var(--status-ok-border)"
                        : "var(--status-err-border)"
                    }`,
                    color:
                      msg.tone === "ok"
                        ? "var(--status-ok-text)"
                        : "var(--status-err-text)",
                  }}
                >
                  {msg.text}
                </div>
              )}
            </section>
          );
        })}
      </div>

      {/* Automation, Scheduled Weekly Backups & Unknown-Device Webhook Card */}
      <section
        className="rounded-xl p-5 flex flex-col gap-4"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Archive
              className="w-4 h-4"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <h2
              className="text-base font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Scheduled Config Backups &amp; New-Device Alerts
            </h2>
          </div>
          <StatusPill tone={autoBackupEnabled ? "ok" : "neutral"} mono>
            Weekly Backups: {autoBackupEnabled ? "ON" : "OFF"}
          </StatusPill>
        </div>

        <form onSubmit={(e) => void handleSaveAutomation(e)} className="flex flex-col gap-4 text-xs">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 items-end">
            <label className="flex items-center justify-between gap-3 rounded-lg px-3 py-2.5 cursor-pointer" style={{ backgroundColor: "var(--bg-surface-subtle)", border: "1px solid var(--border-hairline)" }}>
              <span className="font-semibold" style={{ color: "var(--text-primary)" }}>
                Automatic Weekly <code className="font-mono-tabular">config.bin</code> Snapshots
              </span>
              <input
                type="checkbox"
                checked={autoBackupEnabled}
                onChange={(e) => setAutoBackupEnabled(e.target.checked)}
                className="w-4 h-4"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span style={{ color: "var(--text-secondary)" }}>
                Retention per router (keep last N)
              </span>
              <input
                type="number"
                min={1}
                max={50}
                value={retentionCount}
                onChange={(e) => setRetentionCount(e.target.value)}
                className="rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="inline-flex items-center gap-1" style={{ color: "var(--text-secondary)" }}>
                <Bell className="w-3 h-3" aria-hidden="true" />
                Unknown-Device Webhook URL (Optional)
              </span>
              <input
                type="url"
                value={webhookUrlDraft}
                onChange={(e) => setWebhookUrlDraft(e.target.value)}
                placeholder="https://example.invalid/webhook"
                className="rounded-lg px-3 py-2 text-sm font-mono-tabular"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-primary)",
                  border: "1px solid var(--border-hairline)",
                }}
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            {automation && (
              <div className="text-[11px] font-mono-tabular" style={{ color: "var(--text-muted)" }}>
                Last scheduled run:{" "}
                {Object.entries(automation.last_backup_by_router)
                  .map(([rid, ts]) => `${rid}: ${ts ? new Date(ts).toLocaleString() : "never"}`)
                  .join(" · ") || "never"}
              </div>
            )}

            <button
              type="submit"
              disabled={automationSaving}
              className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold cursor-pointer disabled:opacity-50"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              <Save className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{automationSaving ? "Saving..." : "Save Automation Settings"}</span>
            </button>
          </div>

          {automationMsg && (
            <div
              role={automationMsg.tone === "err" ? "alert" : "status"}
              className="rounded-lg px-3 py-2 text-xs"
              style={{
                backgroundColor:
                  automationMsg.tone === "ok"
                    ? "var(--status-ok-bg)"
                    : "var(--status-err-bg)",
                border: `1px solid ${
                  automationMsg.tone === "ok"
                    ? "var(--status-ok-border)"
                    : "var(--status-err-border)"
                }`,
                color:
                  automationMsg.tone === "ok"
                    ? "var(--status-ok-text)"
                    : "var(--status-err-text)",
              }}
            >
              {automationMsg.text}
            </div>
          )}
        </form>

        {storedBackups.length > 0 && (
          <div className="pt-3 border-t flex flex-col gap-2" style={{ borderColor: "var(--border-hairline)" }}>
            <div className="text-xs font-semibold" style={{ color: "var(--text-secondary)" }}>
              Archived Backups ({storedBackups.length})
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
              {storedBackups.slice(0, 10).map((b) => (
                <div
                  key={b.backup_id}
                  className="rounded-lg px-3 py-2 flex items-center justify-between gap-2 text-xs font-mono-tabular"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--border-hairline)",
                  }}
                >
                  <div className="min-w-0">
                    <div className="font-semibold truncate" style={{ color: "var(--text-primary)" }}>
                      {b.router_id} · {b.filename}
                    </div>
                    <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                      {formatBytes(b.size_bytes)} · {new Date(b.created_at).toLocaleString()}
                    </div>
                  </div>
                  <a
                    href={b.download_url}
                    download={b.filename}
                    className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium no-underline shrink-0"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      color: "var(--accent-text)",
                      border: "1px solid var(--border-hairline)",
                    }}
                  >
                    <Download className="w-3 h-3" aria-hidden="true" />
                    <span>Download</span>
                  </a>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Agent & MCP Connection Card */}
      <section
        className="rounded-xl p-5 flex flex-col gap-4"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Terminal
              className="w-4 h-4"
              style={{ color: "var(--accent-text)" }}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <h2
              className="text-base font-semibold m-0"
              style={{ color: "var(--text-primary)" }}
            >
              Agent, CLI &amp; MCP Connections
            </h2>
          </div>
          <StatusPill tone="accent" mono>
            Shared Session Lock
          </StatusPill>
        </div>

        <p className="text-xs m-0" style={{ color: "var(--text-muted)" }}>
          All REST, FastMCP, and <code className="font-mono-tabular">ztectl</code> commands share the same per-router session lock and 10s telemetry cache.
        </p>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {agentEndpoints.map((item) => (
            <div
              key={item.key}
              className="rounded-lg px-3.5 py-2.5 flex items-center justify-between gap-3"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <div className="min-w-0">
                <div
                  className="text-[11px] font-medium"
                  style={{ color: "var(--text-muted)" }}
                >
                  {item.label}
                </div>
                <div
                  className="text-xs font-mono-tabular truncate mt-0.5"
                  style={{ color: "var(--text-primary)" }}
                >
                  {item.value}
                </div>
              </div>
              <button
                type="button"
                onClick={() => void handleCopySnippet(item.key, item.value)}
                aria-label={`Copy ${item.label}`}
                className="inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium shrink-0 cursor-pointer"
                style={{
                  backgroundColor: "var(--bg-surface)",
                  color: "var(--accent-text)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                {copiedKey === item.key ? (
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
          ))}
        </div>
      </section>
    </div>
  );
}
