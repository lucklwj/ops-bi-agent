import { AppError, errorFromResponse, normalizeError } from "@/lib/api/errors";
import { safeNextPath } from "@/lib/auth";
import type {
  AuthUser,
  BoardListPayload,
  BoardReportRequest,
  ConfirmProjectRelationsPayload,
  DatasetListPayload,
  DatasetUpdate,
  UpdateTargets,
  ExampleListPayload,
  HealthPayload,
  InspectionPayload,
  MonitorSummary,
  PlannerNoteListPayload,
  PresignPayload,
  ProjectFile,
  RefreshPayload,
  RelationPreviewPayload,
  RelationSuggestion,
  RelationSuggestionList,
  ReportImagePresignPayload,
  ReportJob,
  SemanticsPayload,
  SemanticsCustomMetric,
  SemanticsTerm,
  SessionPayload,
  SessionListPayload,
  SessionPinPayload,
  SessionTurnsPayload,
  TurnDetail,
  UploadJobPayload,
  UploadPayload,
  UploadProject,
  UploadProjectList,
} from "@/lib/api/types";

export const API_BASE = "/api";
const DEFAULT_TIMEOUT_MS = 30_000;
export const TOS_UPLOAD_TIMEOUT_MS = 120_000;

export async function putToPresigned(
  url: string,
  body: Blob | File,
  headers: Record<string, string>,
  timeoutMs = TOS_UPLOAD_TIMEOUT_MS,
): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(url, {
      method: "PUT",
      headers,
      body,
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new AppError({
        code: "UPLOAD_FAILED",
        message: `TOS upload failed: ${response.status}`,
        userMessage: "文件上传失败，请检查网络后重试",
        retryable: true,
        status: response.status,
      });
    }
  } catch (error) {
    if (controller.signal.aborted) {
      throw new AppError({
        code: "UPLOAD_TIMEOUT",
        message: "TOS upload timed out",
        userMessage: "文件上传超时，请检查网络后重试",
        retryable: true,
      });
    }
    throw normalizeError(error);
  } finally {
    clearTimeout(timer);
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "DELETE" | "PATCH";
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
      credentials: "same-origin",
      signal: controller.signal,
    });
    if (!response.ok) {
      if (
        response.status === 401 &&
        typeof window !== "undefined" &&
        window.location.pathname !== "/login" &&
        !path.startsWith("/auth/login") &&
        !path.startsWith("/auth/logout")
      ) {
        const next = safeNextPath(`${window.location.pathname}${window.location.search}`);
        window.location.replace(`/login?next=${encodeURIComponent(next ?? "/workbench")}`);
      }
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

export function login(code: string): Promise<AuthUser> {
  return request<AuthUser>("/auth/login", { method: "POST", body: { code } });
}

export function getMe(): Promise<AuthUser> {
  return request<AuthUser>("/auth/me");
}

export function logout(): Promise<{ status: string }> {
  return request<{ status: string }>("/auth/logout", { method: "POST" });
}

export function getDatasets(options?: {
  uploadLimit?: number;
  uploadOffset?: number;
}): Promise<DatasetListPayload> {
  const params = new URLSearchParams();
  if (options?.uploadLimit !== undefined) params.set("upload_limit", String(options.uploadLimit));
  if (options?.uploadOffset !== undefined) params.set("upload_offset", String(options.uploadOffset));
  const query = params.toString();
  return request<DatasetListPayload>(`/datasets${query ? `?${query}` : ""}`);
}

/** Hard-delete an uploaded dataset (single-table upload or confirmed project). */
export function deleteDataset(datasetId: string): Promise<{ status: string }> {
  return request<{ status: string }>(`/datasets/${encodeURIComponent(datasetId)}`, {
    method: "DELETE",
  });
}

export function listSessions(limit = 30): Promise<SessionListPayload> {
  return request<SessionListPayload>(`/sessions?limit=${limit}`);
}

export function setSessionPinned(sessionId: string, pinned: boolean): Promise<SessionPinPayload> {
  return request<SessionPinPayload>(`/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    body: { pinned },
  });
}

export function deleteSession(sessionId: string): Promise<{ status: string }> {
  return request<{ status: string }>(`/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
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
  const health = await getHealth();
  if (health.upload_mode === "presigned") {
    const presigned = await request<PresignPayload>("/uploads/presign", {
      method: "POST",
      body: { filename: file.name, size: file.size, content_type: file.type || "application/octet-stream" },
    });
    await putToPresigned(presigned.url, file, presigned.headers);
    await request<UploadJobPayload>(`/uploads/${encodeURIComponent(presigned.upload_id)}/complete`, {
      method: "POST",
    });
    for (let attempt = 0; attempt < 120; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      const job = await request<UploadJobPayload>(
        `/uploads/${encodeURIComponent(presigned.upload_id)}`,
      );
      if (job.status === "ok" && job.dataset) {
        return { upload_id: job.dataset.id, dataset: job.dataset };
      }
      if (job.status === "error") {
        throw new AppError({
          code: "UPLOAD_FAILED",
          message: job.error ?? "upload failed",
          userMessage: job.error ?? "文件解析失败",
          retryable: false,
        });
      }
    }
    throw new AppError({
      code: "UPLOAD_TIMEOUT",
      message: "upload timed out",
      userMessage: "文件处理超时，请稍后在看板/数据页重试",
      retryable: true,
    });
  }
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`${API_BASE}/uploads`, {
    method: "POST",
    body: form,
    credentials: "same-origin",
  });
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as UploadPayload;
}

async function uploadProjectFile(target: ProjectFile, file: File): Promise<void> {
  if (!target.upload_url) {
    throw new AppError({
      code: "UPLOAD_TARGET_MISSING",
      message: "upload target missing",
      userMessage: "上传目标缺失，请重新创建项目",
    });
  }
  if (target.direct) {
    const form = new FormData();
    form.append("file", file, file.name);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TOS_UPLOAD_TIMEOUT_MS);
    try {
      const response = await fetch(target.upload_url as string, {
        method: "POST",
        body: form,
        credentials: "same-origin",
        signal: controller.signal,
      });
      if (!response.ok) throw await errorFromResponse(response);
    } finally {
      clearTimeout(timer);
    }
    return;
  }
  await putToPresigned(
    target.upload_url,
    file,
    target.headers ?? { "Content-Type": "application/octet-stream" },
  );
}

/**
 * Multi-file project: create, upload every file to its target, complete, then
 * poll until parsing finishes. The project is not queryable until the user
 * explicitly confirms its relationships.
 */
export async function uploadProjectFiles(name: string, files: File[]): Promise<UploadProject> {
  const created = await request<UploadProject>("/upload-projects", {
    method: "POST",
    body: {
      name,
      files: files.map((file) => ({ filename: file.name, size: file.size })),
    },
  });
  if (created.files.length !== files.length) {
    throw new AppError({
      code: "PROJECT_FILES_MISMATCH",
      message: "project file targets mismatch",
      userMessage: "上传目标数量不一致，请重试",
    });
  }
  for (let index = 0; index < files.length; index += 1) {
    await uploadProjectFile(created.files[index], files[index]);
  }
  await request<UploadProject>(`/upload-projects/${encodeURIComponent(created.project_id)}/complete`, {
    method: "POST",
  });
  for (let attempt = 0; attempt < 240; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const project = await getUploadProject(created.project_id);
    if (project.status === "ok") return project;
    if (project.status === "error") {
      throw new AppError({
        code: "PROJECT_FAILED",
        message: project.error ?? "project upload failed",
        userMessage: project.error ?? "项目文件解析失败",
        retryable: false,
      });
    }
  }
  throw new AppError({
    code: "PROJECT_TIMEOUT",
    message: "project upload timed out",
    userMessage: "项目解析超时，请稍后重试",
    retryable: true,
  });
}

export function getUploadProject(projectId: string): Promise<UploadProject> {
  return request<UploadProject>(`/upload-projects/${encodeURIComponent(projectId)}`);
}

export function getProjectRelations(
  projectId: string,
  primary?: string,
): Promise<RelationSuggestionList> {
  const query = primary ? `?primary=${encodeURIComponent(primary)}` : "";
  return request<RelationSuggestionList>(
    `/upload-projects/${encodeURIComponent(projectId)}/relations${query}`,
  );
}

export function confirmProjectRelations(
  projectId: string,
  payload: ConfirmProjectRelationsPayload,
): Promise<UploadProject> {
  return request<UploadProject>(`/upload-projects/${encodeURIComponent(projectId)}/relations`, {
    method: "POST",
    body: payload,
  });
}

export function previewProjectRelation(
  projectId: string,
  payload: RelationPreviewPayload,
): Promise<RelationSuggestion> {
  return request<RelationSuggestion>(
    `/upload-projects/${encodeURIComponent(projectId)}/relations/preview`,
    { method: "POST", body: payload },
  );
}

export function listUnconfirmedProjects(): Promise<UploadProjectList> {
  return request<UploadProjectList>("/upload-projects?scope=unconfirmed");
}

export function deleteUploadProject(projectId: string): Promise<{ status: string }> {
  return request<{ status: string }>(`/upload-projects/${encodeURIComponent(projectId)}`, {
    method: "DELETE",
  });
}

export function getUpdateTargets(datasetId: string): Promise<UpdateTargets> {
  return request<UpdateTargets>(`/datasets/${encodeURIComponent(datasetId)}/update-targets`);
}

async function uploadUpdateFile(
  target: DatasetUpdate["files"][number],
  file: File,
): Promise<void> {
  if (!target.upload_url) {
    throw new AppError({
      code: "UPLOAD_TARGET_MISSING",
      message: "update upload target missing",
      userMessage: "更新上传目标缺失，请重新创建更新任务",
    });
  }
  if (target.direct) {
    const form = new FormData();
    form.append("file", file, file.name);
    const response = await fetch(target.upload_url, {
      method: "POST",
      body: form,
      credentials: "same-origin",
    });
    if (!response.ok) throw await errorFromResponse(response);
    return;
  }
  await putToPresigned(
    target.upload_url,
    file,
    target.headers ?? { "Content-Type": "application/octet-stream" },
  );
}

export async function uploadDatasetUpdate(
  datasetId: string,
  files: Array<{
    file: File;
    target_table: string;
    mode: "overwrite" | "append" | "upsert";
    key_columns: string[];
  }>,
): Promise<DatasetUpdate> {
  const created = await request<DatasetUpdate>(`/datasets/${encodeURIComponent(datasetId)}/updates`, {
    method: "POST",
    body: {
      files: files.map((item) => ({
        filename: item.file.name,
        size: item.file.size,
        target_table: item.target_table,
        mode: item.mode,
        key_columns: item.key_columns,
      })),
    },
  });
  for (let index = 0; index < files.length; index += 1) {
    await uploadUpdateFile(created.files[index], files[index].file);
  }
  await request<DatasetUpdate>(
    `/datasets/${encodeURIComponent(datasetId)}/updates/${encodeURIComponent(created.update_id)}/complete`,
    { method: "POST" },
  );
  for (let attempt = 0; attempt < 240; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    const current = await request<DatasetUpdate>(
      `/datasets/${encodeURIComponent(datasetId)}/updates/${encodeURIComponent(created.update_id)}`,
    );
    if (current.status === "ok") return current;
    if (current.status === "error") {
      const raw = (current.error ?? "").trim();
      throw new AppError({
        code: "DATASET_UPDATE_FAILED",
        message: raw || "dataset update failed",
        userMessage: raw.replace(/^\[[A-Z0-9_]+\]\s*/, "") || "数据更新失败",
        retryable: false,
      });
    }
  }
  throw new AppError({
    code: "DATASET_UPDATE_TIMEOUT",
    message: "dataset update timed out",
    userMessage: "数据更新超时，请稍后刷新数据集状态",
    retryable: true,
  });
}

export function downloadTurnExport(
  turnId: string,
  format: "csv" | "xlsx",
  stepId?: string,
): Promise<{ blob: Blob; filename: string }> {
  const query = `format=${format}${stepId ? `&step_id=${encodeURIComponent(stepId)}` : ""}`;
  return requestBlob(
    `/turns/${encodeURIComponent(turnId)}/export?${query}`,
    { method: "GET", timeoutMs: 120_000 },
    `query-${turnId}.${format}`,
  );
}

export function downloadCardExport(
  cardId: string,
  format: "csv" | "xlsx",
): Promise<{ blob: Blob; filename: string }> {
  return requestBlob(
    `/boards/${encodeURIComponent(cardId)}/export?format=${format}`,
    { method: "GET", timeoutMs: 120_000 },
    `card-${cardId}.${format}`,
  );
}

export function refreshAllCards(cardIds: string[]): Promise<{
  cards: RefreshPayload[];
  failures: Array<{ card_id: string; error: string }>;
}> {
  return request("/boards/refresh-all", { method: "POST", body: { card_ids: cardIds } });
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

/** Get direct TOS PUT targets for report chart images. */
export function presignReportImages(cardIds: string[]): Promise<ReportImagePresignPayload> {
  return request<ReportImagePresignPayload>("/boards/reports/images/presign", {
    method: "POST",
    body: { card_ids: cardIds },
  });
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

export function sendFeedback(
  turnId: string,
  value: "up" | "down",
  note?: string,
): Promise<{ status: string; example_status?: string | null; note_status?: string | null }> {
  return request<{ status: string; example_status?: string | null; note_status?: string | null }>(
    `/turns/${encodeURIComponent(turnId)}/feedback`,
    {
      method: "POST",
      body: { value, ...(note ? { note } : {}) },
    },
  );
}

export function getSemantics(datasetId: string): Promise<SemanticsPayload> {
  return request<SemanticsPayload>(`/datasets/${encodeURIComponent(datasetId)}/semantics`);
}

export function createTerm(
  datasetId: string,
  payload: { term: string; definition: string; metric_id?: string | null },
): Promise<SemanticsTerm> {
  return request<SemanticsTerm>(`/datasets/${encodeURIComponent(datasetId)}/terms`, {
    method: "POST",
    body: payload,
  });
}

export function deleteTerm(datasetId: string, termId: string): Promise<{ status: string }> {
  return request<{ status: string }>(
    `/datasets/${encodeURIComponent(datasetId)}/terms/${encodeURIComponent(termId)}`,
    { method: "DELETE" },
  );
}

export function createCustomMetric(
  datasetId: string,
  payload: {
    name: string;
    formula: Record<string, unknown>;
    format?: string;
    default_chart?: string;
    caveats?: string[];
    synonyms?: string[];
  },
): Promise<SemanticsCustomMetric> {
  return request<SemanticsCustomMetric>(
    `/datasets/${encodeURIComponent(datasetId)}/custom-metrics`,
    { method: "POST", body: payload },
  );
}

export function deleteCustomMetric(
  datasetId: string,
  metricId: string,
): Promise<{ status: string }> {
  return request<{ status: string }>(
    `/datasets/${encodeURIComponent(datasetId)}/custom-metrics/${encodeURIComponent(metricId)}`,
    { method: "DELETE" },
  );
}

export function listExamples(params: {
  datasetId?: string;
  status?: string;
} = {}): Promise<ExampleListPayload> {
  const query = new URLSearchParams();
  if (params.datasetId) query.set("dataset_id", params.datasetId);
  if (params.status) query.set("status", params.status);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return request<ExampleListPayload>(`/examples${suffix}`);
}

export function approveExample(exampleId: string): Promise<unknown> {
  return request<unknown>(`/examples/${encodeURIComponent(exampleId)}/approve`, {
    method: "POST",
  });
}

export function rejectExample(exampleId: string): Promise<unknown> {
  return request<unknown>(`/examples/${encodeURIComponent(exampleId)}/reject`, {
    method: "POST",
  });
}

export function listPlannerNotes(params: {
  datasetId?: string;
  status?: string;
} = {}): Promise<PlannerNoteListPayload> {
  const query = new URLSearchParams();
  if (params.datasetId) query.set("dataset_id", params.datasetId);
  if (params.status) query.set("status", params.status);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return request<PlannerNoteListPayload>(`/planner-notes${suffix}`);
}

export function updatePlannerNote(noteId: string, note: string): Promise<unknown> {
  return request<unknown>(`/planner-notes/${encodeURIComponent(noteId)}`, {
    method: "PATCH",
    body: { note },
  });
}

export function approvePlannerNote(noteId: string): Promise<unknown> {
  return request<unknown>(`/planner-notes/${encodeURIComponent(noteId)}/approve`, {
    method: "POST",
  });
}

export function rejectPlannerNote(noteId: string): Promise<unknown> {
  return request<unknown>(`/planner-notes/${encodeURIComponent(noteId)}/reject`, {
    method: "POST",
  });
}

export function getInspection(datasetId: string): Promise<InspectionPayload> {
  return request<InspectionPayload>(`/datasets/${encodeURIComponent(datasetId)}/inspection`);
}

export function refreshInspection(datasetId: string): Promise<InspectionPayload> {
  return request<InspectionPayload>(
    `/datasets/${encodeURIComponent(datasetId)}/inspection/refresh`,
    { method: "POST" },
  );
}

export function getMonitor(days = 7): Promise<MonitorSummary> {
  return request<MonitorSummary>(`/monitor/summary?days=${days}`);
}
