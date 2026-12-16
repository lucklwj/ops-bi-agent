"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Download, FileText, Pin, RotateCw, Trash2 } from "lucide-react";
import type { ChartCapture } from "@/components/charts/echart";
import { triggerBlobDownload } from "@/features/workbench/export";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { ChartCard } from "@/features/workbench/components/chart-card";
import { InsightBlock } from "@/features/workbench/components/insight-block";
import {
  cancelReportJob,
  createReportJob,
  deleteCard,
  downloadCardExport,
  downloadCardHtml,
  downloadReportArtifact,
  getBoards,
  getHealth,
  getReportJob,
  presignReportImages,
  putToPresigned,
  refreshAllCards,
  refreshCard,
} from "@/lib/api/client";
import { normalizeError } from "@/lib/api/errors";
import type { BoardCard, ReportJob } from "@/lib/api/types";
import { relativeTime } from "@/lib/format";

type State = "loading" | "ready" | "failed";
const MAX_REPORT_CARDS = 20;
const TERMINAL_REPORT_STATUSES = new Set(["ok", "error", "cancelled", "interrupted"]);

function newRequestId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `report-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function downscalePng(dataUrl: string, maxWidth = 1200): Promise<string | null> {
  try {
    const image = new Image();
    image.src = dataUrl;
    await image.decode();
    if (!image.naturalWidth || image.naturalWidth <= maxWidth) return dataUrl;
    const scale = maxWidth / image.naturalWidth;
    const canvas = document.createElement("canvas");
    canvas.width = maxWidth;
    canvas.height = Math.round(image.naturalHeight * scale);
    const context = canvas.getContext("2d");
    if (!context) return dataUrl;
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/png");
  } catch {
    return dataUrl;
  }
}

export default function BoardPage() {
  const [state, setState] = useState<State>("loading");
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<BoardCard | null>(null);
  const [toast, setToast] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [exportingCard, setExportingCard] = useState<string | null>(null);
  const [exportingFull, setExportingFull] = useState<string | null>(null);
  const [weeklyBusy, setWeeklyBusy] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [reportTitle, setReportTitle] = useState("运营数据分析综合报告");
  const [reportSubtitle, setReportSubtitle] = useState("");
  const [reportScenario, setReportScenario] = useState("经营复盘、问题诊断、策略评审");
  const [reportJob, setReportJob] = useState<ReportJob | null>(null);
  const [reportError, setReportError] = useState("");
  const [captureProgress, setCaptureProgress] = useState("");
  const [pollNonce, setPollNonce] = useState(0);
  const [pollExhausted, setPollExhausted] = useState(false);
  const captureRefs = useRef<Record<string, ChartCapture | null>>({});
  const downloadedReport = useRef<string | null>(null);
  const pollFailures = useRef(0);

  const validSelectedIds = selectedIds.filter((id) => cards.some((card) => card.card_id === id));
  const selectionKey = validSelectedIds.join(",");
  const selectableCount = Math.min(cards.length, MAX_REPORT_CARDS);
  const allSelected = selectableCount > 0 && validSelectedIds.length === selectableCount;
  const reportActive =
    reportJob !== null &&
    (reportJob.status === "queued" || reportJob.status === "running");

  const toggleSelect = (cardId: string) => {
    if (reportActive) return;
    setSelectedIds((prev) => {
      if (prev.includes(cardId)) return prev.filter((id) => id !== cardId);
      if (validSelectedIds.length >= MAX_REPORT_CARDS) {
        setToast(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
        return prev;
      }
      return [...prev, cardId];
    });
  };

  const toggleSelectAll = () => {
    setSelectedIds(allSelected ? [] : cards.slice(0, MAX_REPORT_CARDS).map((card) => card.card_id));
  };

  const exportSingleCard = async (card: BoardCard) => {
    setExportingCard(card.card_id);
    try {
      const rawImage = captureRefs.current[card.card_id]?.() ?? null;
      const image = rawImage ? (await downscalePng(rawImage)) ?? rawImage : null;
      const safeImage = image && image.length <= 2_600_000 ? image : null;
      const { blob, filename } = await downloadCardHtml(card.card_id, safeImage);
      triggerBlobDownload(blob, filename);
      setToast(safeImage ? "已导出简报（含图表）" : "已导出简报（图表截图不可用，已用表格兜底）");
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    } finally {
      setExportingCard((current) => (current === card.card_id ? null : current));
    }
  };

  const downloadReport = async (job: ReportJob) => {
    if (!job.download_url) return;
    try {
      const { blob, filename } = await downloadReportArtifact(job.download_url);
      triggerBlobDownload(blob, filename);
      setToast("综合报告已下载");
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    }
  };

  const generateReport = async (idsOverride?: string[], titleOverride?: string) => {
    const targetIds = idsOverride ?? validSelectedIds;
    if (targetIds.length === 0 || reportActive) return;
    if (targetIds.length > MAX_REPORT_CARDS) {
      setToast(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
      return;
    }
    setReportError("");
    setReportJob(null);
    setPollExhausted(false);
    pollFailures.current = 0;
    downloadedReport.current = null;
    try {
      const images: Record<string, string> = {};
      for (let index = 0; index < targetIds.length; index += 1) {
        const cardId = targetIds[index];
        setCaptureProgress(`正在截取图表 ${index + 1}/${targetIds.length}`);
        await new Promise((resolve) => requestAnimationFrame(resolve));
        const png = captureRefs.current[cardId]?.() ?? null;
        if (png) {
          const resized = (await downscalePng(png)) ?? png;
          // The backend rejects >2MB decoded PNG; skip the figure instead of
          // failing the whole report.
          if (resized.length <= 2_600_000) images[cardId] = resized;
        }
      }
      setCaptureProgress("正在提交报告任务");
      const health = await getHealth();
      const imageKeys: Record<string, string> = {};
      let imageDraftId: string | undefined;
      if (health.upload_mode === "presigned" && Object.keys(images).length > 0) {
        setCaptureProgress("正在上传报告图表");
        const targets = await presignReportImages(Object.keys(images));
        imageDraftId = targets.draft_id;
        for (const target of targets.images) {
          const source = images[target.card_id];
          if (!source) continue;
          const blob = await (await fetch(source)).blob();
          await putToPresigned(target.url, blob, target.headers);
          imageKeys[target.card_id] = target.key;
        }
      }
      const job = await createReportJob({
        card_ids: targetIds,
        title: titleOverride || reportTitle.trim() || "运营数据分析综合报告",
        subtitle: reportSubtitle.trim() || undefined,
        scenario: reportScenario.trim() || undefined,
        ...(health.upload_mode === "presigned"
          ? { image_keys: imageKeys, image_draft_id: imageDraftId }
          : { images }),
        client_request_id: newRequestId(),
      });
      setReportJob(job);
      setToast(`报告任务已提交（${targetIds.length} 张看板）`);
    } catch (error) {
      setReportError(normalizeError(error).userMessage);
    } finally {
      setCaptureProgress("");
    }
  };

  const refreshAllAndGenerateWeekly = async () => {
    if (reportActive || weeklyBusy) return;
    const targetIds = (validSelectedIds.length ? validSelectedIds : cards.slice(0, MAX_REPORT_CARDS).map((card) => card.card_id));
    if (!targetIds.length) return;
    setWeeklyBusy(true);
    try {
      const result = await refreshAllCards(targetIds);
      if (result.failures.length) {
        setToast(`有 ${result.failures.length} 张卡片刷新失败，请先单独重算后重试`);
        return;
      }
      const byId = new Map(result.cards.map((item) => [item.card_id, item]));
      setCards((current) =>
        current.map((item) => {
          const refreshed = byId.get(item.card_id);
          if (!refreshed) return item;
          return {
            ...item,
            sql: refreshed.sql,
            chart: refreshed.chart,
            result: { columns: refreshed.columns, rows: refreshed.rows },
            insight: null,
          };
        }),
      );
      if (!validSelectedIds.length) setSelectedIds(targetIds);
      setReportOpen(true);
      // Let refreshed charts mount and register their capture callbacks before
      // taking report screenshots.
      await new Promise((resolve) => requestAnimationFrame(resolve));
      await new Promise((resolve) => requestAnimationFrame(resolve));
      await generateReport(targetIds, "本周运营周报");
    } catch (error) {
      setToast(`刷新失败：${normalizeError(error).userMessage}`);
    } finally {
      setWeeklyBusy(false);
    }
  };

  const exportFullCard = async (card: BoardCard, format: "csv" | "xlsx") => {
    setExportingFull(`${card.card_id}:${format}`);
    try {
      const { blob, filename } = await downloadCardExport(card.card_id, format);
      triggerBlobDownload(blob, filename);
      setToast(`已导出完整结果（${format.toUpperCase()}）`);
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    } finally {
      setExportingFull(null);
    }
  };

  const cancelReport = async () => {
    if (!reportJob) return;
    try {
      const job = await cancelReportJob(reportJob.report_id);
      setReportJob(job);
      setToast("已请求取消报告生成");
    } catch (error) {
      setToast(normalizeError(error).userMessage);
    }
  };

  useEffect(() => {
    if (!reportJob || TERMINAL_REPORT_STATUSES.has(reportJob.status)) return;
    let cancelled = false;
    const delay = Math.min(1200 * 2 ** Math.min(pollFailures.current, 2), 5000);
    const timer = setTimeout(async () => {
      try {
        const job = await getReportJob(reportJob.report_id);
        if (!cancelled) {
          pollFailures.current = 0;
          setPollExhausted(false);
          setReportError("");
          setReportJob(job);
          if (job.status === "error") setReportError(job.error || "报告生成失败");
        }
      } catch (error) {
        if (cancelled) return;
        pollFailures.current += 1;
        if (pollFailures.current <= 3) {
          setReportError("状态查询失败，正在重试…");
          setPollNonce((value) => value + 1);
        } else {
          setPollExhausted(true);
          setReportError(normalizeError(error).userMessage);
        }
      }
    }, delay);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [reportJob, pollNonce]);

  const retryReportPolling = () => {
    pollFailures.current = 0;
    setPollExhausted(false);
    setReportError("");
    setPollNonce((value) => value + 1);
  };

  useEffect(() => {
    if (
      reportJob?.status !== "ok" ||
      !reportJob.download_url ||
      downloadedReport.current === reportJob.report_id
    ) {
      return;
    }
    downloadedReport.current = reportJob.report_id;
    void downloadReport(reportJob);
  }, [reportJob]);

  const load = useCallback(async () => {
    setState("loading");
    setError("");
    try {
      const payload = await getBoards();
      setCards(payload.cards);
      setState("ready");
    } catch (loadError) {
      setError(normalizeError(loadError).userMessage);
      setState("failed");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const restoredSelection = useRef(false);
  useEffect(() => {
    if (state !== "ready" || !cards.length || restoredSelection.current) return;
    restoredSelection.current = true;
    const raw = new URLSearchParams(window.location.search).get("cards");
    if (!raw) return;
    const available = new Set(cards.map((card) => card.card_id));
    const ids = raw.split(",").filter((id) => available.has(id)).slice(0, MAX_REPORT_CARDS);
    if (ids.length) setSelectedIds(ids);
  }, [state, cards]);

  useEffect(() => {
    if (state !== "ready") return;
    const url = new URL(window.location.href);
    const activeIds = selectionKey ? selectionKey.split(",") : [];
    if (activeIds.length) url.searchParams.set("cards", activeIds.join(","));
    else url.searchParams.delete("cards");
    window.history.replaceState(null, "", url);
  }, [selectionKey, state]);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 2400);
    return () => clearTimeout(timer);
  }, [toast]);

  async function refresh(card: BoardCard) {
    setBusy(card.card_id);
    try {
      const result = await refreshCard(card.card_id);
      setCards((current) =>
        current.map((item) =>
          item.card_id === card.card_id
            ? {
                ...item,
                sql: result.sql,
                chart: result.chart,
                result: { columns: result.columns, rows: result.rows },
                insight: null,
              }
            : item,
        ),
      );
      setToast("已按最新口径重算");
    } catch (refreshError) {
      setToast(`重算失败：${normalizeError(refreshError).userMessage}`);
    } finally {
      setBusy(null);
    }
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    try {
      await deleteCard(pendingDelete.card_id);
      setSelectedIds((current) => current.filter((id) => id !== pendingDelete.card_id));
      setCards((current) => current.filter((item) => item.card_id !== pendingDelete.card_id));
      setToast("已删除卡片");
    } catch (deleteError) {
      setToast(`删除失败：${normalizeError(deleteError).userMessage}`);
    } finally {
      setPendingDelete(null);
    }
  }

  if (state === "loading") {
    return (
      <div className="space-y-4" aria-busy="true" aria-live="polite">
        <span className="sr-only">正在加载看板</span>
        <Skeleton className="h-6 w-40" />
        <div className="grid gap-4 xl:grid-cols-2">
          {[0, 1].map((index) => (
            <Card key={index} className="space-y-3 p-5">
              <Skeleton className="h-5 w-1/2" />
              <Skeleton className="h-48 w-full" />
            </Card>
          ))}
        </div>
      </div>
    );
  }

  if (state === "failed") {
    return <ErrorState title="看板加载失败" message={error} onRetry={() => void load()} />;
  }

  return (
    <div>
      <header className="mb-4 flex flex-wrap items-center gap-2.5">
        <div className="flex flex-wrap items-baseline gap-2.5">
          <h1 className="text-xl font-bold tracking-tight">分析看板</h1>
          <p className="text-[12.5px] text-muted">{cards.length} 张卡片 · 固定的是口径，可随时重算</p>
        </div>
        {cards.length > 0 ? (
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Button onClick={toggleSelectAll} disabled={reportActive}>
              {allSelected ? "取消全选" : `全选（最多 ${MAX_REPORT_CARDS}）`}
            </Button>
            <Button
              onClick={() => void refreshAllAndGenerateWeekly()}
              disabled={reportActive || weeklyBusy}
            >
              <RotateCw aria-hidden className="h-3.5 w-3.5" />
              {weeklyBusy ? "刷新并生成中…" : "全部刷新并生成本周周报"}
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                if (!reportActive) {
                  setReportJob(null);
                  setReportError("");
                }
                setReportOpen(true);
              }}
              disabled={validSelectedIds.length === 0}
            >
              <FileText aria-hidden className="h-3.5 w-3.5" />
              生成综合报告（{validSelectedIds.length}）
            </Button>
          </div>
        ) : null}
      </header>

      {cards.length === 0 ? (
        <Card>
          <EmptyState
            icon={<Pin aria-hidden className="h-5 w-5" />}
            title="看板还是空的"
            description="在工作台里把满意的图表点「固定到看板」，就会出现在这里。"
          />
        </Card>
      ) : (
        <div className="grid gap-4 xl:grid-cols-2">
          {cards.map((card) => {
            const selected = validSelectedIds.includes(card.card_id);
            const selectedOrder = selected ? validSelectedIds.indexOf(card.card_id) + 1 : null;
            return (
              <Card
                key={card.card_id}
                className={`overflow-hidden transition-colors ${selected ? "ring-2 ring-primary/60" : ""}`}
              >
                <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
                  <label className="inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center -ml-2 md:min-h-8 md:min-w-8 md:-ml-1">
                    <input
                      type="checkbox"
                      checked={selected}
                      disabled={reportActive}
                      onChange={() => toggleSelect(card.card_id)}
                      aria-label={`选择看板「${card.title}」纳入综合报告`}
                      className="h-4 w-4 rounded border-line accent-primary"
                    />
                  </label>
                  <h2 className="text-[14px] font-semibold">{card.title}</h2>
                  {selectedOrder !== null ? (
                    <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-semibold text-primary">
                      第 {selectedOrder} 节
                    </span>
                  ) : null}
                  <span className="ml-auto text-[11.5px] text-faint">
                    {card.dataset_name ?? card.dataset_id} · {relativeTime(card.created_at)}
                  </span>
                </div>
                <div className="px-4 py-3">
                  {card.chart && card.result ? (
                    <ChartCard
                      chart={card.chart}
                      columns={card.result.columns}
                      rows={card.result.rows}
                      hideTitle={card.chart.title === card.title}
                      onCaptureReady={(capture) => {
                        captureRefs.current[card.card_id] = capture;
                      }}
                    />
                  ) : (
                    <p className="py-8 text-center text-sm text-muted">缺少数据快照，请点「按最新口径重算」。</p>
                  )}
                  {card.insight ? <InsightBlock insight={card.insight} compact /> : null}
                </div>
                <div className="flex flex-wrap items-center gap-2 border-t border-line bg-surface-muted px-4 py-2.5">
                  <Button onClick={() => void refresh(card)} disabled={busy === card.card_id}>
                    <RotateCw aria-hidden className="h-3.5 w-3.5" />
                    {busy === card.card_id ? "重算中…" : "按最新口径重算"}
                  </Button>
                  <Button
                    onClick={() => void exportSingleCard(card)}
                    disabled={exportingCard === card.card_id}
                  >
                    <Download aria-hidden className="h-3.5 w-3.5" />
                    {exportingCard === card.card_id ? "导出中…" : "导出简报"}
                  </Button>
                  <Button
                    onClick={() => void exportFullCard(card, "csv")}
                    disabled={exportingFull !== null}
                    aria-label={`导出完整结果 CSV ${card.title}`}
                  >
                    {exportingFull === `${card.card_id}:csv` ? "导出中…" : "完整 CSV"}
                  </Button>
                  <Button
                    onClick={() => void exportFullCard(card, "xlsx")}
                    disabled={exportingFull !== null}
                    aria-label={`导出完整结果 Excel ${card.title}`}
                  >
                    {exportingFull === `${card.card_id}:xlsx` ? "导出中…" : "完整 Excel"}
                  </Button>
                  <span className="flex-1" />
                  <Button variant="danger" onClick={() => setPendingDelete(card)}>
                    <Trash2 aria-hidden className="h-3.5 w-3.5" />
                    删除
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <Dialog
        open={reportOpen}
        onClose={() => setReportOpen(false)}
        title="生成综合数据分析报告"
        footer={
          <>
            {reportActive ? (
              <Button onClick={() => void cancelReport()}>取消生成</Button>
            ) : (
              <Button onClick={() => setReportOpen(false)}>关闭</Button>
            )}
            {reportJob?.status === "ok" ? (
              <Button onClick={() => void downloadReport(reportJob)}>下载报告</Button>
            ) : null}
            <Button
              variant="primary"
              onClick={() => void generateReport()}
              disabled={
                validSelectedIds.length === 0 ||
                reportActive
              }
            >
              {reportActive
                ? "报告生成中…"
                : reportJob?.status === "ok"
                  ? "重新生成并下载"
                  : "生成并下载报告"}
            </Button>
          </>
        }
      >
        <div className="space-y-4 text-sm">
          <p className="text-xs text-muted">
            已按勾选顺序纳入 {validSelectedIds.length} 张看板卡片及其图表，生成自包含 HTML
            综合报告（支持浏览器直接打印为 PDF）。最多 {MAX_REPORT_CARDS} 张。
          </p>
          <div role="status" aria-live="polite" aria-busy={reportActive} className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-xs">
            {captureProgress ? <p className="text-muted">{captureProgress}</p> : null}
            {reportJob ? (
              <p className="font-medium text-ink-soft">
                状态：{reportJob.progress}
                {reportJob.latency_ms ? ` · ${reportJob.latency_ms}ms` : ""}
                {reportJob.tokens_in + reportJob.tokens_out
                  ? ` · ${reportJob.tokens_in + reportJob.tokens_out} tokens`
                  : ""}
              </p>
            ) : (
              <p className="text-muted">尚未提交；提交后可关闭窗口，任务会继续执行。</p>
            )}
            {reportError ? <p className="mt-1 text-warning">{reportError}</p> : null}
            {pollExhausted && reportActive ? (
              <Button className="mt-2" onClick={retryReportPolling}>
                重新查询状态
              </Button>
            ) : null}
            {reportJob?.error && reportJob.status !== "ok" ? (
              <p className="mt-1 text-warning">{reportJob.error}</p>
            ) : null}
          </div>
          <div className="space-y-1.5">
            <label htmlFor="report-title-input" className="block text-xs font-semibold text-ink-soft">
              报告主标题
            </label>
            <input
              id="report-title-input"
              type="text"
              value={reportTitle}
              onChange={(event) => setReportTitle(event.target.value)}
              maxLength={100}
              disabled={reportActive}
              placeholder="例如：分期信贷业务经营诊断数据分析报告"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-primary"
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="report-subtitle-input" className="block text-xs font-semibold text-ink-soft">
              副标题（可选）
            </label>
            <input
              id="report-subtitle-input"
              type="text"
              value={reportSubtitle}
              onChange={(event) => setReportSubtitle(event.target.value)}
              maxLength={120}
              disabled={reportActive}
              placeholder="例如：月度经营复盘与策略优化"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-primary"
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="report-scenario-input" className="block text-xs font-semibold text-ink-soft">
              适用场景（可选）
            </label>
            <input
              id="report-scenario-input"
              type="text"
              value={reportScenario}
              onChange={(event) => setReportScenario(event.target.value)}
              maxLength={120}
              disabled={reportActive}
              placeholder="例如：经营汇报、专题复盘、策略评审"
              className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-primary"
            />
          </div>
          <div>
            <p className="mb-1.5 text-xs font-semibold text-ink-soft">纳入顺序</p>
            <ol className="list-decimal space-y-1 pl-5 text-xs text-muted">
              {validSelectedIds.map((id) => {
                const matched = cards.find((item) => item.card_id === id);
                return <li key={id}>{matched?.title ?? id}</li>;
              })}
            </ol>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={Boolean(pendingDelete)}
        onClose={() => setPendingDelete(null)}
        title="删除看板卡片"
        footer={
          <>
            <Button onClick={() => setPendingDelete(null)}>保留</Button>
            <Button variant="danger" onClick={() => void confirmDelete()}>
              确认删除
            </Button>
          </>
        }
      >
        <p className="text-[13px] text-ink-soft">
          将删除卡片「{pendingDelete?.title}」。删除后不可撤销，但不会影响原始分析记录。
        </p>
      </Dialog>

      {toast ? (
        <p
          role="status"
          className="fixed bottom-20 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-4 py-2 text-[12.5px] text-slate-100 shadow-lg md:bottom-8"
        >
          {toast}
        </p>
      ) : null}

      {cards.length ? (
        <p className="mt-4 flex items-center gap-1.5 text-[11.5px] text-faint">
          <Badge tone="primary">提示</Badge>
          固定的卡片保存的是 QuerySpec，所以重算永远按最新口径执行。
        </p>
      ) : null}
    </div>
  );
}
