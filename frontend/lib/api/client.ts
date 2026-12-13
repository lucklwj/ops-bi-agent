import { AppError, errorFromResponse, normalizeError } from "@/lib/api/errors";
import type {
  BoardListPayload,
  BoardReportRequest,
  DatasetListPayload,
  HealthPayload,
  MonitorSummary,
  RefreshPayload,
  ReportJob,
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

async function fetchResponse(path: string, options: RequestOptions = {}): Promise<Response> {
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
    return response;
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

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await fetchResponse(path, options);
  return (await response.json()) as T;
}

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const utf8Match = header.match(/filename\*=UTF-8''([^;\s]+)/i);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1]);
    } catch {
      return fallback;
    }
  }
  const plainMatch = header.match(/filename="?([^";]+)"?/i);
  return plainMatch?.[1]?.trim() || fallback;
}

async function requestBlob(
  path: string,
  options: RequestOptions,
  fallbackFilename: string,
): Promise<{ blob: Blob; filename: string }> {
  const response = await fetchResponse(path, options);
  const blob = await response.blob();
  const filename = filenameFromDisposition(response.headers.get("content-disposition"), fallbackFilename);
  return { blob, filename };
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

/** Export a single board card as a self-contained HTML brief with an optional PNG chart snapshot. */
export function downloadCardHtml(
  cardId: string,
  image?: string | null,
): Promise<{ blob: Blob; filename: string }> {
  return requestBlob(
    `/boards/${encodeURIComponent(cardId)}/export`,
    {
      method: "POST",
      body: image ? { image } : {},
      timeoutMs: 30_000,
    },
    `bi-brief-${cardId}.html`,
  );
}

/** Submit a report synthesis job; returns a persisted job whose progress can be polled. */
export function createReportJob(payload: BoardReportRequest): Promise<ReportJob> {
  return request<ReportJob>("/boards/reports", {
    method: "POST",
    body: payload,
    timeoutMs: 15_000,
  });
}

export function getReportJob(reportId: string): Promise<ReportJob> {
  return request<ReportJob>(`/boards/reports/${encodeURIComponent(reportId)}`);
}

export function cancelReportJob(reportId: string): Promise<ReportJob> {
  return request<ReportJob>(`/boards/reports/${encodeURIComponent(reportId)}/cancel`, {
    method: "POST",
  });
}

/** Download the completed HTML report artifact. */
export function downloadReportArtifact(
  downloadUrl: string,
): Promise<{ blob: Blob; filename: string }> {
  const path = downloadUrl.startsWith(API_BASE)
    ? downloadUrl.slice(API_BASE.length)
    : downloadUrl;
  return requestBlob(path, { method: "GET", timeoutMs: 30_000 }, "bi-analysis-report.html");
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
