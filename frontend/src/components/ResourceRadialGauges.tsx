interface ResourceRadialGaugesProps {
  cpuPercent: number;
  ramPercent: number;
}

function meterColor(value: number): string {
  if (value >= 90) return "var(--status-err-text)";
  if (value >= 75) return "var(--status-warn-text)";
  return "var(--accent-primary)";
}

function RadialGauge({
  label,
  value,
}: {
  label: string;
  value: number;
}) {
  const clamped = Math.min(100, Math.max(0, value));
  const size = 60;
  const stroke = 5.5;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const dashOffset = circumference * (1 - clamped / 100);
  const color = meterColor(clamped);

  return (
    <div className="flex items-center gap-2.5">
      <svg
        viewBox={`0 0 ${size} ${size}`}
        className="w-12 h-12 shrink-0"
        role="img"
        aria-label={`${label} utilization ${clamped.toFixed(0)} percent`}
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="var(--bg-surface-subtle)"
          strokeWidth={stroke}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
          className="gauge-arc"
        />
        <text
          x={size / 2}
          y={size / 2 + 1}
          textAnchor="middle"
          dominantBaseline="central"
          fill="var(--text-primary)"
          fontSize="12.5"
          fontWeight="600"
          className="font-mono-tabular"
        >
          {clamped.toFixed(0)}%
        </text>
      </svg>
      <div className="min-w-0">
        <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
          {label}
        </div>
        <div
          className="font-mono-tabular text-xs font-semibold"
          style={{ color }}
        >
          {clamped >= 90 ? "High" : clamped >= 75 ? "Warm" : "Normal"}
        </div>
      </div>
    </div>
  );
}

export function ResourceRadialGauges({
  cpuPercent,
  ramPercent,
}: ResourceRadialGaugesProps) {
  return (
    <>
      <RadialGauge label="CPU" value={cpuPercent} />
      <RadialGauge label="RAM" value={ramPercent} />
    </>
  );
}
