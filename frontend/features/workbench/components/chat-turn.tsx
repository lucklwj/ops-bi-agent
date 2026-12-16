"use client";

import { useRef, useState } from "react";
import { AlertTriangle, Check, Download, Pin, ThumbsDown, ThumbsUp } from "lucide-react";
import type { ChartCapture } from "@/components/charts/echart";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ChartCard } from "@/features/workbench/components/chart-card";
import { InsightBlock } from "@/features/workbench/components/insight-block";
import { StageTimeline } from "@/features/workbench/components/stage-timeline";
import { downloadBrief, triggerBlobDownload } from "@/features/workbench/export";
import { downloadTurnExport } from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { ClarificationOption } from "@/lib/api/types";
import type { UiTurn } from "@/lib/state/turn-machine";

function chartAssumptions(turn: UiTurn): string[] {
  const raw = turn.chart?.spec?.assumptions;
  if (!Array.isArray(raw)) return [];
  const unique = new Set(
    raw.filter((item): item is string => typeof item === "string" && item.trim() !== ""),
  );
  return Array.from(unique).slice(0, 5);
}

export function ChatTurn({
  turn,
  onAsk,
  onOpenSql,
  onOpenStep,
  onPin,
  onFeedback,
  onClarify,
  onLoad,
}: {
  turn: UiTurn;
  onAsk: (text: string) => void;
  onOpenSql: (turn: UiTurn) => void;
  onOpenStep: (turn: UiTurn, stepId: string) => void;
  onPin: (turn: UiTurn, stepId?: string) => void;
  onFeedback: (turn: UiTurn, value: "up" | "down") => void;
  onClarify?: (turn: UiTurn, option: ClarificationOption) => void;
  onLoad?: (turn: UiTurn) => void;
}) {
  const waiting = turn.status === "submitting" && !turn.chart;
  const hasResult = Boolean(turn.chart);
  const assumptions = chartAssumptions(turn);
  const steps = turn.chart?.steps ?? [];
  const diagnostic = turn.chart?.diagnostic;
  const defaultStepId = steps.at(-1)?.step_id;
  const defaultPinned = defaultStepId
    ? Boolean(turn.pinnedSteps?.includes(defaultStepId))
    : Boolean(turn.pinned);
  const mainCaptureRef = useRef<ChartCapture | null>(null);
  const stepCaptureRefs = useRef<Record<string, ChartCapture | null>>({});
  const [exporting, setExporting] = useState<"csv" | "xlsx" | null>(null);
  const [exportError, setExportError] = useState("");

  async function handleFullExport(format: "csv" | "xlsx") {
    if (!turn.chart) return;
    setExporting(format);
    setExportError("");
    try {
      const { blob, filename } = await downloadTurnExport(turn.chart.turn_id, format);
      triggerBlobDownload(blob, filename);
    } catch (error) {
      setExportError(normalizeError(error).userMessage);
    } finally {
      setExporting(null);
    }
  }

  function handleDownloadBrief() {
    const stepImages: Record<string, string | null> = {};
    for (const step of steps) {
      stepImages[step.step_id] = stepCaptureRefs.current[step.step_id]?.() ?? null;
    }
    downloadBrief(turn, {
      main: mainCaptureRef.current?.() ?? null,
      steps: stepImages,
    });
  }

  return (
    <article className="flex flex-col gap-3" aria-label={`提问：${turn.question}`}>
      <p className="ml-auto max-w-[85%] rounded-[18px] rounded-br-[6px] border border-line bg-surface-muted px-4 py-2.5 text-[13.5px] text-ink">
        {turn.question}
      </p>

      <div className="overflow-hidden">
        {turn.stages.length ? <StageTimeline stages={turn.stages} /> : null}

        <div className="space-y-4 px-1 py-2 sm:px-3">
          {turn.status === "cancelled" ? (
            <p className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-[12.5px] text-muted">
              已停止等待。后端可能仍在执行；刷新页面可以看到最终状态。
            </p>
          ) : null}

          {turn.status === "interrupted" ? (
            <p className="flex items-start gap-2 rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-[12.5px] text-warning">
              <AlertTriangle aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
              上次分析被中断（刷新或网络断开）。可以重新提问，或先刷新查看最新状态。
            </p>
          ) : null}

          {turn.status === "running" ? (
            <p className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-[12.5px] text-muted">
              这条分析仍在后台执行，或来自另一个标签页；可以刷新状态查看最新结果。
            </p>
          ) : null}

          {turn.clarification ? (
            <div role="group" aria-label="口径确认" className="rounded-xl border border-line bg-surface-muted p-3">
              <p className="text-[13px] font-semibold">{turn.clarification.question}</p>
              <div className="mt-2 flex flex-col gap-2">
                {turn.clarification.options.map((option) => (
                  <button
                    key={option.label}
                    type="button"
                    disabled={!onClarify}
                    onClick={() => onClarify?.(turn, option)}
                    className="rounded-lg border border-line bg-white px-3 py-2 text-left transition-colors hover:border-primary hover:bg-primary-soft disabled:cursor-not-allowed disabled:opacity-60"
                  >
                    <span className="block text-[12.5px] font-semibold text-ink">{option.label}</span>
                    {option.description ? (
                      <span className="mt-0.5 block text-[11.5px] text-muted">{option.description}</span>
                    ) : null}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          {turn.status === "empty" && !turn.chart ? (
            <p className="rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-[12.5px] text-warning">
              当前条件下没有数据；可以放宽时间范围、去掉过滤条件或换个维度再看。
            </p>
          ) : null}

          {turn.error ? (
            <div role="alert" className="rounded-lg border border-danger-border bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
              <p className="font-semibold">{turn.error.message}</p>
              {turn.error.suggestions?.length ? (
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {turn.error.suggestions.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      onClick={() => onAsk(suggestion)}
                      className="rounded-full border border-danger-border bg-white px-2.5 py-0.5 text-[12px]"
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}

          {turn.notice && !turn.chart && turn.status !== "empty" ? (
            <p className="rounded-lg border border-warning-border bg-warning-soft px-3 py-2 text-[12.5px] text-warning">
              {turn.notice.text}
            </p>
          ) : null}

          {steps.length > 1 ? (
            <div className="space-y-3">
              {diagnostic ? (
                <p className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-[12px] text-muted">
                  自动下钻：{diagnostic.anomaly.period} 环比
                  {diagnostic.anomaly.pct === null
                    ? "下降"
                    : ` ${(diagnostic.anomaly.pct * 100).toFixed(1)}%`}
                  ，按「{diagnostic.dimension.label}」拆解贡献。
                </p>
              ) : null}
              {steps.map((step) => (
                <section key={step.step_id} className="rounded-xl border border-line bg-surface p-3">
                  <header className="mb-2 flex flex-wrap items-baseline gap-2">
                    <span className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11px] font-medium text-muted">
                      步骤 {step.index}
                    </span>
                    <h4 className="text-[13.5px] font-semibold">{step.title}</h4>
                    <Button
                      variant="ghost"
                      className="ml-auto px-2 text-[11.5px]"
                      disabled={turn.pinnedSteps?.includes(step.step_id)}
                      onClick={() => onPin(turn, step.step_id)}
                    >
                      <Pin aria-hidden className="h-3 w-3" />
                      {turn.pinnedSteps?.includes(step.step_id) ? "已固定" : "固定此步骤"}
                    </Button>
                    <p className="w-full text-[11.5px] text-muted">{step.purpose}</p>
                  </header>
                  <ChartCard
                    chart={step.chart}
                    columns={step.columns}
                    rows={step.rows}
                    onCaptureReady={(capture) => {
                      stepCaptureRefs.current[step.step_id] = capture;
                    }}
                  />
                </section>
              ))}
            </div>
          ) : turn.chart ? (
            <ChartCard
              chart={turn.chart.chart}
              columns={turn.chart.columns}
              rows={turn.chart.rows}
              onCaptureReady={(capture) => {
                mainCaptureRef.current = capture;
              }}
            />
          ) : null}

          {assumptions.length ? (
            <p className="text-[11.5px] leading-relaxed text-muted">
              口径说明：{assumptions.join("；")}
            </p>
          ) : null}

          {(turn.status === "succeeded" || turn.status === "running") && !turn.chart && onLoad ? (
            <Button onClick={() => onLoad(turn)}>
              {turn.status === "running" ? "刷新状态" : "加载历史结果"}
            </Button>
          ) : null}

          {waiting || (turn.status === "streaming" && !turn.chart) ? (
            <div className="space-y-2.5" aria-hidden>
              <Skeleton className="h-4 w-1/2" />
              <Skeleton className="h-56 w-full" />
            </div>
          ) : null}

          {turn.insight ? (
            <InsightBlock
              insight={turn.insight}
              onAsk={onAsk}
              onOpenStep={(stepId) => onOpenStep(turn, stepId)}
            />
          ) : null}
        </div>

        {hasResult ? (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line px-1 pt-2.5 sm:px-3">
            <Button
              variant="ghost"
              onClick={() => onOpenSql(turn)}
              className="min-h-9 px-2.5 text-[12px]"
            >
              查看 SQL 与数据明细
            </Button>
            <Button
              variant="ghost"
              onClick={() => onPin(turn)}
              disabled={defaultPinned}
              className="min-h-9 px-2.5 text-[12px]"
            >
              <Pin aria-hidden className="h-3.5 w-3.5" />
              {defaultPinned ? "已固定" : "固定到看板"}
            </Button>
            <Button
              variant="ghost"
              onClick={handleDownloadBrief}
              disabled={!turn.insight}
              className="min-h-9 px-2.5 text-[12px]"
            >
              <Download aria-hidden className="h-3.5 w-3.5" />
              导出简报
            </Button>
            <Button
              variant="ghost"
              onClick={() => void handleFullExport("csv")}
              disabled={!turn.chart || exporting !== null}
              aria-label="导出完整结果 CSV"
              className="min-h-9 px-2.5 text-[12px]"
            >
              {exporting === "csv" ? "导出中…" : "完整 CSV"}
            </Button>
            <Button
              variant="ghost"
              onClick={() => void handleFullExport("xlsx")}
              disabled={!turn.chart || exporting !== null}
              aria-label="导出完整结果 Excel"
              className="min-h-9 px-2.5 text-[12px]"
            >
              {exporting === "xlsx" ? "导出中…" : "完整 Excel"}
            </Button>
            <span className="flex-1" />
            {exportError ? <span className="text-[11.5px] text-danger">{exportError}</span> : null}
            <Button variant="ghost" aria-label="结论准确" title="结论准确" onClick={() => onFeedback(turn, "up")}>
              <ThumbsUp aria-hidden className="h-4 w-4" />
            </Button>
            <Button variant="ghost" aria-label="结论不准确" title="结论不准确" onClick={() => onFeedback(turn, "down")}>
              <ThumbsDown aria-hidden className="h-4 w-4" />
            </Button>
            {turn.done ? (
              <span className="self-center text-[11px] text-faint">
                <Check aria-hidden className="mr-1 inline h-3 w-3" />
                {turn.done.latency_ms} ms · {turn.done.repairs} 次修正
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </article>
  );
}
