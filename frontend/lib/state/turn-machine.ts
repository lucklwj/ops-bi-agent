import type {
  ChartPayload,
  Clarification,
  DoneEvent,
  Insight,
  StageEvent,
  TurnDetail,
  TurnSummary,
} from "@/lib/api/types";

export type UiTurnStatus =
  | "submitting"
  | "running"
  | "streaming"
  | "succeeded"
  | "empty"
  | "clarifying"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface UiTurn {
  id: string;
  question: string;
  status: UiTurnStatus;
  stages: StageEvent[];
  chart?: ChartPayload;
  insight?: Insight;
  clarification?: Clarification;
  notice?: { level: string; text: string; suggestions?: string[] };
  error?: { code: string; message: string; suggestions?: string[] };
  done?: DoneEvent;
  pinned?: boolean;
  pinnedSteps?: string[];
}

export const TERMINAL: ReadonlySet<UiTurnStatus> = new Set([
  "succeeded",
  "empty",
  "clarifying",
  "failed",
  "cancelled",
  "interrupted",
]);

/** Unknown backend states must never silently become success. */
export function mapBackendStatus(status: string | null | undefined): UiTurnStatus {
  switch (status) {
    case "ok":
      return "succeeded";
    case "empty":
      return "empty";
    case "needs_clarification":
      return "clarifying";
    case "error":
      return "failed";
    case "interrupted":
      return "interrupted";
    case "running":
      return "running";
    default:
      return "failed";
  }
}

export function fromSummary(summary: TurnSummary): UiTurn {
  const status = mapBackendStatus(summary.status);
  return {
    id: summary.turn_id,
    question: summary.question,
    status,
    stages: [],
    // "empty" is a successful query with no rows; its error field may carry the
    // legacy EMPTY_RESULT code and must not be rendered as a failure.
    error: status === "empty" || !summary.error ? undefined : { code: "BACKEND", message: summary.error },
  };
}

export function fromDetail(detail: TurnDetail): UiTurn {
  const status = mapBackendStatus(detail.status);
  const chart = detail.chart
    ? { ...detail.chart, steps: detail.steps ?? detail.chart.steps }
    : undefined;
  return {
    id: detail.turn_id,
    question: detail.question,
    status,
    stages: [],
    chart,
    insight: detail.insight ?? undefined,
    clarification: detail.clarification ?? undefined,
    error: status === "empty" || !detail.error ? undefined : { code: "BACKEND", message: detail.error },
  };
}

export function applyStage(turn: UiTurn, stage: StageEvent): UiTurn {
  return {
    ...turn,
    status:
      stage.status === "start" || stage.status === "retry"
        ? "streaming"
        : stage.status === "error"
          ? "failed"
          : turn.status,
    stages: [...turn.stages, stage],
  };
}

export function applyChart(turn: UiTurn, chart: ChartPayload): UiTurn {
  return { ...turn, chart };
}

export function applyInsight(turn: UiTurn, insight: Insight): UiTurn {
  return { ...turn, insight };
}

export function applyClarify(turn: UiTurn, clarification: Clarification): UiTurn {
  return { ...turn, clarification, status: "clarifying" };
}

export function applyNotice(turn: UiTurn, notice: UiTurn["notice"]): UiTurn {
  return { ...turn, notice };
}

export function applyError(turn: UiTurn, error: NonNullable<UiTurn["error"]>): UiTurn {
  return { ...turn, error, status: "failed" };
}

export function applyDone(turn: UiTurn, done: DoneEvent): UiTurn {
  const status = mapBackendStatus(done.status);
  return { ...turn, done, status: status === "running" ? "succeeded" : status };
}

export function markCancelled(turn: UiTurn): UiTurn {
  return { ...turn, status: "cancelled" };
}

export function isBusy(status: UiTurnStatus): boolean {
  return status === "submitting" || status === "running" || status === "streaming";
}
