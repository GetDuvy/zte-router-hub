import type { ReactNode } from "react";

export type PillTone = "ok" | "warn" | "err" | "neutral" | "accent";

interface StatusPillProps {
  tone: PillTone;
  icon?: ReactNode;
  children: ReactNode;
  mono?: boolean;
  className?: string;
}

const toneStyles: Record<
  PillTone,
  { bg: string; text: string; border: string }
> = {
  ok: {
    bg: "var(--status-ok-bg)",
    text: "var(--status-ok-text)",
    border: "var(--status-ok-border)",
  },
  warn: {
    bg: "var(--status-warn-bg)",
    text: "var(--status-warn-text)",
    border: "var(--status-warn-border)",
  },
  err: {
    bg: "var(--status-err-bg)",
    text: "var(--status-err-text)",
    border: "var(--status-err-border)",
  },
  accent: {
    bg: "var(--accent-soft-bg)",
    text: "var(--accent-text)",
    border: "var(--accent-soft-border)",
  },
  neutral: {
    bg: "var(--bg-surface-subtle)",
    text: "var(--text-secondary)",
    border: "var(--border-hairline)",
  },
};

export function StatusPill({
  tone,
  icon,
  children,
  mono = false,
  className = "",
}: StatusPillProps) {
  const s = toneStyles[tone];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${
        mono ? "font-mono-tabular" : ""
      } ${className}`}
      style={{
        backgroundColor: s.bg,
        color: s.text,
        border: `1px solid ${s.border}`,
      }}
    >
      {icon}
      <span>{children}</span>
    </span>
  );
}
