import type {
  BoardCard,
  ChartPayload,
  Dataset,
  Insight,
  LlmMode,
  MonitorSummary,
  SessionPayload,
  StageEvent,
} from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    throw new Error(await readErrorMessage(response));
  }
  return (await response.json()) as T;
}

interface ErrorEnvelopeShape {
  error?: { code?: string; message?: string };
  detail?: string;
}

/** Backend contract: every non-2xx response is {"error": {"code", "message"}}. */
export async function readErrorMessage(response: Response): Promise<string> {
  const fallback = `${response.status} ${response.statusText}`;
  try {
    const body = (await response.json()) as ErrorEnvelopeShape;
    return body.error?.message ?? body.detail ?? fallback;
  } catch {
    return fallback;
  }
}

export async function fetchDatasets(): Promise<{ mode: LlmMode; datasets: Dataset[] }> {
  return request("/api/datasets");
}

export async function createSession(datasetId: string): Promise<SessionPayload> {
  return request("/api/sessions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ dataset_id: datasetId }),
  });
}

export async function uploadCsv(file: File): Promise<{ upload_id: string; dataset: Dataset }> {
  const form = new FormData();
  form.append("file", file);
  return request("/api/uploads", { method: "POST", body: form });
}

export async function getTurn(turnId: string) {
  return request<{
    turn_id: string;
    question: string;
    sql: string;
    spec: Record<string, unknown>;
    chart: ChartPayload | null;
    insight: Insight | null;
    result: { columns: string[]; rows: Array<Array<string | number | null>> } | null;
  }>(`/api/turns/${turnId}`);
}

export async function pinTurn(turnId: string, title: string) {
  return request<{ card_id: string }>("/api/boards", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ turn_id: turnId, title }),
  });
}

export async function fetchBoards() {
  return request<{ cards: BoardCard[]; count: number }>("/api/boards");
}

export async function deleteCard(cardId: string) {
  return request<{ status: string }>(`/api/boards/${cardId}`, { method: "DELETE" });
}

export async function refreshCard(cardId: string) {
  return request<{ rows: Array<Array<string | number | null>>; columns: string[] }>(
    `/api/boards/${cardId}/refresh`,
    { method: "POST" },
  );
}

export function exportCardUrl(cardId: string) {
  return `/api/boards/${cardId}/export.md`;
}

export async function sendFeedback(turnId: string, value: "up" | "down") {
  return request<{ status: string }>(`/api/turns/${turnId}/feedback`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ value }),
  });
}

export async function fetchMonitor(days = 7): Promise<MonitorSummary> {
  return request(`/api/monitor/summary?days=${days}`);
}

export interface StreamHandlers {
  onStage?: (stage: StageEvent) => void;
  onChart?: (payload: ChartPayload) => void;
  onInsight?: (insight: Insight) => void;
  onNotice?: (notice: { level: string; text: string; suggestions?: string[] }) => void;
  onError?: (error: { code: string; message: string; suggestions?: string[] }) => void;
  onDone?: (done: {
    turn_id: string;
    status: string;
    repairs: number;
    latency_ms: number;
    tokens?: { in: number; out: number };
  }) => void;
}

/** POST + ReadableStream because EventSource cannot send a body. */
export async function streamChat(
  sessionId: string,
  question: string,
  spec: Record<string, unknown> | null,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const body: Record<string, unknown> = { session_id: sessionId, question };
  if (spec) body.spec = spec;

  const response = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) {
    throw new Error(await readErrorMessage(response));
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const chunk = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      handleChunk(chunk, handlers);
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) handleChunk(buffer, handlers);
}

function handleChunk(chunk: string, handlers: StreamHandlers) {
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
      handlers.onDone?.(data as { turn_id: string; status: string; repairs: number; latency_ms: number });
      break;
    default:
      break;
  }
}
