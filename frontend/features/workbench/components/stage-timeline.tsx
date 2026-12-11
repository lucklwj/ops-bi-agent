"use client";

import { AlertTriangle, Check, Loader2, Minus, RotateCw } from "lucide-react";
import type { StageEvent } from "@/lib/api/types";

const ORDER = ["plan", "compile", "exec", "verify", "present"];

const ICONS = {
  start: Loader2,
  done: Check,
  retry: RotateCw,
  error: AlertTriangle,
  skip: Minus,
} as const;

const TONES: Record<string, string> = {
  start: "border-[#bfd3fb] bg-primary-soft text-primary",
  done: "border-[#a7f3d0] bg-success-soft text-[#047857]",
  retry: "border-[#fde68a] bg-warning-soft text-warning",
  error: "border-[#fecaca] bg-danger-soft text-danger",
  skip: "border-line bg-surface-muted text-muted",
};

function collapse(stages: StageEvent[]): StageEvent[] {
  const latest = new Map<string, StageEvent>();
  for (const stage of stages) latest.set(stage.stage, stage);
  return ORDER.map((name) => latest.get(name)).filter((stage): stage is StageEvent => Boolean(stage));
}

export function StageTimeline({ stages }: { stages: StageEvent[] }) {
  const visible = collapse(stages);
  const detail =
    visible.find((stage) => stage.status === "retry")?.detail ??
    visible.find((stage) => stage.status === "error")?.detail;

  return (
    <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface-muted px-4 py-2.5">
      <ul className="flex flex-wrap items-center gap-1.5" aria-live="polite" aria-atomic="false">
        {visible.map((stage) => {
          const Icon = ICONS[stage.status];
          return (
            <li
              key={stage.stage}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11.5px] font-semibold ${
                TONES[stage.status]
              }`}
            >
              <Icon
                aria-hidden
                className={`h-3 w-3 ${stage.status === "start" ? "animate-spin" : ""}`}
              />
              {stage.label}
              {stage.status === "retry" && stage.attempt ? `（${stage.attempt}）` : null}
            </li>
          );
        })}
      </ul>
      {detail ? <p className="w-full text-[11.5px] text-muted">{detail}</p> : null}
    </div>
  );
}
