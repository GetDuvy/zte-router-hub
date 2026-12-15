import { Fragment, useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  FolderArchive,
  GitCompare,
  RefreshCw,
  ScrollText,
} from "lucide-react";
import { api } from "../api/client";
import type { AuditEntry, RouterStatus, SnapshotMeta } from "../types/api";
import { SnapshotDiffDialog } from "../components/SnapshotDiffDialog";
import { StatusPill, type PillTone } from "../components/StatusPill";
import { SkeletonBlock } from "../components/Skeleton";
import { formatDateTime } from "../utils/format";

interface AuditViewProps {
  routers: RouterStatus[];
}

function statusTone(status: AuditEntry["status"]): PillTone {
  switch (status) {
    case "ok":
      return "ok";
    case "dry_run":
      return "accent";
    case "denied":
      return "warn";
    case "error":
      return "err";
  }
}

export function AuditView({ routers }: AuditViewProps) {
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [snapshots, setSnapshots] = useState<SnapshotMeta[]>([]);
  const [actorFilter, setActorFilter] = useState<string>("");
  const [routerFilter, setRouterFilter] = useState<string>("");
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [diffSnapshotId, setDiffSnapshotId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [auditRes, snapRes] = await Promise.all([
        api.getAudit({
          limit: 50,
          actor: actorFilter || undefined,
          router_id: routerFilter || undefined,
        }),
        api.getSnapshots(routerFilter || undefined),
      ]);
      setEntries(auditRes);
      setSnapshots(snapRes);
    } finally {
      setLoading(false);
    }
  }, [actorFilter, routerFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const toggleExpand = (id: string) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Audit Filter Bar */}
      <div
        className="rounded-xl p-4 flex flex-wrap items-center justify-between gap-3"
        style={{
          backgroundColor: "var(--bg-surface)",
          border: "1px solid var(--border-hairline)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-xs">
            <span style={{ color: "var(--text-muted)" }}>Actor</span>
            <select
              value={actorFilter}
              onChange={(e) => setActorFilter(e.target.value)}
              className="rounded-lg px-2.5 py-1.5 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <option value="">All actors</option>
              <option value="ui">ui</option>
              <option value="mcp">mcp</option>
              <option value="cli">cli</option>
              <option value="system">system</option>
            </select>
          </label>

          <label className="flex items-center gap-2 text-xs">
            <span style={{ color: "var(--text-muted)" }}>Router</span>
            <select
              value={routerFilter}
              onChange={(e) => setRouterFilter(e.target.value)}
              className="rounded-lg px-2.5 py-1.5 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <option value="">All routers</option>
              {routers.map((r) => (
                <option key={r.router_id} value={r.router_id}>
                  {r.name} ({r.router_id})
                </option>
              ))}
            </select>
          </label>
        </div>

        <button
          type="button"
          onClick={() => void loadData()}
          className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium cursor-pointer"
          style={{
            backgroundColor: "var(--bg-surface-subtle)",
            color: "var(--text-primary)",
            border: "1px solid var(--border-hairline)",
          }}
        >
          <RefreshCw
            className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`}
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <span>Reload Log</span>
        </button>
      </div>

      {/* Audit Entries Table */}
      <section className="flex flex-col gap-3">
        <div className="flex items-center gap-2">
          <ScrollText
            className="w-4 h-4"
            style={{ color: "var(--accent-text)" }}
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <h2
            className="text-base font-semibold m-0"
            style={{ color: "var(--text-primary)" }}
          >
            Audit Trail (audit.jsonl)
          </h2>
        </div>

        {loading && entries.length === 0 ? (
          <div className="flex flex-col gap-2">
            <SkeletonBlock className="h-10" />
            <SkeletonBlock className="h-10" />
          </div>
        ) : entries.length === 0 ? (
          <div
            className="rounded-xl p-8 text-center text-xs"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-muted)",
            }}
          >
            No audit events recorded for the current filter. Pause/resume polling or update device metadata to see entries logged here.
          </div>
        ) : (
          <div
            tabIndex={0}
            role="region"
            aria-labelledby="audit-table-caption"
            className="table-wrapper"
          >
            <table className="text-xs">
              <caption
                id="audit-table-caption"
                className="text-left px-4 py-2.5 text-xs font-medium border-b"
                style={{
                  color: "var(--text-muted)",
                  borderColor: "var(--border-hairline)",
                  backgroundColor: "var(--bg-surface)",
                }}
              >
                Recent {entries.length} secret-redacted audit entries
              </caption>
              <thead>
                <tr style={{ color: "var(--text-secondary)" }}>
                  <th scope="col">Timestamp</th>
                  <th scope="col">Actor</th>
                  <th scope="col">Router</th>
                  <th scope="col">Action</th>
                  <th scope="col">Status</th>
                  <th scope="col">Details</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => {
                  const hasDiff = Boolean(entry.before || entry.after);
                  const isOpen = Boolean(expandedIds[entry.id]);

                  return (
                    <Fragment key={entry.id}>
                      <tr>
                        <th
                          scope="row"
                          className="font-mono-tabular font-normal whitespace-nowrap"
                          style={{ color: "var(--text-muted)" }}
                        >
                          {formatDateTime(entry.timestamp)}
                        </th>
                        <td>
                          <StatusPill tone="neutral" mono>
                            {entry.actor}
                          </StatusPill>
                        </td>
                        <td className="font-mono-tabular">
                          {entry.router_id || "global"}
                        </td>
                        <td
                          className="font-mono-tabular font-medium"
                          style={{ color: "var(--text-primary)" }}
                        >
                          {entry.action}
                        </td>
                        <td>
                          <StatusPill tone={statusTone(entry.status)} mono>
                            {entry.status}
                          </StatusPill>
                        </td>
                        <td>
                          <div className="flex items-center justify-between gap-2">
                            <span style={{ color: "var(--text-muted)" }}>
                              {entry.message || entry.error_code || "—"}
                            </span>
                            {hasDiff && (
                              <button
                                type="button"
                                onClick={() => toggleExpand(entry.id)}
                                aria-expanded={isOpen}
                                className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium cursor-pointer shrink-0"
                                style={{
                                  backgroundColor: "var(--bg-surface-subtle)",
                                  color: "var(--accent-text)",
                                  border: "1px solid var(--border-hairline)",
                                }}
                              >
                                {isOpen ? (
                                  <ChevronDown className="w-3 h-3" aria-hidden="true" />
                                ) : (
                                  <ChevronRight className="w-3 h-3" aria-hidden="true" />
                                )}
                                <span>JSON</span>
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen && hasDiff && (
                        <tr>
                          <td
                            colSpan={6}
                            style={{ backgroundColor: "var(--bg-surface-subtle)" }}
                          >
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 p-2">
                              <div>
                                <div
                                  className="text-[11px] font-semibold mb-1"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  Before
                                </div>
                                <pre
                                  className="m-0 p-2.5 rounded-lg text-[11px] font-mono-tabular overflow-x-auto"
                                  style={{
                                    backgroundColor: "var(--bg-surface)",
                                    border: "1px solid var(--border-hairline)",
                                    color: "var(--text-primary)",
                                  }}
                                >
                                  {JSON.stringify(entry.before ?? {}, null, 2)}
                                </pre>
                              </div>
                              <div>
                                <div
                                  className="text-[11px] font-semibold mb-1"
                                  style={{ color: "var(--text-muted)" }}
                                >
                                  After
                                </div>
                                <pre
                                  className="m-0 p-2.5 rounded-lg text-[11px] font-mono-tabular overflow-x-auto"
                                  style={{
                                    backgroundColor: "var(--bg-surface)",
                                    border: "1px solid var(--border-hairline)",
                                    color: "var(--text-primary)",
                                  }}
                                >
                                  {JSON.stringify(entry.after ?? {}, null, 2)}
                                </pre>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Snapshots Section */}
      <section className="flex flex-col gap-3">
        <div className="flex items-center gap-2">
          <FolderArchive
            className="w-4 h-4"
            style={{ color: "var(--accent-text)" }}
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <h2
            className="text-base font-semibold m-0"
            style={{ color: "var(--text-primary)" }}
          >
            Pre-Write Snapshots ({snapshots.length})
          </h2>
        </div>

        {snapshots.length === 0 ? (
          <div
            className="rounded-xl p-6 text-xs"
            style={{
              backgroundColor: "var(--bg-surface)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-muted)",
            }}
          >
            No configuration snapshots saved yet. Snapshots are created automatically before any router write mutation.
          </div>
        ) : (
          <div
            tabIndex={0}
            role="region"
            aria-label="Configuration snapshots"
            className="table-wrapper"
          >
            <table className="text-xs">
              <thead>
                <tr style={{ color: "var(--text-secondary)" }}>
                  <th scope="col">Timestamp</th>
                  <th scope="col">Router</th>
                  <th scope="col">Module</th>
                  <th scope="col">Snapshot File</th>
                  <th scope="col" className="text-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody>
                {snapshots.map((snap) => (
                  <tr key={snap.id}>
                    <th
                      scope="row"
                      className="font-mono-tabular font-normal"
                      style={{ color: "var(--text-muted)" }}
                    >
                      {formatDateTime(snap.timestamp)}
                    </th>
                    <td className="font-mono-tabular">{snap.router_id}</td>
                    <td>
                      <StatusPill tone="accent" mono>
                        {snap.module}
                      </StatusPill>
                    </td>
                    <td
                      className="font-mono-tabular"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {snap.path}
                    </td>
                    <td className="text-right">
                      <button
                        type="button"
                        onClick={() => setDiffSnapshotId(snap.id)}
                        className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
                        style={{
                          backgroundColor: "var(--bg-surface-subtle)",
                          color: "var(--accent-text)",
                          border: "1px solid var(--border-hairline)",
                        }}
                      >
                        <GitCompare className="w-3 h-3" strokeWidth={1.75} aria-hidden="true" />
                        <span>View Diff</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <SnapshotDiffDialog
        snapshotId={diffSnapshotId}
        onClose={() => setDiffSnapshotId(null)}
      />
    </div>
  );
}
