import type { StageEvent } from "../lib/types";

const ORDER = ["plan", "compile", "exec", "verify", "present"];

function collapse(stages: StageEvent[]): StageEvent[] {
  const latest = new Map<string, StageEvent>();
  for (const stage of stages) latest.set(stage.stage, stage);
  return ORDER.map((name) => latest.get(name)).filter((stage): stage is StageEvent => Boolean(stage));
}

const STATUS_CLASS: Record<string, string> = {
  start: "running",
  done: "done",
  retry: "retry",
  error: "error",
  skip: "done",
};

const STATUS_ICON: Record<string, string> = {
  start: "●",
  done: "✓",
  retry: "↻",
  error: "!",
  skip: "–",
};

export function StageTimeline({ stages }: { stages: StageEvent[] }) {
  const visible = collapse(stages);
  const detail = visible.find((stage) => stage.status === "retry")?.detail
    ?? visible.find((stage) => stage.status === "error")?.detail;

  return (
    <div className="stages">
      {visible.map((stage) => (
        <span className={`stage ${STATUS_CLASS[stage.status] ?? ""}`} key={stage.stage}>
          <span className="icon">{STATUS_ICON[stage.status] ?? "·"}</span>
          {stage.label}
          {stage.status === "done" && stage.stage === "exec" && stage.detail ? ` · ${stage.detail}` : ""}
          {stage.status === "retry" && stage.attempt ? `（${stage.attempt}）` : ""}
        </span>
      ))}
      {detail ? <div className="stage-detail">{detail}</div> : null}
    </div>
  );
}
