import { useEffect, useState } from "react";
import { GitCompare, Loader2 } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { SnapshotDiffResponse } from "../types/api";
import { formatDateTime } from "../utils/format";
import { ModalDialog } from "./ModalDialog";
import { StatusPill } from "./StatusPill";

interface SnapshotDiffDialogProps {
  snapshotId: string | null;
  onClose: () => void;
}

function classifyDiffLine(line: string): "add" | "del" | "meta" | "ctx" {
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) {
    return "meta";
  }
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "del";
  return "ctx";
}

export function SnapshotDiffDialog({ snapshotId, onClose }: SnapshotDiffDialogProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [diff, setDiff] = useState<SnapshotDiffResponse | null>(null);

  useEffect(() => {
    if (!snapshotId) {
      setDiff(null);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);
    setDiff(null);

    api
      .getSnapshotDiff(snapshotId)
      .then((res) => {
        if (!cancelled) setDiff(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(
            err instanceof ApiError
              ? `${err.code}: ${err.message}`
              : err instanceof Error
                ? err.message
                : "Failed to load snapshot diff.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [snapshotId]);

  return (
    <ModalDialog
      open={snapshotId !== null}
      onClose={onClose}
      title="Pre-Write Snapshot Diff"
      subtitle={snapshotId ? `Snapshot ${snapshotId} vs current router state` : undefined}
      maxWidthClass="dialog-wide"
    >
      <div className="flex flex-col gap-4">
        {loading && (
          <div
            className="rounded-xl p-8 flex items-center justify-center gap-2 text-xs"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-secondary)",
            }}
          >
            <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
            <span>Computing unified diff...</span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="rounded-xl p-3.5 text-xs"
            style={{
              backgroundColor: "var(--status-err-bg)",
              border: "1px solid var(--status-err-border)",
              color: "var(--status-err-text)",
            }}
          >
            {error}
          </div>
        )}

        {diff && (
          <>
            <div
              className="rounded-xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
              style={{
                backgroundColor: "var(--bg-surface-subtle)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <GitCompare
                  className="w-4 h-4 shrink-0"
                  style={{ color: "var(--accent-text)" }}
                  aria-hidden="true"
                />
                <span className="font-mono-tabular font-semibold" style={{ color: "var(--text-primary)" }}>
                  {diff.router_id}
                </span>
                <StatusPill tone="accent" mono>
                  {diff.module}
                </StatusPill>
              </div>
              <span className="font-mono-tabular" style={{ color: "var(--text-muted)" }}>
                Captured {formatDateTime(diff.timestamp)}
              </span>
            </div>

            {diff.diff_lines.length === 0 ? (
              <div
                className="rounded-xl p-5 text-xs text-center"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-muted)",
                }}
              >
                No differences detected between this snapshot and current router state.
              </div>
            ) : (
              <div
                className="rounded-xl overflow-auto max-h-80 p-2 font-mono-tabular text-xs leading-relaxed"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                {diff.diff_lines.map((line, idx) => {
                  const kind = classifyDiffLine(line);
                  const lineStyle =
                    kind === "add"
                      ? {
                          color: "var(--accent-text)",
                          backgroundColor: "var(--accent-soft-bg)",
                        }
                      : kind === "del"
                        ? {
                            color: "var(--status-err-text)",
                            backgroundColor: "var(--status-err-bg)",
                          }
                        : kind === "meta"
                          ? {
                              color: "var(--text-muted)",
                              backgroundColor: "transparent",
                            }
                          : {
                              color: "var(--text-secondary)",
                              backgroundColor: "transparent",
                            };
                  return (
                    <div
                      key={idx}
                      className="px-2 py-0.5 whitespace-pre rounded-xs"
                      style={lineStyle}
                    >
                      {line || " "}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="flex flex-col gap-1">
                <div className="text-[11px] font-semibold" style={{ color: "var(--text-muted)" }}>
                  Snapshot Payload
                </div>
                <pre
                  className="m-0 p-3 rounded-xl text-[11px] font-mono-tabular overflow-auto max-h-48"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--border-hairline)",
                    color: "var(--text-secondary)",
                  }}
                >
                  {JSON.stringify(diff.snapshot_payload, null, 2)}
                </pre>
              </div>
              <div className="flex flex-col gap-1">
                <div className="text-[11px] font-semibold" style={{ color: "var(--text-muted)" }}>
                  Current Payload
                </div>
                <pre
                  className="m-0 p-3 rounded-xl text-[11px] font-mono-tabular overflow-auto max-h-48"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--border-hairline)",
                    color: "var(--text-primary)",
                  }}
                >
                  {JSON.stringify(diff.current_payload, null, 2)}
                </pre>
              </div>
            </div>
          </>
        )}

        <div
          className="flex justify-end pt-2 border-t"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
            style={{
              backgroundColor: "var(--accent-primary)",
              color: "var(--accent-primary-ink)",
            }}
          >
            Close
          </button>
        </div>
      </div>
    </ModalDialog>
  );
}
