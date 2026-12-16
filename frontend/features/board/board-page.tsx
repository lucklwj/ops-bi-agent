"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Download, Pin, RotateCw, Trash2 } from "lucide-react";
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
type ReportMode = "merged" | "per_dataset";
const MAX_REPORT_CARDS = 20;
const TERMINAL_REPORT_STATUSES = new Set(["ok", "error", "cancelled", "interrupted"]);

interface DatasetGroup {
  key: string;
  label: string;
  cards: BoardCard[];
}

function datasetKey(card: BoardCard): string {
  return card.dataset_id || card.dataset_name || "__unknown__";
}

function datasetLabel(card: BoardCard): string {
  return card.dataset_name?.trim() || card.dataset_id || "未标记数据集";
}

function groupCardsByDataset(cards: BoardCard[]): DatasetGroup[] {
  const groups = new Map<string, DatasetGroup>();
  for (const card of cards) {
    const key = datasetKey(card);
    const current = groups.get(key);
    if (current) {
      current.cards.push(card);
    } else {
      groups.set(key, { key, label: datasetLabel(card), cards: [card] });
    }
  }
  return Array.from(groups.values());
}

function TriStateCheckbox({
  checked,
  indeterminate,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  indeterminate: boolean;
  onChange: () => void;
  label: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = indeterminate;
  }, [indeterminate]);
  return (
    <input
      ref={ref}
      type="checkbox"
      checked={checked}
      disabled={disabled}
      onChange={onChange}
      aria-label={label}
      className="h-4 w-4 rounded border-line accent-primary"
    />
  );
}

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
  const [datasetFilter, setDatasetFilter] = useState("all");
  const [exportingCard, setExportingCard] = useState<string | null>(null);
  const [exportingFull, setExportingFull] = useState<string | null>(null);
  const [weeklyBusy, setWeeklyBusy] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [reportMode, setReportMode] = useState<ReportMode>("merged");
  const [reportTitle, setReportTitle] = useState("运营数据分析综合报告");
  const [reportSubtitle, setReportSubtitle] = useState("");
  const [reportScenario, setReportScenario] = useState("经营复盘、问题诊断、策略评审");
  const [reportJob, setReportJob] = useState<ReportJob | null>(null);
  const [reportError, setReportError] = useState("");
  const [captureProgress, setCaptureProgress] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchProgress, setBatchProgress] = useState("");
  const [pollNonce, setPollNonce] = useState(0);
  const [pollExhausted, setPollExhausted] = useState(false);
  const captureRefs = useRef<Record<string, ChartCapture | null>>({});
  const downloadedReport = useRef<string | null>(null);
  const pollFailures = useRef(0);
  const batchActiveRef = useRef(false);
  const batchCancelledRef = useRef(false);

  const validSelectedIds = selectedIds.filter((id) => cards.some((card) => card.card_id === id));
  const datasetGroups = groupCardsByDataset(cards);
  const filteredGroup = datasetGroups.find((group) => group.key === datasetFilter);
  const visibleCards =
    datasetFilter === "all" || !filteredGroup
      ? datasetGroups.flatMap((group) => group.cards)
      : filteredGroup.cards;
  const orderedSelectedIds = datasetGroups.flatMap((group) => {
    const ids = new Set(group.cards.map((card) => card.card_id));
    return validSelectedIds.filter((id) => ids.has(id));
  });
  const selectedDatasetGroups = datasetGroups
    .map((group) => {
      const ids = new Set(group.cards.map((card) => card.card_id));
      return { ...group, ids: orderedSelectedIds.filter((id) => ids.has(id)) };
    })
    .filter((group) => group.ids.length > 0);
  const selectionKey = validSelectedIds.join(",");
  const allSelected =
    visibleCards.length > 0 &&
    visibleCards.every((card) => validSelectedIds.includes(card.card_id));
  const reportActive =
    batchBusy ||
    (reportJob !== null &&
      (reportJob.status === "queued" || reportJob.status === "running"));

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
    if (reportActive) return;
    const visibleIds = visibleCards.map((card) => card.card_id);
    if (allSelected) {
      setSelectedIds((current) => current.filter((id) => !visibleIds.includes(id)));
      return;
    }
    const missing = visibleIds.filter((id) => !validSelectedIds.includes(id));
    const room = MAX_REPORT_CARDS - validSelectedIds.length;
    if (missing.length > room) {
      setToast(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
      return;
    }
    setSelectedIds((current) => [...current, ...missing]);
  };

  const toggleDatasetSelection = (group: DatasetGroup) => {
    if (reportActive) return;
    const groupIds = group.cards.map((card) => card.card_id);
    const allInGroupSelected = groupIds.every((id) => validSelectedIds.includes(id));
    if (allInGroupSelected) {
      setSelectedIds((current) => current.filter((id) => !groupIds.includes(id)));
      return;
    }
    const missing = groupIds.filter((id) => !validSelectedIds.includes(id));
    if (validSelectedIds.length + missing.length > MAX_REPORT_CARDS) {
      setToast(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
      return;
    }
    setSelectedIds((current) => [...current, ...missing]);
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

  const submitReportJob = async (targetIds: string[], titleOverride?: string): Promise<ReportJob> => {
    if (targetIds.length === 0) {
      throw new Error("没有可纳入报告的看板");
    }
    if (targetIds.length > MAX_REPORT_CARDS) {
      throw new Error(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
    }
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
    return createReportJob({
      card_ids: targetIds,
      title: titleOverride || reportTitle.trim() || "运营数据分析综合报告",
      subtitle: reportSubtitle.trim() || undefined,
      scenario: reportScenario.trim() || undefined,
      ...(health.upload_mode === "presigned"
        ? { image_keys: imageKeys, image_draft_id: imageDraftId }
        : { images }),
      client_request_id: newRequestId(),
    });
  };

  const waitForReportJob = async (initial: ReportJob): Promise<ReportJob> => {
    let current = initial;
    while (!TERMINAL_REPORT_STATUSES.has(current.status)) {
      if (batchCancelledRef.current) return current;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      current = await getReportJob(current.report_id);
      setReportJob(current);
    }
    return current;
  };

  const generatePerDatasetReports = async (titleOverride?: string) => {
    if (reportActive || selectedDatasetGroups.length === 0) return;
    batchActiveRef.current = true;
    batchCancelledRef.current = false;
    setBatchBusy(true);
    setReportError("");
    setReportJob(null);
    setPollExhausted(false);
    pollFailures.current = 0;
    downloadedReport.current = null;
    try {
      for (let index = 0; index < selectedDatasetGroups.length; index += 1) {
        if (batchCancelledRef.current) break;
        const group = selectedDatasetGroups[index];
        setBatchProgress(
          `正在生成数据集报告 ${index + 1}/${selectedDatasetGroups.length}：${group.label}`,
        );
        const baseTitle = titleOverride || reportTitle.trim() || "运营数据分析综合报告";
        const job = await submitReportJob(
          group.ids,
          `${baseTitle} · ${group.label}`.slice(0, 100),
        );
        setReportJob(job);
        if (batchCancelledRef.current) {
          try {
            await cancelReportJob(job.report_id);
          } catch {
            // The batch is already cancelled; cleanup is best effort.
          }
          break;
        }
        const completed = await waitForReportJob(job);
        if (batchCancelledRef.current || completed.status === "cancelled") break;
        if (completed.status !== "ok") {
          throw new Error(completed.error || "报告生成失败");
        }
        downloadedReport.current = completed.report_id;
        await downloadReport(completed);
      }
      if (!batchCancelledRef.current) {
        setToast(`已生成 ${selectedDatasetGroups.length} 份数据集报告`);
      }
    } catch (error) {
      setReportError(normalizeError(error).userMessage);
    } finally {
      batchActiveRef.current = false;
      setBatchBusy(false);
      setBatchProgress("");
      setCaptureProgress("");
    }
  };

  const generateReport = async (idsOverride?: string[], titleOverride?: string) => {
    if (reportActive) return;
    setReportError("");
    setPollExhausted(false);
    pollFailures.current = 0;
    downloadedReport.current = null;
    if (reportMode === "per_dataset") {
      await generatePerDatasetReports(titleOverride);
      return;
    }
    const targetIds = idsOverride ?? orderedSelectedIds;
    if (targetIds.length === 0) return;
    if (targetIds.length > MAX_REPORT_CARDS) {
      setToast(`综合报告最多选择 ${MAX_REPORT_CARDS} 张看板`);
      return;
    }
    setReportJob(null);
    try {
      const job = await submitReportJob(targetIds, titleOverride);
      setReportJob(job);
      setToast(`报告任务已提交（${targetIds.length} 张看板）`);
    } catch (error) {
      setReportError(normalizeError(error).userMessage);
    } finally {
      setCaptureProgress("");
    }
  };

  const refreshAndConfigureWeekly = async () => {
    if (reportActive || weeklyBusy) return;
    const targetIds = (validSelectedIds.length
      ? orderedSelectedIds
      : cards.slice(0, MAX_REPORT_CARDS).map((card) => card.card_id));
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
      setReportMode("merged");
      setReportTitle("本周运营周报");
      setReportJob(null);
      setReportError("");
      setReportOpen(true);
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
    if (batchActiveRef.current) batchCancelledRef.current = true;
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
    if (batchActiveRef.current) return;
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
    if (batchActiveRef.current) return;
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
      <header className="mb-5 flex flex-wrap items-end gap-3">
        <div className="flex flex-wrap items-baseline gap-2.5">
          <h1 className="text-[22px] font-semibold tracking-[-0.03em]">分析看板</h1>
          <p className="text-[12.5px] text-muted">
            {cards.length} 张卡片 · {datasetGroups.length} 个数据集 · 固定的是口径，可随时重算
          </p>
        </div>
        {cards.length > 0 ? (
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Button onClick={toggleSelectAll} disabled={reportActive}>
              {allSelected ? "取消全选" : `全选（最多 ${MAX_REPORT_CARDS}）`}
            </Button>
            <Button
              variant="primary"
              onClick={() => void refreshAndConfigureWeekly()}
              disabled={reportActive || weeklyBusy}
            >
              <RotateCw aria-hidden className="h-3.5 w-3.5" />
              {weeklyBusy ? "刷新中…" : "刷新并配置本周周报"}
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
        <div>
          <div
            role="group"
            aria-label="按数据集筛选"
            className="mb-4 flex flex-wrap items-center gap-1.5"
          >
            <button
              type="button"
              aria-pressed={datasetFilter === "all"}
              onClick={() => setDatasetFilter("all")}
              className={`inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 text-[12px] font-medium transition-colors ${
                datasetFilter === "all"
                  ? "border-primary-border bg-primary-soft text-primary"
                  : "border-line bg-surface text-ink-soft hover:bg-surface-muted"
              }`}
            >
              全部
              <span className="text-[11px] opacity-70">{cards.length}</span>
            </button>
            {datasetGroups.map((group) => (
              <button
                key={group.key}
                type="button"
                aria-pressed={datasetFilter === group.key}
                onClick={() => setDatasetFilter(group.key)}
                className={`inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 text-[12px] font-medium transition-colors ${
                  datasetFilter === group.key
                    ? "border-primary-border bg-primary-soft text-primary"
                    : "border-line bg-surface text-ink-soft hover:bg-surface-muted"
                }`}
              >
                {group.label}
                <span className="text-[11px] opacity-70">{group.cards.length}</span>
              </button>
            ))}
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            {visibleCards.map((card) => {
              const selected = validSelectedIds.includes(card.card_id);
              const orderedIndex = orderedSelectedIds.indexOf(card.card_id);
              const selectedOrder = selected && orderedIndex >= 0 ? orderedIndex + 1 : null;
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
                      {datasetLabel(card)} · {relativeTime(card.created_at)}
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
        </div>
      )}

      <Dialog
        open={reportOpen}
        onClose={() => setReportOpen(false)}
        title="配置本周周报"
        footer={
          <>
            {reportActive ? (
              <Button onClick={() => void cancelReport()}>取消生成</Button>
            ) : (
              <Button onClick={() => setReportOpen(false)}>关闭</Button>
            )}
            {reportJob?.status === "ok" && reportMode === "merged" ? (
              <Button onClick={() => void downloadReport(reportJob)}>下载报告</Button>
            ) : null}
            <Button
              variant="primary"
              onClick={() => void generateReport()}
              disabled={validSelectedIds.length === 0 || reportActive}
            >
              {reportActive
                ? "报告生成中…"
                : reportJob?.status === "ok"
                  ? reportMode === "merged"
                    ? "重新生成综合报告"
                    : "重新按数据集生成综合报告"
                  : reportMode === "per_dataset"
                    ? `生成综合报告（按数据集 ${selectedDatasetGroups.length} 份）`
                    : "生成综合报告"}
            </Button>
          </>
        }
      >
        <div className="space-y-4 text-sm">
          <p className="text-xs text-muted">
            已按数据集分组纳入 {validSelectedIds.length} 张看板卡片及其图表。
            {reportMode === "per_dataset"
              ? `将按数据集生成 ${selectedDatasetGroups.length} 份独立 HTML 报告并逐个下载。`
              : "生成一份自包含 HTML 报告，报告内按数据集分章节（支持浏览器直接打印为 PDF）。"}
            最多 {MAX_REPORT_CARDS} 张。
          </p>
          <fieldset className="space-y-1.5">
            <legend className="mb-1 text-xs font-semibold text-ink-soft">导出方式</legend>
            <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-line px-3 py-2 transition-colors hover:bg-surface-muted">
              <input
                type="radio"
                name="report-mode"
                checked={reportMode === "merged"}
                disabled={reportActive}
                onChange={() => {
                  setReportMode("merged");
                  if (!reportActive) {
                    setReportJob(null);
                    setReportError("");
                  }
                }}
                className="mt-0.5 accent-primary"
              />
              <span>
                <span className="block font-medium text-ink">合并报告</span>
                <span className="block text-[11.5px] text-muted">一份报告，按数据集分章节输出。</span>
              </span>
            </label>
            <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-line px-3 py-2 transition-colors hover:bg-surface-muted">
              <input
                type="radio"
                name="report-mode"
                checked={reportMode === "per_dataset"}
                disabled={reportActive}
                onChange={() => {
                  setReportMode("per_dataset");
                  if (!reportActive) {
                    setReportJob(null);
                    setReportError("");
                  }
                }}
                className="mt-0.5 accent-primary"
              />
              <span>
                <span className="block font-medium text-ink">按数据集分别导出</span>
                <span className="block text-[11.5px] text-muted">
                  每个数据集单独生成一份周报文件，逐个下载。
                </span>
              </span>
            </label>
          </fieldset>
          <div>
            <p className="mb-1.5 text-xs font-semibold text-ink-soft">数据集范围</p>
            <div className="space-y-1 rounded-lg border border-line bg-surface px-2 py-1.5">
              {datasetGroups.map((group) => {
                const groupSelectedCount = group.cards.filter((card) =>
                  validSelectedIds.includes(card.card_id),
                ).length;
                const allSelected = groupSelectedCount === group.cards.length;
                const partial =
                  groupSelectedCount > 0 && groupSelectedCount < group.cards.length;
                return (
                  <label
                    key={group.key}
                    className="flex min-h-9 cursor-pointer items-center gap-2 rounded-md px-1.5 text-[12.5px] hover:bg-surface-muted"
                  >
                    <TriStateCheckbox
                      checked={allSelected}
                      indeterminate={partial}
                      disabled={reportActive}
                      onChange={() => toggleDatasetSelection(group)}
                      label={`报告包含数据集「${group.label}」的全部卡片`}
                    />
                    <span className="min-w-0 flex-1 truncate">{group.label}</span>
                    <span className="shrink-0 text-[11px] text-faint">
                      {groupSelectedCount}/{group.cards.length}
                    </span>
                  </label>
                );
              })}
            </div>
            <p className="mt-1 text-[11px] text-faint">
              勾选数据集会同步看板卡片勾选；未勾选的数据集不进入本次报告。
            </p>
          </div>
          <div role="status" aria-live="polite" aria-busy={reportActive} className="rounded-lg border border-line bg-surface-muted px-3 py-2 text-xs">
            {batchProgress ? <p className="text-muted">{batchProgress}</p> : null}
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
          <div className="space-y-3">
            <p className="text-xs font-semibold text-ink-soft">纳入顺序（按数据集分组）</p>
            {selectedDatasetGroups.map((group) => (
              <div key={group.key}>
                <p className="mb-1 text-[12px] font-medium text-ink-soft">{group.label}</p>
                <ol className="list-decimal space-y-1 pl-5 text-xs text-muted">
                  {group.ids.map((id) => {
                    const matched = cards.find((item) => item.card_id === id);
                    return <li key={id}>{matched?.title ?? id}</li>;
                  })}
                </ol>
              </div>
            ))}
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
