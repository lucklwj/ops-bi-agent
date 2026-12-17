"use client";

import { ArrowUpRight, Database } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { Dataset } from "@/lib/api/types";

const CAPABILITY_LABELS: Record<string, string> = {
  time_series: "时间序列",
  transaction_grain: "交易明细",
  customer_level: "客户级",
  returns: "含退货",
  category: "品类",
  rfm: "RFM 分层",
  cohort: "留存",
  upload: "上传",
};

export function DatasetRow({
  dataset,
  busy,
  onSelect,
  onUpdate,
  onDelete,
}: {
  dataset: Dataset;
  busy: boolean;
  onSelect: (dataset: Dataset) => void;
  onUpdate?: (dataset: Dataset) => void;
  onDelete?: (dataset: Dataset) => void;
}) {
  const capabilities = Object.entries(dataset.capabilities)
    .filter(([key, value]) => Boolean(value) && key !== "upload")
    .slice(0, 3);

  return (
    <div className="flex items-stretch gap-0 border-b border-line last:border-b-0">
      <button
        type="button"
        disabled={!dataset.ready || busy}
        onClick={() => dataset.ready && onSelect(dataset)}
        aria-label={`打开数据集：${dataset.name}`}
        className="group flex min-h-[68px] min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-60"
      >
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] border border-line bg-surface text-muted transition-colors group-hover:border-primary-border group-hover:text-primary">
          <Database aria-hidden className="h-4 w-4" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate text-[13.5px] font-medium text-ink">{dataset.name}</span>
            {dataset.id.startsWith("up_") ? (
              <Badge tone="neutral" className="shrink-0 px-1.5 py-0 text-[10px]">
                上传
              </Badge>
            ) : null}
            {dataset.ready ? (
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-success" aria-label="就绪" />
            ) : (
              <Badge tone="warning" className="shrink-0 px-1.5 py-0 text-[10px]">
                未就绪
              </Badge>
            )}
          </span>
          <span className="mt-0.5 block truncate text-[11.5px] text-muted">
            {dataset.subtitle || "上传数据集"}
          </span>
          <span className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-faint">
            <span>{dataset.rows.toLocaleString("zh-CN")} 行</span>
            {dataset.anchor ? <span>· 截至 {dataset.anchor}</span> : null}
            {capabilities.map(([key, value]) => (
              <span key={key} className="rounded-full border border-line px-1.5 py-0 text-[10px]">
                {CAPABILITY_LABELS[key] ?? key}
                {value === "cohort" ? "（注册）" : ""}
              </span>
            ))}
          </span>
        </span>
        <ArrowUpRight
          aria-hidden
          className="h-4 w-4 shrink-0 text-faint opacity-0 transition-opacity group-hover:opacity-100"
        />
      </button>
      {dataset.id.startsWith("up_") && (onUpdate || onDelete) ? (
        <div className="flex items-center gap-0.5 border-l border-line px-1.5">
          {onUpdate ? (
            <Button
              variant="ghost"
              onClick={() => onUpdate(dataset)}
              disabled={busy}
              aria-label={`更新数据：${dataset.name}`}
              className="min-h-9 px-2 text-[11.5px]"
            >
              更新数据
            </Button>
          ) : null}
          {onDelete ? (
            <Button
              variant="ghost"
              onClick={() => onDelete(dataset)}
              disabled={busy}
              aria-label={`删除数据集：${dataset.name}`}
              className="min-h-9 px-2 text-[11.5px] text-danger hover:bg-danger-soft hover:text-danger"
            >
              删除
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
