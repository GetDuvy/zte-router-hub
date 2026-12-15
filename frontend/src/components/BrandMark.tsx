import { useId } from "react";

interface BrandMarkProps {
  className?: string;
  live?: boolean;
}

/**
 * Mint Horizon geometric dual-node fiber-optic router hub emblem.
 * Uses CSS variables and unique SVG gradient IDs so multiple instances render cleanly.
 */
export function BrandMark({ className = "w-6 h-6", live = true }: BrandMarkProps) {
  const uid = useId().replace(/:/g, "");
  const gradId = `brand-mint-${uid}`;

  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={gradId} x1="16" y1="14" x2="48" y2="50" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="var(--text-primary)" />
          <stop offset="55%" stopColor="var(--accent-primary)" />
          <stop offset="100%" stopColor="var(--accent-text)" />
        </linearGradient>
      </defs>

      {/* Concentric Wi-Fi signal arcs */}
      <path
        d="M15.5 22.5C24.6 13.6 39.4 13.6 48.5 22.5"
        stroke="var(--accent-text)"
        strokeOpacity="0.48"
        strokeWidth="4"
        strokeLinecap="round"
      />
      <path
        d="M21.5 28.5C27.3 22.8 36.7 22.8 42.5 28.5"
        stroke={`url(#${gradId})`}
        strokeWidth="4.2"
        strokeLinecap="round"
      />

      {/* Dual-node mesh optical bridge */}
      <path
        d="M16 45L32 35L48 45"
        stroke="var(--accent-text)"
        strokeWidth="3.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M16 45H48"
        stroke="var(--accent-text)"
        strokeOpacity="0.4"
        strokeWidth="2.2"
        strokeDasharray="3 3.5"
        strokeLinecap="round"
      />

      {/* Fiber uplink stem */}
      <path
        d="M32 35V53"
        stroke={`url(#${gradId})`}
        strokeWidth="3.2"
        strokeLinecap="round"
      />
      <circle cx="32" cy="53" r="3" fill="var(--accent-text)" />

      {/* Left & Right router nodes */}
      <circle
        cx="16"
        cy="45"
        r="5"
        fill="var(--bg-surface)"
        stroke="var(--accent-text)"
        strokeWidth="2.8"
      />
      <circle cx="16" cy="45" r="1.8" fill="var(--text-primary)" />

      <circle
        cx="48"
        cy="45"
        r="5"
        fill="var(--bg-surface)"
        stroke="var(--accent-text)"
        strokeWidth="2.8"
      />
      <circle cx="48" cy="45" r="1.8" fill="var(--text-primary)" />

      {/* Central optical core */}
      {live && (
        <circle
          cx="32"
          cy="35"
          r="7.5"
          fill="var(--accent-text)"
          fillOpacity="0.22"
          className="live-ring"
        />
      )}
      <circle
        cx="32"
        cy="35"
        r="5.2"
        fill="var(--bg-surface)"
        stroke="var(--text-primary)"
        strokeWidth="2.4"
      />
      <circle cx="32" cy="35" r="2.3" fill="var(--accent-text)" />
    </svg>
  );
}
