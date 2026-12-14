import { describe, expect, it } from "vitest";
import {
  applyClarify,
  applyDone,
  applyError,
  applyStage,
  fromSummary,
  isBusy,
  mapBackendStatus,
  markCancelled,
  TERMINAL,
  type UiTurn,
} from "@/lib/state/turn-machine";

const base: UiTurn = { id: "t1", question: "q", status: "submitting", stages: [] };

describe("mapBackendStatus", () => {
  it("maps known backend states", () => {
    expect(mapBackendStatus("ok")).toBe("succeeded");
    expect(mapBackendStatus("empty")).toBe("empty");
    expect(mapBackendStatus("error")).toBe("failed");
    expect(mapBackendStatus("interrupted")).toBe("interrupted");
    expect(mapBackendStatus("running")).toBe("running");
    expect(mapBackendStatus("needs_clarification")).toBe("clarifying");
  });

  it("treats unknown states as failed rather than success", () => {
    expect(mapBackendStatus("weird")).toBe("failed");
    expect(mapBackendStatus(null)).toBe("failed");
  });
});

describe("turn transitions", () => {
  it("streams while stages arrive", () => {
    const turn = applyStage(base, { stage: "plan", label: "拆解口径", status: "start" });
    expect(turn.status).toBe("streaming");
    expect(turn.stages).toHaveLength(1);
    expect(isBusy(turn.status)).toBe(true);
  });

  it("marks failure on a stage error", () => {
    const turn = applyStage(base, { stage: "plan", label: "拆解口径", status: "error" });
    expect(turn.status).toBe("failed");
  });

  it("maps done status and keeps the payload", () => {
    const turn = applyDone(base, { turn_id: "t1", status: "ok", repairs: 0, latency_ms: 10 });
    expect(turn.status).toBe("succeeded");
    expect(turn.done?.latency_ms).toBe(10);
    expect(TERMINAL.has(turn.status)).toBe(true);
  });

  it("treats empty as a terminal non-failure state", () => {
    const turn = applyDone(base, { turn_id: "t1", status: "empty", repairs: 0, latency_ms: 5 });
    expect(turn.status).toBe("empty");
    expect(TERMINAL.has(turn.status)).toBe(true);
  });

  it("keeps an error message and code", () => {
    const turn = applyError(base, { code: "MODEL_UNAVAILABLE", message: "模型不可用" });
    expect(turn.status).toBe("failed");
    expect(turn.error?.code).toBe("MODEL_UNAVAILABLE");
  });

  it("marks cancelled when the user stops waiting", () => {
    const turn = markCancelled({ ...base, status: "streaming" });
    expect(turn.status).toBe("cancelled");
  });

  it("keeps clarification options as a terminal non-failure turn", () => {
    const clarification = {
      question: "请选择口径",
      options: [
        {
          label: "GMV 趋势",
          description: "按 GMV",
          spec: { intent: "trend" },
          assumptions: [],
        },
        {
          label: "订单趋势",
          description: "按订单数",
          spec: { intent: "trend" },
          assumptions: [],
        },
      ],
    };
    const turn = applyClarify(base, clarification);
    expect(turn.status).toBe("clarifying");
    expect(turn.clarification?.options).toHaveLength(2);
    expect(TERMINAL.has(turn.status)).toBe(true);
  });
});

describe("fromSummary", () => {
  it("restores a history turn from the backend summary", () => {
    const turn = fromSummary({
      turn_id: "abc",
      question: "GMV 趋势",
      status: "ok",
      created_at: "2026-12-11T00:00:00Z",
      latency_ms: 123,
      repairs: 0,
      error: null,
      mode: "deepseek",
      has_chart: true,
    });
    expect(turn.id).toBe("abc");
    expect(turn.status).toBe("succeeded");
    expect(turn.chart).toBeUndefined();
  });

  it("never renders a legacy EMPTY_RESULT as a failure", () => {
    const turn = fromSummary({
      turn_id: "empty1",
      question: "条件太窄",
      status: "empty",
      created_at: "2026-12-11T00:00:00Z",
      latency_ms: 10,
      repairs: 0,
      error: "EMPTY_RESULT",
      mode: "deepseek",
      has_chart: false,
    });
    expect(turn.status).toBe("empty");
    expect(turn.error).toBeUndefined();
  });
});
