import type { ReactNode } from "react";

type Tone = "neutral" | "primary" | "success" | "warning" | "danger";

const TONES: Record<Tone, string> = {
  neutral: "border-line bg-surface-muted text-ink-soft",
  primary: "border-[#bfd3fb] bg-primary-soft text-primary",
  success: "border-[#a7f3d0] bg-success-soft text-[#047857]",
  warning: "border-[#fde68a] bg-warning-soft text-warning",
  danger: "border-[#fecaca] bg-danger-soft text-danger",
};

export function Badge({
  tone = "neutral",
  children,
  className = "",
}: {
  tone?: Tone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11.5px] leading-5 ${TONES[tone]} ${className}`}
    >
      {children}
    </span>
  );
}
