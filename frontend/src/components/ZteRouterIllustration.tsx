import { useId } from "react";

interface ZteRouterIllustrationProps {
  model: "F6600P" | "F670L" | string;
  role: "primary_ont" | "secondary_ap";
  online: boolean;
  ponHealth?: "optimal" | "warning" | "critical" | "unavailable";
  compact?: boolean;
  className?: string;
}

/**
 * Bespoke architectural SVG illustration of ZTE F6600P (4-antenna GPON ONT)
 * and ZTE F670L (dual-antenna secondary AP) with live LED status indicators.
 */
export function ZteRouterIllustration({
  model,
  role,
  online,
  ponHealth = "optimal",
  compact = false,
  className = "",
}: ZteRouterIllustrationProps) {
  const uid = useId().replace(/:/g, "");
  const chassisGradId = `chassis-${uid}`;
  const bevelGradId = `bevel-${uid}`;
  const isOnt = role === "primary_ont" || model.toUpperCase().includes("6600");

  const pwrColor = online ? "var(--accent-text)" : "var(--status-err-text)";
  const ponColor = !online
    ? "var(--status-err-text)"
    : ponHealth === "critical"
      ? "var(--status-err-text)"
      : ponHealth === "warning"
        ? "var(--status-warn-text)"
        : "var(--accent-text)";
  const netColor = online ? "var(--accent-text)" : "var(--text-muted)";

  if (compact) {
    return (
      <svg
        viewBox="0 0 68 48"
        fill="none"
        className={className || "w-10 h-7 shrink-0"}
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={chassisGradId} x1="8" y1="22" x2="60" y2="42" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="var(--bg-surface-elevated)" />
            <stop offset="100%" stopColor="var(--bg-surface-subtle)" />
          </linearGradient>
        </defs>

        {/* Antennas */}
        {isOnt ? (
          <>
            <path d="M16 24L13 7" stroke="var(--text-secondary)" strokeWidth="2.4" strokeLinecap="round" />
            <path d="M27 24L25 6" stroke="var(--text-secondary)" strokeWidth="2.4" strokeLinecap="round" />
            <path d="M41 24L43 6" stroke="var(--text-secondary)" strokeWidth="2.4" strokeLinecap="round" />
            <path d="M52 24L55 7" stroke="var(--text-secondary)" strokeWidth="2.4" strokeLinecap="round" />
          </>
        ) : (
          <>
            <path d="M20 25L17 8" stroke="var(--text-secondary)" strokeWidth="2.6" strokeLinecap="round" />
            <path d="M48 25L51 8" stroke="var(--text-secondary)" strokeWidth="2.6" strokeLinecap="round" />
          </>
        )}

        {/* Chassis */}
        <rect
          x="7"
          y="23"
          width="54"
          height="16"
          rx="4"
          fill={`url(#${chassisGradId})`}
          stroke={online ? "var(--accent-soft-border)" : "var(--border-hairline)"}
          strokeWidth="1.5"
        />
        {/* Vents */}
        <path d="M13 28H25" stroke="var(--border-strong)" strokeWidth="1.3" strokeLinecap="round" />
        {/* LEDs */}
        <circle cx="38" cy="31" r="2" fill={pwrColor} />
        <circle cx="45" cy="31" r="2" fill={isOnt ? ponColor : netColor} />
        <circle cx="52" cy="31" r="2" fill={netColor} />

        {/* SC/APC green fiber boot on ONT or LAN port highlight on AP */}
        {isOnt ? (
          <rect x="29" y="39" width="10" height="4" rx="1.2" fill="var(--accent-primary)" />
        ) : (
          <rect x="28" y="39" width="12" height="3.5" rx="1" fill="var(--border-strong)" />
        )}
      </svg>
    );
  }

  return (
    <svg
      viewBox="0 0 120 78"
      fill="none"
      className={className || "w-24 h-16 shrink-0"}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={chassisGradId} x1="16" y1="36" x2="104" y2="68" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="var(--bg-surface-elevated)" />
          <stop offset="100%" stopColor="var(--bg-surface-subtle)" />
        </linearGradient>
        <linearGradient id={bevelGradId} x1="60" y1="36" x2="60" y2="48" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="var(--accent-primary)" stopOpacity="0.22" />
          <stop offset="100%" stopColor="var(--accent-primary)" stopOpacity="0" />
        </linearGradient>
      </defs>

      {/* Subtle signal wave arcs above chassis when online */}
      {online && (
        <>
          <path
            d="M46 14C54 8 66 8 74 14"
            stroke="var(--accent-text)"
            strokeOpacity="0.32"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
          <path
            d="M51 20C56.5 16 63.5 16 69 20"
            stroke="var(--accent-text)"
            strokeOpacity="0.58"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
        </>
      )}

      {/* Antennas */}
      {isOnt ? (
        <>
          <path d="M26 39L21 11" stroke="var(--text-secondary)" strokeWidth="3.6" strokeLinecap="round" />
          <path d="M44 38L41 9" stroke="var(--text-secondary)" strokeWidth="3.6" strokeLinecap="round" />
          <path d="M76 38L79 9" stroke="var(--text-secondary)" strokeWidth="3.6" strokeLinecap="round" />
          <path d="M94 39L99 11" stroke="var(--text-secondary)" strokeWidth="3.6" strokeLinecap="round" />
          {/* Antenna accent bands */}
          <path d="M22.2 18L21.6 14.5" stroke="var(--accent-text)" strokeWidth="2" strokeLinecap="round" />
          <path d="M97.8 18L98.4 14.5" stroke="var(--accent-text)" strokeWidth="2" strokeLinecap="round" />
        </>
      ) : (
        <>
          <path d="M33 39L27 12" stroke="var(--text-secondary)" strokeWidth="4" strokeLinecap="round" />
          <path d="M87 39L93 12" stroke="var(--text-secondary)" strokeWidth="4" strokeLinecap="round" />
          <path d="M28.6 19.5L27.8 16" stroke="var(--accent-text)" strokeWidth="2" strokeLinecap="round" />
          <path d="M91.4 19.5L92.2 16" stroke="var(--accent-text)" strokeWidth="2" strokeLinecap="round" />
        </>
      )}

      {/* Shadow foot */}
      <ellipse cx="60" cy="69" rx="44" ry="4" fill="var(--border-hairline)" />

      {/* Main router chassis */}
      <path
        d="M14 43C14 39.7 16.7 37 20 37H100C103.3 37 106 39.7 106 43L109 57C109.6 60.2 107.1 63 103.8 63H16.2C12.9 63 10.4 60.2 11 57L14 43Z"
        fill={`url(#${chassisGradId})`}
        stroke={online ? "var(--accent-soft-border)" : "var(--border-strong)"}
        strokeWidth="1.6"
      />

      {/* Top chamfer highlight */}
      <path
        d="M18 38.5H102L104.5 46H15.5L18 38.5Z"
        fill={`url(#${bevelGradId})`}
      />

      {/* Cooling vents */}
      <path
        d="M21 49H44M21 53H39"
        stroke="var(--border-strong)"
        strokeWidth="1.6"
        strokeLinecap="round"
      />

      {/* Status LED Strip */}
      <rect
        x="55"
        y="47.5"
        width="44"
        height="8"
        rx="4"
        fill="var(--bg-surface)"
        stroke="var(--border-hairline)"
        strokeWidth="1"
      />

      {/* PWR LED */}
      <circle cx="63" cy="51.5" r="2.2" fill={pwrColor} />
      {/* PON / Uplink LED */}
      {online && ponHealth === "optimal" && (
        <circle
          cx="73"
          cy="51.5"
          r="3.8"
          fill={isOnt ? ponColor : netColor}
          fillOpacity="0.25"
          className="live-ring"
        />
      )}
      <circle cx="73" cy="51.5" r="2.2" fill={isOnt ? ponColor : netColor} />
      {/* NET LED */}
      <circle cx="83" cy="51.5" r="2.2" fill={netColor} />
      {/* Wi-Fi LED */}
      <circle cx="92" cy="51.5" r="2.2" fill={netColor} />

      {/* Bottom port detail: SC/APC green fiber boot for ONT, LAN RJ45 bay for AP */}
      {isOnt ? (
        <g>
          <rect x="49" y="63" width="22" height="5" rx="1.5" fill="var(--accent-primary)" />
          <path d="M60 68V75" stroke="var(--accent-text)" strokeWidth="2" strokeLinecap="round" />
        </g>
      ) : (
        <g>
          <rect
            x="46"
            y="63"
            width="28"
            height="4.5"
            rx="1.2"
            fill="var(--bg-surface)"
            stroke="var(--border-strong)"
            strokeWidth="1.2"
          />
          <rect x="52" y="64.3" width="5" height="2" rx="0.5" fill="var(--accent-text)" />
          <rect x="63" y="64.3" width="5" height="2" rx="0.5" fill="var(--text-muted)" />
        </g>
      )}
    </svg>
  );
}
