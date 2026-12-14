import { errorFromResponse } from "@/lib/api/errors";
import type {
  ChartPayload,
  Clarification,
  DoneEvent,
  Insight,
  StageEvent,
} from "@/lib/api/types";

export interface StreamHandlers {
  onStage?: (stage: StageEvent) => void;
  onChart?: (payload: ChartPayload) => void;
  onInsight?: (insight: Insight) => void;
  onClarify?: (clarification: Clarification) => void;
  onNotice?: (notice: { level: string; text: string; suggestions?: string[] }) => void;
  onError?: (error: { code: string; message: string; suggestions?: string[] }) => void;
  onDone?: (done: DoneEvent) => void;
}

function dispatch(chunk: string, handlers: StreamHandlers): void {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event: ")) event = line.slice(7).trim();
    else if (line.startsWith("data: ")) dataLines.push(line.slice(6));
  }
  if (!dataLines.length) return;
  let data: unknown;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch {
    return;
  }
  switch (event) {
    case "stage":
      handlers.onStage?.(data as StageEvent);
      break;
    case "chart":
      handlers.onChart?.(data as ChartPayload);
      break;
    case "insight":
      handlers.onInsight?.(data as Insight);
      break;
    case "clarify":
      handlers.onClarify?.(data as Clarification);
      break;
    case "notice":
      handlers.onNotice?.(data as { level: string; text: string; suggestions?: string[] });
      break;
    case "error": {
      const payload = data as {
        error?: { code?: string; message?: string };
        code?: string;
        message?: string;
        suggestions?: string[];
      };
      const body = payload.error ?? payload;
      handlers.onError?.({
        code: body.code ?? "UNKNOWN",
        message: body.message ?? "请求失败",
        suggestions: payload.suggestions,
      });
      break;
    }
    case "done":
      handlers.onDone?.(data as DoneEvent);
      break;
    default:
      break;
  }
}

/** POST + ReadableStream (EventSource cannot carry a JSON body); abortable. */
export async function streamChat(
  sessionId: string,
  question: string,
  spec: Record<string, unknown> | null,
  handlers: StreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const body: Record<string, unknown> = { session_id: sessionId, question };
  if (spec) body.spec = spec;

  const response = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    credentials: "same-origin",
    signal,
  });
  if (!response.ok || !response.body) {
    throw await errorFromResponse(response);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const chunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        dispatch(chunk, handlers);
        boundary = buffer.indexOf("\n\n");
      }
    }
    if (buffer.trim()) dispatch(buffer, handlers);
  } finally {
    reader.releaseLock();
  }
}
