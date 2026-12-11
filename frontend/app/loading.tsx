export default function Loading() {
  return (
    <div className="space-y-4" aria-busy="true" aria-live="polite">
      <span className="sr-only">页面加载中</span>
      <div className="h-7 w-48 animate-pulse rounded-lg bg-line" />
      <div className="grid gap-4 md:grid-cols-3">
        {[0, 1, 2].map((index) => (
          <div
            key={index}
            className="h-40 animate-pulse rounded-[var(--radius-card)] border border-line bg-surface"
          />
        ))}
      </div>
    </div>
  );
}
