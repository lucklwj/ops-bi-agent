"use client";

import { Fragment, useRef, useState, type ReactNode } from "react";
import { Database, FileUp, RefreshCw, Sparkles, UploadCloud } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import type { Dataset, LlmMode } from "@/lib/api/types";

const CAPABILITY_LABELS: Record<string, string> = {
  time_series: "时间序列",
  transaction_grain: "交易明细",
  customer_level: "客户级",
  returns: "含退货",
  category: "品类",
  rfm: "RFM 分层",
};

export function DatasetPicker({
  datasets,
  mode,
  loading,
  error,
  busy,
  onRetry,
  onSelect,
  onUpload,
  onUpdate,
  pending,
  uploadsTotal = 0,
  uploadsHasMore = false,
  uploadsLoading = false,
  onLoadMore,
}: {
  datasets: Dataset[];
  mode: LlmMode | null;
  loading: boolean;
  error: string;
  busy: boolean;
  onRetry: () => void;
  onSelect: (dataset: Dataset) => void;
  onUpload: (files: File[]) => void;
  onUpdate?: (dataset: Dataset) => void;
  pending?: ReactNode;
  uploadsTotal?: number;
  uploadsHasMore?: boolean;
  uploadsLoading?: boolean;
  onLoadMore?: () => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const uploadStart = datasets.findIndex((dataset) => dataset.id.startsWith("up_"));

  function handleFiles(files: FileList | null) {
    const list = files ? Array.from(files) : [];
    if (list.length) onUpload(list);
    if (inputRef.current) inputRef.current.value = "";
  }

  return (
    <div>
      <header className="mb-5">
        <h1 className="text-2xl font-bold tracking-tight">对话式自助 BI</h1>
        <p className="mt-1 max-w-3xl text-[13.5px] text-muted">
          不需要任何数据库配置：点一个内置数据集，或拖入你自己导出的 CSV，然后直接用日常话提问。每一步口径、SQL
          与明细都可以展开核对。
        </p>
      </header>

      {pending}

      {loading ? (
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
      ) : error ? (
        <ErrorState title="数据集加载失败" message={error} onRetry={onRetry} />
      ) : datasets.length === 0 ? (
        <EmptyState
          title="还没有可用数据集"
          description="运行 scripts/fetch_datasets.py 与 prepare_datasets.py 准备内置数据，或直接拖入 CSV。"
          icon={<Database aria-hidden className="h-5 w-5" />}
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-3">
          {datasets.map((dataset, index) => (
            <Fragment key={dataset.id}>
              {index === uploadStart ? (
                <h2 className="col-span-full text-[13px] font-semibold text-muted">我的上传</h2>
              ) : null}
              <div className="flex flex-col gap-2">
              <button
                type="button"
                disabled={!dataset.ready || busy}
                onClick={() => dataset.ready && onSelect(dataset)}
                className="flex h-full flex-col gap-3 rounded-[var(--radius-card)] border border-line bg-surface p-5 text-left shadow-[var(--shadow-card)] transition-transform hover:-translate-y-0.5 hover:border-[#c7d7fb] disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0"
              >
              <div className="flex items-center gap-2">
                <h2 className="text-[16px] font-semibold">{dataset.name}</h2>
                {dataset.ready ? <Badge tone="success">就绪</Badge> : <Badge tone="warning">未就绪</Badge>}
              </div>
              <p className="text-[12.5px] text-muted">{dataset.subtitle}</p>
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(dataset.capabilities)
                  .filter(([key, value]) => Boolean(value) && key !== "upload")
                  .slice(0, 5)
                  .map(([key, value]) => (
                    <span
                      key={key}
                      className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
                    >
                      {CAPABILITY_LABELS[key] ?? key}
                      {value === "cohort" ? "（注册）" : ""}
                    </span>
                  ))}
              </div>
              <p className="text-[12px] text-faint">
                {dataset.rows.toLocaleString("zh-CN")} 行
                {dataset.anchor ? ` · 数据截至 ${dataset.anchor}` : ""}
              </p>
              {!dataset.ready ? (
                <p className="text-[12.5px] text-warning">{dataset.missing_reason}</p>
              ) : dataset.questions.length > 0 ? (
                <p className="text-[12.5px] text-muted">
                  推荐问题：{dataset.questions.slice(0, 2).map((question) => question.text).join(" · ")}
                </p>
              ) : null}
              </button>
              {dataset.id.startsWith("up_") && onUpdate ? (
                <Button
                  variant="ghost"
                  onClick={() => onUpdate(dataset)}
                  disabled={busy}
                  aria-label={`更新数据：${dataset.name}`}
                >
                  更新数据
                </Button>
              ) : null}
              </div>
            </Fragment>
          ))}

          {uploadsHasMore && onLoadMore ? (
            <div className="col-span-full flex flex-wrap items-center justify-center gap-3 border-t border-line pt-4">
              <span className="text-[12px] text-faint">
                已加载 {datasets.filter((dataset) => dataset.id.startsWith("up_")).length} / {uploadsTotal} 个上传数据集
              </span>
              <Button onClick={onLoadMore} disabled={uploadsLoading || busy}>
                {uploadsLoading ? "正在加载…" : "加载更多上传"}
              </Button>
            </div>
          ) : null}

          <label
            htmlFor="csv-upload"
            onDragOver={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragging(false);
              handleFiles(event.dataTransfer.files);
            }}
            className={`flex min-h-44 cursor-pointer flex-col items-center justify-center gap-1.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed bg-surface p-5 text-center transition-colors ${
              dragging ? "border-primary bg-primary-soft" : "border-[#cbd5e1] hover:border-primary"
            }`}
          >
            <input
              ref={inputRef}
              id="csv-upload"
              type="file"
              multiple
              accept=".csv,.tsv,.txt,.xlsx,.xls"
              className="sr-only"
              disabled={busy}
              onChange={(event) => handleFiles(event.target.files)}
            />
            <UploadCloud aria-hidden className="h-6 w-6 text-muted" />
            <span className="text-[14px] font-semibold">{busy ? "正在解析…" : "拖入 CSV / 点击上传"}</span>
            <span className="text-[12px] text-muted">支持 UTF-8 / GBK，≤ 50MB 或 200 万行</span>
            <span className="text-[11.5px] text-faint">一次选择多个文件可建立关联项目；单个文件保持原流程</span>
          </label>
        </div>
      )}

      {mode ? (
        <p className="mt-5 flex flex-wrap items-center gap-2 text-[12.5px] text-muted">
          <Badge tone={mode.mode === "deepseek" ? "primary" : "warning"}>
            {mode.mode === "deepseek" ? <Sparkles aria-hidden className="h-3 w-3" /> : null}
            {mode.mode === "deepseek" ? `DeepSeek · ${mode.model}` : "离线规则模式"}
          </Badge>
          <span>{mode.message}</span>
          {mode.fallback_reason ? (
            <Button variant="ghost" onClick={onRetry} aria-label="重新检查模型连接">
              <RefreshCw aria-hidden className="h-3 w-3" />
              重新检查
            </Button>
          ) : null}
        </p>
      ) : null}

      <p className="mt-6 flex items-center gap-1.5 text-[12px] text-faint">
        <FileUp aria-hidden className="h-3.5 w-3.5" />
        数据只在本地 DuckDB 只读沙箱里查询，不会把原始数据整表发给模型。
      </p>
    </div>
  );
}
