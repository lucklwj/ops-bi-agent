import type { HTMLAttributes, ReactNode } from "react";

export function Card({
  className = "",
  children,
  ...props
}: HTMLAttributes<HTMLDivElement> & { children: ReactNode }) {
  return (
    <div
      className={`rounded-[var(--radius-card)] border border-line bg-surface shadow-[var(--shadow-card)] ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}

export function PanelHeading({
  children,
  aside,
}: {
  children: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className="flex items-center gap-2 px-4 pt-4 pb-2">
      <h2 className="m-0 text-[11px] font-semibold tracking-[0.08em] text-muted uppercase">
        {children}
      </h2>
      {aside ? <div className="ml-auto">{aside}</div> : null}
    </div>
  );
}
