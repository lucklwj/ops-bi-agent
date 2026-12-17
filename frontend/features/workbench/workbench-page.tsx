"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquare, RefreshCw, SlidersHorizontal } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatTurn } from "@/features/workbench/components/chat-turn";
import { Composer } from "@/features/workbench/components/composer";
import { DatasetPicker } from "@/features/workbench/components/dataset-picker";
import { DatasetSummary, ProfilePanel } from "@/features/workbench/components/dataset-summary";
import { DatasetUpdateDialog } from "@/features/workbench/components/dataset-update-dialog";
import { ExamplesDialog } from "@/features/workbench/components/examples-dialog";
import { InspectionPanel } from "@/features/workbench/components/inspection-panel";
import { PendingProjects } from "@/features/workbench/components/pending-projects";
import { ProjectRelationsDialog } from "@/features/workbench/components/project-relations-dialog";
import { QuestionChips } from "@/features/workbench/components/question-chips";
import { SemanticsDialog } from "@/features/workbench/components/semantics-dialog";
import { SqlDrawer } from "@/features/workbench/components/sql-drawer";
import {
  createSession,
  deleteDataset,
  deleteUploadProject,
  getDatasets,
  getSession,
  getSessionTurns,
  getTurn,
  getUploadProject,
  listUnconfirmedProjects,
  pinTurn,
  sendFeedback,
  uploadCsv,
  uploadProjectFiles,
} from "@/lib/api/client";
import { isAppError, normalizeError } from "@/lib/api/errors";
import type {
  ChartPayload,
  Dataset,
  DatasetUpdate,
  SessionPayload,
  UploadProject,
  UploadProjectSummary,
} from "@/lib/api/types";
import { notifySessionsChanged } from "@/lib/sessions";
import { streamChat } from "@/lib/stream/chat";
import {
  applyChart,
  applyClarify,
  applyDone,
  applyError,
  applyInsight,
  applyNotice,
  applyStage,
  fromDetail,
  fromSummary,
  markCancelled,
  TERMINAL,
  type UiTurn,
} from "@/lib/state/turn-machine";

type SessionState = "idle" | "loading" | "ready" | "missing" | "failed";

const UPLOAD_PAGE_SIZE = 24;
const pendingAskKey = (sessionId: string) => `bi:pending-ask:${sessionId}`;

async function loadDatasetsData(uploadOffset = 0) {
  return getDatasets({ uploadLimit: UPLOAD_PAGE_SIZE, uploadOffset });
}

export default function WorkbenchPage() {
  const router = useRouter();
  const search = useSearchParams();
  const sessionId = search.get("session");

  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [datasetsLoading, setDatasetsLoading] = useState(true);
  const [homeBusy, setHomeBusy] = useState(false);
  const [datasetsError, setDatasetsError] = useState("");
  const [uploadsTotal, setUploadsTotal] = useState(0);
  const [uploadsHasMore, setUploadsHasMore] = useState(false);
  const [uploadsLoading, setUploadsLoading] = useState(false);
  const [uploadsOffset, setUploadsOffset] = useState(0);

  const [session, setSession] = useState<SessionPayload | null>(null);
  const [sessionState, setSessionState] = useState<SessionState>("idle");
  const [sessionError, setSessionError] = useState("");
  const [turns, setTurns] = useState<UiTurn[]>([]);

  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [drawer, setDrawer] = useState<{ payload: ChartPayload; stepId?: string } | null>(null);
  const [infoOpen, setInfoOpen] = useState(false);
  const [semanticsOpen, setSemanticsOpen] = useState(false);
  const [examplesOpen, setExamplesOpen] = useState(false);
  const [highlightField, setHighlightField] = useState("");
  const [toast, setToast] = useState("");
  const [uploading, setUploading] = useState(false);
  const [project, setProject] = useState<UploadProject | null>(null);
  const [updateDataset, setUpdateDataset] = useState<Dataset | null>(null);
  const [projectDialogOpen, setProjectDialogOpen] = useState(false);
  const [pendingProjects, setPendingProjects] = useState<UploadProjectSummary[]>([]);
  const [pendingBusyId, setPendingBusyId] = useState<string | null>(null);
  const [discardTarget, setDiscardTarget] = useState<UploadProjectSummary | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<Dataset | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadDatasets = useCallback(async () => {
    setDatasetsLoading(true);
    setDatasetsError("");
    try {
      const payload = await loadDatasetsData(0);
      setDatasets(payload.datasets);
      setUploadsTotal(payload.uploads_total);
      setUploadsHasMore(payload.uploads_has_more);
      setUploadsOffset(payload.uploads_offset + payload.uploads_limit);
    } catch (error) {
      setDatasetsError(normalizeError(error).userMessage);
    } finally {
      setDatasetsLoading(false);
    }
  }, []);

  const loadMoreUploads = useCallback(async () => {
    if (uploadsLoading || !uploadsHasMore) return;
    setUploadsLoading(true);
    setDatasetsError("");
    try {
      const payload = await loadDatasetsData(uploadsOffset);
      setDatasets((current) => [...current, ...payload.datasets.filter((item) => item.id.startsWith("up_"))]);
      setUploadsTotal(payload.uploads_total);
      setUploadsHasMore(payload.uploads_has_more);
      setUploadsOffset(payload.uploads_offset + payload.uploads_limit);
    } catch (error) {
      setDatasetsError(normalizeError(error).userMessage);
    } finally {
      setUploadsLoading(false);
    }
  }, [uploadsHasMore, uploadsLoading, uploadsOffset]);

  const loadPendingProjects = useCallback(async () => {
    try {
      const payload = await listUnconfirmedProjects();
      setPendingProjects(payload.projects);
    } catch {
      // Pending-project recovery is an affordance; dataset loading must not fail with it.
    }
  }, []);

  useEffect(() => {
    void loadDatasets();
    void loadPendingProjects();
  }, [loadDatasets, loadPendingProjects]);

  // Reload the conversation from the URL so a refresh never loses it.
  useEffect(() => {
    // Switching sessions must stop the old stream; otherwise its busy flag and
    // events leak into the new conversation.
    abortRef.current?.abort();
    abortRef.current = null;
    setBusy(false);
    setInput("");
    if (!sessionId) {
      setSession(null);
      setSessionState("idle");
      setTurns([]);
      return;
    }
    let cancelled = false;
    setSessionState("loading");
    setSessionError("");
    (async () => {
      try {
        const [payload, list] = await Promise.all([
          getSession(sessionId),
          getSessionTurns(sessionId),
        ]);
        if (cancelled) return;
        setSession(payload);
        setTurns(list.turns.map(fromSummary));
        setSessionState("ready");
        const lastChart = [...list.turns].reverse().find((item) => item.has_chart);
        const lastClarify = [...list.turns]
          .reverse()
          .find((item) => item.status === "needs_clarification");
        for (const target of [lastChart, lastClarify]) {
          if (!target) continue;
          try {
            const detail = await getTurn(target.turn_id);
            if (!cancelled) {
              setTurns((current) =>
                current.map((turn) => (turn.id === target.turn_id ? fromDetail(detail) : turn)),
              );
            }
          } catch {
            // History stays visible even if one detail failed to load.
          }
        }
      } catch (error) {
        if (cancelled) return;
        if (isAppError(error) && error.status === 404) {
          setSessionState("missing");
        } else {
          setSessionState("failed");
          setSessionError(normalizeError(error).userMessage);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2400);
    return () => clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  function updateTurn(id: string, update: (turn: UiTurn) => UiTurn) {
    setTurns((current) => current.map((turn) => (turn.id === id ? update(turn) : turn)));
  }

  async function startDataset(dataset: Dataset) {
    try {
      const payload = await createSession(dataset.id);
      router.replace(`/workbench?session=${payload.session_id}`);
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    }
  }

  async function startFromHome(dataset: Dataset, question: string) {
    const text = question.trim();
    if (!text || homeBusy) return;
    setHomeBusy(true);
    try {
      const payload = await createSession(dataset.id);
      try {
        window.sessionStorage.setItem(pendingAskKey(payload.session_id), text);
      } catch {
        // sessionStorage can be blocked; the user still lands in a usable
        // session without the one-shot question.
      }
      notifySessionsChanged();
      router.replace(`/workbench?session=${payload.session_id}`);
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    } finally {
      setHomeBusy(false);
    }
  }

  async function handleUploadFiles(files: File[]) {
    if (!files.length) return;
    setUploading(true);
    try {
      if (files.length === 1) {
        const uploaded = await uploadCsv(files[0]);
        const payload = await createSession(uploaded.upload_id);
        router.replace(`/workbench?session=${payload.session_id}`);
        setToast(`已解析 ${uploaded.dataset.rows.toLocaleString("zh-CN")} 行，字段概览已就绪`);
        return;
      }
      const uploadedProject = await uploadProjectFiles(files[0].name, files);
      setProject(uploadedProject);
      setProjectDialogOpen(true);
      setToast("文件已解析，请确认表关联后开始分析");
      void loadPendingProjects();
    } catch (error) {
      setToast(`上传失败：${normalizeError(error).userMessage}`);
    } finally {
      setUploading(false);
    }
  }

  async function startProject(projectId: string) {
    try {
      const payload = await createSession(projectId);
      setProject(null);
      setProjectDialogOpen(false);
      router.replace(`/workbench?session=${payload.session_id}`);
      setToast("关联视图已就绪，开始分析");
      void loadPendingProjects();
    } catch (error) {
      setToast(`创建会话失败：${normalizeError(error).userMessage}`);
    }
  }

  function onDatasetUpdated(update: DatasetUpdate) {
    setToast(`数据已更新到 v${update.data_version ?? "?"}；看板卡片可在看板页一键刷新`);
    void loadDatasets();
    if (sessionId) void reloadSession();
  }

  async function resumeProject(projectId: string) {
    setPendingBusyId(projectId);
    try {
      const loaded = await getUploadProject(projectId);
      if (loaded.status !== "ok") {
        setToast("项目尚未解析完成，请稍后再试");
        return;
      }
      setProject(loaded);
      setProjectDialogOpen(true);
    } catch (error) {
      setToast(`恢复项目失败：${normalizeError(error).userMessage}`);
      void loadPendingProjects();
    } finally {
      setPendingBusyId(null);
    }
  }

  async function confirmDiscardProject() {
    if (!discardTarget) return;
    const projectId = discardTarget.project_id;
    setPendingBusyId(projectId);
    try {
      await deleteUploadProject(projectId);
      if (project?.project_id === projectId) {
        setProject(null);
        setProjectDialogOpen(false);
      }
      setDiscardTarget(null);
      setToast("已清理待确认项目");
      void loadPendingProjects();
    } catch (error) {
      setToast(`清理失败：${normalizeError(error).userMessage}`);
    } finally {
      setPendingBusyId(null);
    }
  }

  async function confirmDeleteDataset() {
    if (!deleteTarget || deleteBusy) return;
    const target = deleteTarget;
    setDeleteBusy(true);
    try {
      await deleteDataset(target.id);
      setDeleteTarget(null);
      setToast(`已删除数据集「${target.name}」`);
      notifySessionsChanged();
      void loadDatasets();
    } catch (error) {
      setToast(`删除失败：${normalizeError(error).userMessage}`);
    } finally {
      setDeleteBusy(false);
    }
  }

  async function ask(text: string, spec?: Record<string, unknown>) {
    if (!session || busy) return;
    const question = text.trim();
    if (!question) return;
    const id = `local-${Date.now()}`;
    setInput("");
    setBusy(true);
    setTurns((current) => [...current, { id, question, status: "submitting", stages: [] }]);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamChat(
        session.session_id,
        question,
        spec ?? null,
        {
          onStage: (stage) => updateTurn(id, (turn) => applyStage(turn, stage)),
          onChart: (chart) => updateTurn(id, (turn) => applyChart(turn, chart)),
          onInsight: (insight) => updateTurn(id, (turn) => applyInsight(turn, insight)),
          onClarify: (clarification) => updateTurn(id, (turn) => applyClarify(turn, clarification)),
          onNotice: (notice) => updateTurn(id, (turn) => applyNotice(turn, notice)),
          onError: (error) => updateTurn(id, (turn) => applyError(turn, error)),
          onDone: (done) => updateTurn(id, (turn) => applyDone(turn, done)),
        },
        controller.signal,
      );
    } catch (error) {
      if (controller.signal.aborted) {
        updateTurn(id, markCancelled);
      } else {
        const appError = normalizeError(error);
        updateTurn(id, (turn) => applyError(turn, { code: appError.code, message: appError.userMessage }));
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
        setBusy(false);
      }
      updateTurn(id, (turn) =>
        TERMINAL.has(turn.status)
          ? turn
          : {
              ...turn,
              status: "interrupted",
              error: {
                code: "DISCONNECTED",
                message: "连接中断，任务可能仍在执行；刷新页面可以查看最新状态。",
              },
            },
      );
      notifySessionsChanged();
    }
  }

  useEffect(() => {
    if (!sessionId || sessionState !== "ready" || !session || busy) return;
    const key = pendingAskKey(sessionId);
    let pending: string;
    try {
      pending = window.sessionStorage.getItem(key) ?? "";
      if (pending) window.sessionStorage.removeItem(key);
    } catch {
      return;
    }
    if (pending) void ask(pending);
    // Ask is intentionally consumed once; sessionStorage is removed before use.
  }, [sessionId, sessionState, session, busy]);

  async function pin(turn: UiTurn, stepId?: string) {
    if (!turn.chart) return;
    const target = stepId ?? turn.chart.steps?.at(-1)?.step_id;
    try {
      await pinTurn(turn.chart.turn_id, turn.question, target);
      updateTurn(turn.id, (current) => ({
        ...current,
        pinned: true,
        pinnedSteps: target
          ? Array.from(new Set([...(current.pinnedSteps ?? []), target]))
          : current.pinnedSteps,
      }));
      setToast("已固定到分析看板");
    } catch (error) {
      setToast(`固定失败：${normalizeError(error).userMessage}`);
    }
  }

  async function feedback(turn: UiTurn, value: "up" | "down") {
    if (!turn.chart) return;
    try {
      const reason =
        value === "down"
          ? window.prompt("请填写不准确原因（可选，将进入易错提醒审核）") ?? ""
          : undefined;
      const result = await sendFeedback(turn.chart.turn_id, value, reason);
      setToast(
        value === "up"
          ? result.example_status
            ? "已记录：结论准确；已在示例库生成待审核示例"
            : "已记录：结论准确"
          : "已记录：将用于口径复盘",
      );
    } catch {
      setToast("反馈未保存");
    }
  }

  async function loadHistory(turn: UiTurn) {
    if (turn.id.startsWith("local-")) return;
    try {
      const detail = await getTurn(turn.id);
      updateTurn(turn.id, () => fromDetail(detail));
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    }
  }

  async function reloadSession() {
    if (!sessionId) return;
    try {
      setSession(await getSession(sessionId));
    } catch {
      setToast("口径已保存，刷新页面后生效");
    }
  }

  function switchDataset() {
    router.replace("/workbench");
  }

  if (datasetsLoading) {
    return (
      <div className="grid gap-4 md:grid-cols-3" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在加载数据集</span>
        {[0, 1, 2].map((index) => (
          <Card key={index} className="space-y-3 p-5">
            <Skeleton className="h-5 w-2/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-8 w-1/2" />
          </Card>
        ))}
      </div>
    );
  }

  if (!sessionId) {
    return (
      <>
        <DatasetPicker
          datasets={datasets}
          loading={false}
          error={datasetsError}
          busy={uploading || homeBusy}
          onRetry={() => void loadDatasets()}
          onSelect={(dataset) => void startDataset(dataset)}
          onAsk={(dataset, question) => void startFromHome(dataset, question)}
          onUpload={(files) => void handleUploadFiles(files)}
          onUpdate={(dataset) => setUpdateDataset(dataset)}
          onDelete={(dataset) => setDeleteTarget(dataset)}
          uploadsTotal={uploadsTotal}
          uploadsHasMore={uploadsHasMore}
          uploadsLoading={uploadsLoading}
          onLoadMore={() => void loadMoreUploads()}
          pending={
            <PendingProjects
              projects={pendingProjects}
              busyId={pendingBusyId}
              onResume={(projectId) => void resumeProject(projectId)}
              onDiscard={(target) => setDiscardTarget(target)}
            />
          }
        />
        <ProjectRelationsDialog
          open={projectDialogOpen}
          project={project}
          onClose={() => setProjectDialogOpen(false)}
          onConfirmed={(projectId) => void startProject(projectId)}
        />
        <DatasetUpdateDialog
          dataset={updateDataset}
          open={Boolean(updateDataset)}
          onClose={() => setUpdateDataset(null)}
          onUpdated={onDatasetUpdated}
        />
        <Dialog
          open={Boolean(deleteTarget)}
          onClose={() => {
            if (!deleteBusy) setDeleteTarget(null);
          }}
          title="删除数据集"
          footer={
            <>
              <Button onClick={() => setDeleteTarget(null)} disabled={deleteBusy}>
                取消
              </Button>
              <Button
                variant="danger"
                onClick={() => void confirmDeleteDataset()}
                disabled={deleteBusy}
              >
                {deleteBusy ? "正在删除…" : "确认删除"}
              </Button>
            </>
          }
        >
          <p className="text-[13px] leading-relaxed text-muted">
            将删除数据集「{deleteTarget?.name}」及其上传源文件，同时删除基于它创建的历史会话、看板卡片、术语和自定义指标，删除后不可恢复；已生成的 HTML 报告会保留。
          </p>
        </Dialog>
        <Dialog
          open={Boolean(discardTarget)}
          onClose={() => setDiscardTarget(null)}
          title="清理待确认项目"
          footer={
            <>
              <Button onClick={() => setDiscardTarget(null)}>取消</Button>
              <Button
                variant="danger"
                onClick={() => void confirmDiscardProject()}
                disabled={Boolean(pendingBusyId)}
              >
                确认清理
              </Button>
            </>
          }
        >
          <p className="text-[13px] text-muted">
            将删除项目「{discardTarget?.name || discardTarget?.project_id}」及其源文件和项目归档，删除后不可恢复。
          </p>
        </Dialog>
        <Toast message={toast} />
      </>
    );
  }

  if (sessionState === "loading") {
    return (
      <div className="space-y-3" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在恢复会话</span>
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (sessionState === "missing") {
    return (
      <EmptyState
        title="会话不存在或已过期"
        description="可能服务重启过，或链接不完整。重新选择数据集即可开始。"
        action={
          <Button variant="primary" onClick={switchDataset}>
            重新选择数据集
          </Button>
        }
      />
    );
  }

  if (sessionState === "failed" || !session) {
    return (
      <ErrorState
        title="会话加载失败"
        message={sessionError || "无法恢复会话"}
        onRetry={() => router.refresh()}
      />
    );
  }

  const dataset = session.dataset;

  return (
    <div className="mx-auto flex w-full max-w-[860px] flex-col gap-4">
      <header className="flex flex-wrap items-center gap-3 rounded-[14px] border border-line bg-surface/85 px-3.5 py-2.5 backdrop-blur">
        <div className="min-w-0 flex-1">
          <p className="truncate text-[13.5px] font-semibold text-ink">{dataset.name}</p>
          <p className="truncate text-[11px] text-faint">
            {dataset.subtitle ? `${dataset.subtitle} · ` : ""}
            {dataset.rows.toLocaleString("zh-CN")} 行 · 截至 {dataset.anchor ?? "—"}
          </p>
          {dataset.id.startsWith("up_") && dataset.columns.length ? (
            <p
              className="mt-0.5 truncate text-[11px] text-faint"
              title={dataset.columns.map((column) => column.label || column.name).join(" · ")}
            >
              字段：
              {dataset.columns
                .slice(-3)
                .map((column) => column.label || column.name)
                .join(" · ")}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {dataset.id.startsWith("up_") ? (
            <Button
              variant="ghost"
              onClick={() => setUpdateDataset(dataset)}
              aria-label={`更新数据：${dataset.name}`}
              className="min-h-9 px-2.5 text-[12px]"
            >
              更新数据
            </Button>
          ) : null}
          <Button
            variant="ghost"
            onClick={() => setInfoOpen(true)}
            aria-label="打开数据集信息与推荐问题"
            className="min-h-9 px-2.5 text-[12px]"
          >
            <SlidersHorizontal aria-hidden className="h-3.5 w-3.5" />
            数据集与推荐问题
          </Button>
          <Button
            variant="ghost"
            onClick={switchDataset}
            aria-label="切换数据集"
            className="min-h-9 px-2.5 text-[12px]"
          >
            <RefreshCw aria-hidden className="h-3.5 w-3.5" />
            切换
          </Button>
        </div>
      </header>

      {turns.length === 0 ? (
        <section className="rounded-[18px] border border-line bg-surface/70 px-5 py-10 text-center">
          <span className="mx-auto grid h-11 w-11 place-items-center rounded-[14px] bg-surface-muted text-muted">
            <MessageSquare aria-hidden className="h-5 w-5" />
          </span>
          <h1 className="mt-4 text-[20px] font-semibold tracking-[-0.03em] text-ink">
            数据已就绪：{dataset.rows.toLocaleString("zh-CN")} 行
          </h1>
          <p className="mx-auto mt-1.5 max-w-[540px] text-[13px] leading-relaxed text-muted">
            从下面的问题开始，或直接在下方用日常话提问。
          </p>
          <div className="mx-auto mt-5 max-w-[680px]">
            <QuestionChips
              questions={dataset.questions}
              disabled={busy}
              onAsk={(question) => void ask(question.text, question.spec)}
            />
          </div>
        </section>
      ) : null}

      {turns.map((turn) => (
        <ChatTurn
          key={turn.id}
          turn={turn}
          onAsk={(text) => void ask(text)}
          onOpenSql={(item) => item.chart && setDrawer({ payload: item.chart })}
          onOpenStep={(item, stepId) =>
            item.chart && setDrawer({ payload: item.chart, stepId })
          }
          onPin={(item, stepId) => void pin(item, stepId)}
          onFeedback={(item, value) => void feedback(item, value)}
          onClarify={(item, option) =>
            void ask(`${item.question}（口径：${option.label}）`, option.spec)
          }
          onLoad={(item) => void loadHistory(item)}
        />
      ))}

      {turns.length > 0 ? (
        <section
          aria-label="继续提问"
          className="rounded-[14px] border border-line bg-surface px-3 py-2.5"
        >
          <p className="mb-1.5 text-[11px] font-medium tracking-[0.06em] text-faint uppercase">
            试试这样问
          </p>
          <QuestionChips
            questions={dataset.questions}
            disabled={busy}
            onAsk={(question) => void ask(question.text, question.spec)}
          />
        </section>
      ) : null}

      <div ref={bottomRef} />

      <Composer
        value={input}
        busy={busy}
        disabled={uploading}
        onChange={setInput}
        onSubmit={() => void ask(input)}
        onStop={() => abortRef.current?.abort()}
      />

      <p className="pl-1 text-[11px] text-faint">
        Enter 发送 · Shift+Enter 换行 · 数据截至 {dataset.anchor ?? "—"}（相对时间以此为锚点）
      </p>

      {drawer ? (
        <SqlDrawer
          chart={drawer.payload}
          initialStepId={drawer.stepId}
          onClose={() => setDrawer(null)}
        />
      ) : null}

      <Dialog
        open={infoOpen}
        onClose={() => setInfoOpen(false)}
        title="数据集与推荐问题"
        footer={<Button onClick={() => setInfoOpen(false)}>关闭</Button>}
      >
        <div className="space-y-4">
          <DatasetSummary dataset={dataset} />
          <section>
            <h3 className="mb-1.5 text-[12px] font-semibold text-muted">推荐问题</h3>
            <QuestionChips
              questions={dataset.questions}
              disabled={busy}
              onAsk={(question) => {
                setInfoOpen(false);
                void ask(question.text, question.spec);
              }}
            />
          </section>
          <section>
            <h3 className="mb-1.5 text-[12px] font-semibold text-muted">字段概览</h3>
            <ProfilePanel dataset={dataset} highlightField={highlightField} />
          </section>
          <section>
            <h3 className="mb-2 text-[12px] font-semibold text-muted">数据体检</h3>
            <InspectionPanel
              datasetId={dataset.id}
              onAsk={(question, spec) => {
                setInfoOpen(false);
                void ask(question, spec);
              }}
              onShowProfile={(field) => {
                setHighlightField(field);
                setToast(`字段 ${field} 已在字段概览中高亮`);
              }}
            />
          </section>
          <div className="flex flex-wrap gap-2">
            <Button
              onClick={() => {
                setInfoOpen(false);
                setSemanticsOpen(true);
              }}
            >
              业务术语与口径
            </Button>
            <Button
              onClick={() => {
                setInfoOpen(false);
                setExamplesOpen(true);
              }}
            >
              示例库
            </Button>
            {dataset.id.startsWith("up_") ? (
              <Button
                onClick={() => {
                  setInfoOpen(false);
                  setUpdateDataset(dataset);
                }}
              >
                更新数据
              </Button>
            ) : null}
          </div>
        </div>
      </Dialog>

      <SemanticsDialog
        open={semanticsOpen}
        dataset={dataset}
        onClose={() => setSemanticsOpen(false)}
        onChanged={() => void reloadSession()}
      />
      <ExamplesDialog
        open={examplesOpen}
        datasetId={dataset.id}
        onClose={() => setExamplesOpen(false)}
      />
      <DatasetUpdateDialog
        dataset={updateDataset}
        open={Boolean(updateDataset)}
        onClose={() => setUpdateDataset(null)}
        onUpdated={onDatasetUpdated}
      />

      <Toast message={toast} />
    </div>
  );
}

function Toast({ message }: { message: string }) {
  if (!message) return null;
  return (
    <p
      role="status"
      className="fixed bottom-20 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-4 py-2 text-[12.5px] text-slate-100 shadow-lg md:bottom-8"
    >
      {message}
    </p>
  );
}
