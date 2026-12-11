import type { ButtonHTMLAttributes, ReactNode } from "react";

type Variant = "primary" | "default" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "border-primary bg-primary text-white hover:bg-[#245cd6]",
  default: "border-line bg-surface text-ink-soft hover:border-[#bfd3fb] hover:text-primary",
  ghost: "border-transparent bg-transparent text-muted hover:text-primary",
  danger: "border-danger/30 bg-danger-soft text-danger hover:border-danger/60",
};

export function Button({
  variant = "default",
  className = "",
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; children?: ReactNode }) {
  return (
    <button
      className={`inline-flex min-h-11 items-center justify-center gap-1.5 rounded-lg border px-3 text-[13px] font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-55 md:min-h-9 ${VARIANTS[variant]} ${className}`}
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
      className={`inline-flex h-11 w-11 items-center justify-center rounded-lg border border-line bg-surface text-muted transition-colors hover:border-[#bfd3fb] hover:text-primary disabled:opacity-55 md:h-9 md:w-9 ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
