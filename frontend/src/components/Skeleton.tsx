export function SkeletonBlock({ className = "h-4 w-full" }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={`skeleton-shimmer rounded-md ${className}`}
    />
  );
}

export function CardSkeleton() {
  return (
    <div
      className="rounded-xl p-5 flex flex-col gap-3"
      style={{
        backgroundColor: "var(--bg-surface)",
        border: "1px solid var(--border-hairline)",
      }}
    >
      <div className="flex items-center justify-between gap-4">
        <SkeletonBlock className="h-5 w-40" />
        <SkeletonBlock className="h-5 w-20 rounded-full" />
      </div>
      <SkeletonBlock className="h-3 w-56" />
      <div className="grid grid-cols-2 gap-3 pt-2">
        <SkeletonBlock className="h-14" />
        <SkeletonBlock className="h-14" />
      </div>
      <SkeletonBlock className="h-20 w-full mt-1" />
    </div>
  );
}
