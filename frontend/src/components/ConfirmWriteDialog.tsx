import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FolderArchive,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { ApiError } from "../api/client";
import type { WriteResult } from "../types/api";
import { ModalDialog } from "./ModalDialog";
import { StatusPill } from "./StatusPill";

export interface ConfirmWriteDialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  targetLabel: string;
  moduleName: string;
  actionLabel?: string;
  dangerTone?: boolean;
  extraControls?: ReactNode;
  previewKey?: string | number;
  previewFn: () => Promise<WriteResult>;
  applyFn: () => Promise<WriteResult>;
  onApplied?: (result: WriteResult) => void | Promise<void>;
  renderSuccessExtra?: (result: WriteResult) => ReactNode;
}

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error) return err.message;
  return fallback;
}

export function ConfirmWriteDialog({
  open,
  onClose,
  title,
  subtitle,
  targetLabel,
  moduleName,
  actionLabel = "Confirm & Apply",
  dangerTone = false,
  extraControls,
  previewKey = 0,
  previewFn,
  applyFn,
  onApplied,
  renderSuccessExtra,
}: ConfirmWriteDialogProps) {
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewResult, setPreviewResult] = useState<WriteResult | null>(null);

  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applyResult, setApplyResult] = useState<WriteResult | null>(null);

  const requestSeqRef = useRef(0);
  const previewFnRef = useRef(previewFn);
  previewFnRef.current = previewFn;

  const runPreview = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewResult(null);
    setApplyError(null);
    try {
      const res = await previewFnRef.current();
      if (seq === requestSeqRef.current) {
        setPreviewResult(res);
      }
    } catch (err) {
      if (seq === requestSeqRef.current) {
        setPreviewError(formatError(err, "Dry-run preview failed."));
      }
    } finally {
      if (seq === requestSeqRef.current) {
        setPreviewLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open) {
      requestSeqRef.current += 1;
      setPreviewLoading(false);
      setPreviewError(null);
      setPreviewResult(null);
      setApplying(false);
      setApplyError(null);
      setApplyResult(null);
      return;
    }
    setApplyResult(null);
    void runPreview();
  }, [open, previewKey, runPreview]);

  const handleConfirmApply = async () => {
    setApplying(true);
    setApplyError(null);
    try {
      const res = await applyFn();
      setApplyResult(res);
      if (onApplied) {
        await onApplied(res);
      }
    } catch (err) {
      setApplyError(formatError(err, "Failed to apply configuration change."));
    } finally {
      setApplying(false);
    }
  };

  const activeResult = applyResult ?? previewResult;
  const warnings = activeResult?.warnings ?? [];
  const perRouter = activeResult?.per_router_results ?? [];

  return (
    <ModalDialog
      open={open}
      onClose={onClose}
      title={title}
      subtitle={subtitle}
      maxWidthClass="dialog-wide"
    >
      <div className="flex flex-col gap-4">
        {/* Target & Module metadata bar */}
        <div
          className="rounded-xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
          style={{
            backgroundColor: "var(--bg-surface-subtle)",
            border: "1px solid var(--border-hairline)",
          }}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span style={{ color: "var(--text-muted)" }}>Target:</span>
            <strong
              className="font-mono-tabular"
              style={{ color: "var(--text-primary)" }}
            >
              {targetLabel}
            </strong>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusPill tone="accent" mono>
              module: {activeResult?.module ?? moduleName}
            </StatusPill>
            <StatusPill
              tone={
                applyResult
                  ? applyResult.applied
                    ? "ok"
                    : "err"
                  : "neutral"
              }
              mono
            >
              {applyResult
                ? applyResult.applied
                  ? "applied"
                  : applyResult.error_code === "WRITE_NOT_PERSISTED"
                    ? "not persisted"
                    : "not applied"
                : "dry-run preview"}
            </StatusPill>
          </div>
        </div>

        {/* Optional caller controls (e.g., scope selector) */}
        {!applyResult && extraControls}

        {/* Preview Loading */}
        {previewLoading && (
          <div
            className="rounded-xl p-6 flex items-center justify-center gap-2.5 text-xs"
            style={{
              backgroundColor: "var(--bg-surface-subtle)",
              border: "1px solid var(--border-hairline)",
              color: "var(--text-secondary)",
            }}
          >
            <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
            <span>Running dry-run preview against router state...</span>
          </div>
        )}

        {/* Preview Error */}
        {previewError && (
          <div
            role="alert"
            className="rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs"
            style={{
              backgroundColor: "var(--status-err-bg)",
              border: "1px solid var(--status-err-border)",
              color: "var(--status-err-text)",
            }}
          >
            <span>{previewError}</span>
            <button
              type="button"
              onClick={() => void runPreview()}
              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium cursor-pointer"
              style={{
                backgroundColor: "var(--bg-surface)",
                color: "var(--text-primary)",
                border: "1px solid var(--border-hairline)",
              }}
            >
              <RefreshCw className="w-3 h-3" aria-hidden="true" />
              <span>Retry Preview</span>
            </button>
          </div>
        )}

        {/* Warnings */}
        {warnings.length > 0 && (
          <div
            role="status"
            className="rounded-xl p-3 flex flex-col gap-1 text-xs"
            style={{
              backgroundColor: "var(--status-warn-bg)",
              border: "1px solid var(--status-warn-border)",
              color: "var(--status-warn-text)",
            }}
          >
            <div className="flex items-center gap-1.5 font-semibold">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
              <span>Scope &amp; Safety Warnings</span>
            </div>
            <ul className="m-0 pl-5 flex flex-col gap-0.5">
              {warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Result banner after Apply */}
        {applyResult &&
          (!applyResult.applied ||
            applyResult.error_code === "WRITE_NOT_PERSISTED") && (
            <div
              role="alert"
              className="rounded-xl p-4 flex flex-col gap-2.5 text-xs"
              style={{
                backgroundColor: "var(--status-err-bg)",
                border: "1px solid var(--status-err-border)",
                color: "var(--status-err-text)",
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <AlertTriangle
                    className="w-4 h-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>Write Not Persisted</span>
                </div>
                {applyResult.error_code && (
                  <StatusPill tone="err" mono>
                    {applyResult.error_code}
                  </StatusPill>
                )}
              </div>
              <p className="m-0 leading-relaxed">
                The router accepted the request, but fresh read-back verification
                showed the target setting did not persist cleanly.
              </p>
              {applyResult.warnings.length > 0 && (
                <ul className="m-0 pl-5 flex flex-col gap-0.5">
                  {applyResult.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

        {applyResult &&
          applyResult.applied &&
          applyResult.error_code !== "WRITE_NOT_PERSISTED" && (
            <div
              role="status"
              className="rounded-xl p-4 flex flex-col gap-2.5 text-xs"
              style={{
                backgroundColor: "var(--status-ok-bg)",
                border: "1px solid var(--status-ok-border)",
                color: "var(--status-ok-text)",
              }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 font-semibold text-sm">
                  <CheckCircle2
                    className="w-4 h-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>Change Applied Successfully</span>
                </div>
                {applyResult.snapshot_id && (
                  <StatusPill tone="ok" mono>
                    snapshot: {applyResult.snapshot_id}
                  </StatusPill>
                )}
              </div>
              {renderSuccessExtra?.(applyResult)}
            </div>
          )}

        {/* Per-router results summary (when multi-router) */}
        {perRouter.length > 0 && (
          <div className="flex flex-col gap-1.5">
            <div
              className="text-[11px] font-semibold"
              style={{ color: "var(--text-secondary)" }}
            >
              Per-Router Execution Scope
            </div>
            <div className="flex flex-wrap gap-2">
              {perRouter.map((item, idx) => {
                const rid = String(item.router_id ?? `router-${idx + 1}`);
                const ok = item.ok !== false && !item.error;
                return (
                  <StatusPill key={rid + idx} tone={ok ? "ok" : "err"} mono>
                    {rid}: {ok ? String(item.status ?? "ready") : String(item.error ?? "error")}
                  </StatusPill>
                );
              })}
            </div>
          </div>
        )}

        {/* Dry-run / Applied payload + Before/After JSON diff */}
        {activeResult && !previewLoading && (
          <>
            <div className="flex flex-col gap-1.5">
              <div
                className="text-[11px] font-semibold"
                style={{ color: "var(--text-secondary)" }}
              >
                Target Payload (Secret-Redacted)
              </div>
              <pre
                className="m-0 p-3 rounded-xl text-[11px] font-mono-tabular overflow-x-auto max-h-36 overflow-y-auto"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  border: "1px solid var(--border-hairline)",
                  color: "var(--text-primary)",
                }}
              >
                {JSON.stringify(activeResult.target_payload ?? {}, null, 2)}
              </pre>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="flex flex-col gap-1.5">
                <div
                  className="text-[11px] font-semibold"
                  style={{ color: "var(--text-muted)" }}
                >
                  Before (Current State)
                </div>
                <pre
                  className="m-0 p-3 rounded-xl text-[11px] font-mono-tabular overflow-x-auto max-h-56 overflow-y-auto"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--border-hairline)",
                    color: "var(--text-secondary)",
                  }}
                >
                  {JSON.stringify(activeResult.before ?? {}, null, 2)}
                </pre>
              </div>

              <div className="flex flex-col gap-1.5">
                <div
                  className="text-[11px] font-semibold"
                  style={{ color: "var(--accent-text)" }}
                >
                  After ({applyResult ? "Resulting State" : "Predicted State"})
                </div>
                <pre
                  className="m-0 p-3 rounded-xl text-[11px] font-mono-tabular overflow-x-auto max-h-56 overflow-y-auto"
                  style={{
                    backgroundColor: "var(--bg-surface-subtle)",
                    border: "1px solid var(--accent-soft-border)",
                    color: "var(--text-primary)",
                  }}
                >
                  {JSON.stringify(activeResult.after ?? {}, null, 2)}
                </pre>
              </div>
            </div>
          </>
        )}

        {/* Auto-snapshot notice */}
        {!applyResult && (
          <div
            className="rounded-xl px-3.5 py-2.5 flex items-center gap-2 text-xs"
            style={{
              backgroundColor: "var(--accent-soft-bg)",
              border: "1px solid var(--accent-soft-border)",
              color: "var(--accent-text)",
            }}
          >
            <FolderArchive className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>
              Auto-snapshot will be saved before applying. Every mutation is recorded in{" "}
              <code className="font-mono-tabular">audit.jsonl</code>.
            </span>
          </div>
        )}

        {/* Apply Error */}
        {applyError && (
          <div
            role="alert"
            className="rounded-xl px-3.5 py-2.5 text-xs"
            style={{
              backgroundColor: "var(--status-err-bg)",
              border: "1px solid var(--status-err-border)",
              color: "var(--status-err-text)",
            }}
          >
            {applyError}
          </div>
        )}

        {/* Footer actions */}
        <div
          className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t"
          style={{ borderColor: "var(--border-hairline)" }}
        >
          {!applyResult ? (
            <>
              <button
                type="button"
                onClick={onClose}
                disabled={applying}
                className="rounded-lg px-3.5 py-2 text-xs font-medium cursor-pointer disabled:opacity-50"
                style={{
                  backgroundColor: "var(--bg-surface-subtle)",
                  color: "var(--text-secondary)",
                  border: "1px solid var(--border-hairline)",
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => void handleConfirmApply()}
                disabled={previewLoading || Boolean(previewError) || !previewResult || applying}
                className="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                style={{
                  backgroundColor: dangerTone
                    ? "var(--status-err-border)"
                    : "var(--accent-primary)",
                  color: dangerTone ? "#ffffff" : "var(--accent-primary-ink)",
                }}
              >
                {applying ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                    <span>Applying...</span>
                  </>
                ) : (
                  <>
                    <ShieldCheck className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>{actionLabel}</span>
                  </>
                )}
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-4 py-2 text-xs font-semibold cursor-pointer"
              style={{
                backgroundColor: "var(--accent-primary)",
                color: "var(--accent-primary-ink)",
              }}
            >
              Done
            </button>
          )}
        </div>
      </div>
    </ModalDialog>
  );
}
