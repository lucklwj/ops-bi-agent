import type {
  ChartPayload,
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
  notice?: { level: string; text: string; suggestions?: string[] };
  error?: { code: string; message: string; suggestions?: string[] };
  done?: DoneEvent;
  pinned?: boolean;
}

export const TERMINAL: ReadonlySet<UiTurnStatus> = new Set([
  "succeeded",
  "empty",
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
  return {
    id: summary.turn_id,
    question: summary.question,
    status: mapBackendStatus(summary.status),
    stages: [],
    error: summary.error ? { code: "BACKEND", message: summary.error } : undefined,
  };
}

export function fromDetail(detail: TurnDetail): UiTurn {
  return {
    id: detail.turn_id,
    question: detail.question,
    status: mapBackendStatus(detail.status),
    stages: [],
    chart: detail.chart ?? undefined,
    insight: detail.insight ?? undefined,
    error: detail.error ? { code: "BACKEND", message: detail.error } : undefined,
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
