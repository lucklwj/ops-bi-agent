import { AppError, errorFromResponse, normalizeError } from "@/lib/api/errors";
import type {
  BoardListPayload,
  DatasetListPayload,
  HealthPayload,
  MonitorSummary,
  RefreshPayload,
  SessionPayload,
  SessionTurnsPayload,
  TurnDetail,
  UploadPayload,
} from "@/lib/api/types";

export const API_BASE = "/api";
const DEFAULT_TIMEOUT_MS = 30_000;

interface RequestOptions {
  method?: "GET" | "POST" | "DELETE";
  body?: unknown;
  timeoutMs?: number;
  signal?: AbortSignal;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const onAbort = () => controller.abort();
  options.signal?.addEventListener("abort", onAbort);
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      method: options.method ?? "GET",
      headers: options.body ? { "content-type": "application/json" } : undefined,
      body: options.body ? JSON.stringify(options.body) : undefined,
      signal: controller.signal,
    });
    if (!response.ok) {
      throw await errorFromResponse(response);
    }
    return (await response.json()) as T;
  } catch (error) {
    if (controller.signal.aborted && !(error instanceof AppError)) {
      throw new AppError({
        code: "TIMEOUT",
        message: "请求超时",
        userMessage: "请求超时，请重试",
        retryable: true,
      });
    }
    throw normalizeError(error);
  } finally {
    clearTimeout(timeout);
    options.signal?.removeEventListener("abort", onAbort);
  }
}

export function getHealth(): Promise<HealthPayload> {
  return request<HealthPayload>("/health");
}

export function getDatasets(): Promise<DatasetListPayload> {
  return request<DatasetListPayload>("/datasets");
}

export function createSession(datasetId: string): Promise<SessionPayload> {
  return request<SessionPayload>("/sessions", { method: "POST", body: { dataset_id: datasetId } });
}

export function getSession(sessionId: string): Promise<SessionPayload> {
  return request<SessionPayload>(`/sessions/${encodeURIComponent(sessionId)}`);
}

export function getSessionTurns(sessionId: string, limit = 50): Promise<SessionTurnsPayload> {
  return request<SessionTurnsPayload>(`/sessions/${encodeURIComponent(sessionId)}/turns?limit=${limit}`);
}

export function getTurn(turnId: string): Promise<TurnDetail> {
  return request<TurnDetail>(`/turns/${encodeURIComponent(turnId)}`);
}

export async function uploadCsv(file: File): Promise<UploadPayload> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`${API_BASE}/uploads`, { method: "POST", body: form });
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as UploadPayload;
}

export function pinTurn(
  turnId: string,
  title: string,
  stepId?: string,
): Promise<{ card_id: string }> {
  return request<{ card_id: string }>("/boards", {
    method: "POST",
    body: { turn_id: turnId, title, ...(stepId ? { step_id: stepId } : {}) },
  });
}

export function getBoards(): Promise<BoardListPayload> {
  return request<BoardListPayload>("/boards");
}

export function deleteCard(cardId: string): Promise<{ status: string }> {
  return request<{ status: string }>(`/boards/${encodeURIComponent(cardId)}`, { method: "DELETE" });
}

export function refreshCard(cardId: string): Promise<RefreshPayload> {
  return request<RefreshPayload>(`/boards/${encodeURIComponent(cardId)}/refresh`, { method: "POST" });
}

export function exportCardUrl(cardId: string): string {
  return `${API_BASE}/boards/${encodeURIComponent(cardId)}/export.md`;
}

export function sendFeedback(turnId: string, value: "up" | "down"): Promise<{ status: string }> {
  return request<{ status: string }>(`/turns/${encodeURIComponent(turnId)}/feedback`, {
    method: "POST",
    body: { value },
  });
}

export function getMonitor(days = 7): Promise<MonitorSummary> {
  return request<MonitorSummary>(`/monitor/summary?days=${days}`);
}
