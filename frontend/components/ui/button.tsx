import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "default" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "border-primary bg-primary text-white hover:border-primary-hover hover:bg-primary-hover",
  default: "border-line bg-surface text-ink-soft hover:border-line-strong hover:bg-surface-muted hover:text-ink",
  ghost: "border-transparent bg-transparent text-muted hover:bg-surface-muted hover:text-ink",
  danger: "border-danger-border bg-danger-soft text-danger hover:border-danger/60",
};

export function Button({
  variant = "default",
  className = "",
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; children?: ReactNode }) {
  return (
    <button
      className={`inline-flex min-h-11 items-center justify-center gap-1.5 rounded-[var(--radius-control)] border px-3.5 text-[13px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-55 md:min-h-9 ${VARIANTS[variant]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}

export function IconButton({
  className = "",
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { children: ReactNode }) {
  return (
    <button
      className={`inline-flex h-11 w-11 items-center justify-center rounded-[var(--radius-control)] border border-line bg-surface text-muted transition-colors hover:border-line-strong hover:bg-surface-muted hover:text-ink disabled:opacity-55 md:h-9 md:w-9 ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
