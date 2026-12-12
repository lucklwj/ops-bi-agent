"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquare, RefreshCw, SlidersHorizontal } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, PanelHeading } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatTurn } from "@/features/workbench/components/chat-turn";
import { Composer } from "@/features/workbench/components/composer";
import { DatasetPicker } from "@/features/workbench/components/dataset-picker";
import { DatasetSummary, ProfilePanel } from "@/features/workbench/components/dataset-summary";
import { QuestionChips } from "@/features/workbench/components/question-chips";
import { SqlDrawer } from "@/features/workbench/components/sql-drawer";
import {
  createSession,
  getDatasets,
  getSession,
  getSessionTurns,
  getTurn,
  pinTurn,
  sendFeedback,
  uploadCsv,
} from "@/lib/api/client";
import { isAppError, normalizeError } from "@/lib/api/errors";
import type { ChartPayload, Dataset, LlmMode, SessionPayload } from "@/lib/api/types";
import { streamChat } from "@/lib/stream/chat";
import {
  applyChart,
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

async function loadDatasetsData() {
  return getDatasets();
}

export default function WorkbenchPage() {
  const router = useRouter();
  const search = useSearchParams();
  const sessionId = search.get("session");

  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [mode, setMode] = useState<LlmMode | null>(null);
  const [datasetsLoading, setDatasetsLoading] = useState(true);
  const [datasetsError, setDatasetsError] = useState("");

  const [session, setSession] = useState<SessionPayload | null>(null);
  const [sessionState, setSessionState] = useState<SessionState>("idle");
  const [sessionError, setSessionError] = useState("");
  const [turns, setTurns] = useState<UiTurn[]>([]);

  const [busy, setBusy] = useState(false);
  const [input, setInput] = useState("");
  const [drawer, setDrawer] = useState<{ payload: ChartPayload; stepId?: string } | null>(null);
  const [infoOpen, setInfoOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [uploading, setUploading] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadDatasets = useCallback(async () => {
    setDatasetsLoading(true);
    setDatasetsError("");
    try {
      const payload = await loadDatasetsData();
      setDatasets(payload.datasets);
      setMode(payload.mode);
    } catch (error) {
      setDatasetsError(normalizeError(error).userMessage);
    } finally {
      setDatasetsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDatasets();
  }, [loadDatasets]);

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
        setMode(payload.mode);
        setTurns(list.turns.map(fromSummary));
        setSessionState("ready");
        const lastChart = [...list.turns].reverse().find((item) => item.has_chart);
        if (lastChart) {
          try {
            const detail = await getTurn(lastChart.turn_id);
            if (!cancelled) {
              setTurns((current) =>
                current.map((turn) => (turn.id === lastChart.turn_id ? fromDetail(detail) : turn)),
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

  async function handleUpload(file: File) {
    setUploading(true);
    try {
      const uploaded = await uploadCsv(file);
      const payload = await createSession(uploaded.upload_id);
      router.replace(`/workbench?session=${payload.session_id}`);
      setToast(`已解析 ${uploaded.dataset.rows.toLocaleString("zh-CN")} 行，字段概览已就绪`);
    } catch (error) {
      setToast(`上传失败：${normalizeError(error).userMessage}`);
    } finally {
      setUploading(false);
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
    }
  }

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
      await sendFeedback(turn.chart.turn_id, value);
      setToast(value === "up" ? "已记录：结论准确" : "已记录：将用于口径复盘");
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
          mode={mode}
          loading={false}
          error={datasetsError}
          busy={uploading}
          onRetry={() => void loadDatasets()}
          onSelect={(dataset) => void startDataset(dataset)}
          onUpload={(file) => void handleUpload(file)}
        />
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
    <div className="grid items-start gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
      <aside className="hidden space-y-4 lg:sticky lg:top-[78px] lg:block" aria-label="数据集与推荐问题">
        <Card>
          <PanelHeading
            aside={
              <Button variant="ghost" onClick={switchDataset} className="px-2 text-[11.5px]">
                <RefreshCw aria-hidden className="h-3 w-3" />
                切换
              </Button>
            }
          >
            当前数据集
          </PanelHeading>
          <div className="px-4 pb-4">
            <DatasetSummary dataset={dataset} />
          </div>
        </Card>

        <Card>
          <PanelHeading>试试这样问</PanelHeading>
          <QuestionChips questions={dataset.questions} disabled={busy} onAsk={(question) => void ask(question.text, question.spec)} />
        </Card>

        <Card>
          <PanelHeading aside={<Badge>{dataset.columns.length} 列</Badge>}>字段概览</PanelHeading>
          <ProfilePanel dataset={dataset} />
        </Card>
      </aside>

      <section className="flex min-w-0 flex-col gap-3.5" aria-label="对话分析区">
        <div className="flex items-center gap-2 rounded-xl border border-line bg-surface px-3 py-2 lg:hidden">
          <div className="min-w-0 flex-1">
            <p className="truncate text-[13px] font-semibold">{dataset.name}</p>
            <p className="text-[11px] text-faint">
              {dataset.rows.toLocaleString("zh-CN")} 行 · 截至 {dataset.anchor ?? "—"}
            </p>
          </div>
          <Button onClick={() => setInfoOpen(true)} aria-label="打开数据集信息与推荐问题">
            <SlidersHorizontal aria-hidden className="h-3.5 w-3.5" />
            数据集与问题
          </Button>
        </div>
        {turns.length === 0 ? (
          <Card>
            <EmptyState
              icon={<MessageSquare aria-hidden className="h-5 w-5" />}
              title={`数据已就绪：${dataset.rows.toLocaleString("zh-CN")} 行`}
              description={
                <>
                  点左侧推荐问题冷启动，或直接用日常话提问，例如「
                  {dataset.questions[0]?.text ?? "各维度对比"}」。
                </>
              }
            />
          </Card>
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
            onLoad={(item) => void loadHistory(item)}
          />
        ))}

        <div ref={bottomRef} />

        <Composer
          value={input}
          busy={busy}
          disabled={uploading}
          onChange={setInput}
          onSubmit={() => void ask(input)}
          onStop={() => abortRef.current?.abort()}
        />

        <p className="pl-1 text-[11.5px] text-faint">
          Enter 发送 · Shift+Enter 换行 · 数据截至 {dataset.anchor ?? "—"}（相对时间以此为锚点）
        </p>
      </section>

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
            <ProfilePanel dataset={dataset} />
          </section>
        </div>
      </Dialog>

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
