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
  start: "text-primary",
  done: "text-success",
  retry: "text-warning",
  error: "text-danger",
  skip: "text-faint",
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
    <div className="border-b border-line/70 px-1 pb-2 sm:px-3">
      <ul
        className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-1.5"
        aria-live="polite"
        aria-atomic="false"
      >
        <li className="text-[11px] font-medium tracking-[0.06em] text-faint uppercase">
          分析过程
        </li>
        {visible.map((stage) => {
          const Icon = ICONS[stage.status];
          return (
            <li
              key={stage.stage}
              className={`inline-flex items-center gap-1.5 text-[11.5px] font-medium ${TONES[stage.status]}`}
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
      {detail ? <p className="pb-1 text-[11.5px] text-muted">{detail}</p> : null}
    </div>
  );
}
