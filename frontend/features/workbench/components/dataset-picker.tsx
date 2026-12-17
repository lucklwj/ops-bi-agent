"use client";

import { useRef, useState, type ReactNode } from "react";
import { Database, FileUp, UploadCloud } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Skeleton } from "@/components/ui/skeleton";
import { DatasetRow } from "@/features/workbench/components/dataset-row";
import { HomeAsk } from "@/features/workbench/components/home-ask";
import { UploadedDatasetsDialog } from "@/features/workbench/components/uploaded-datasets-dialog";
import type { Dataset } from "@/lib/api/types";

export function DatasetPicker({
  datasets,
  loading,
  error,
  busy,
  onRetry,
  onSelect,
  onAsk,
  onUpload,
  onUpdate,
  onDelete,
  pending,
  uploadsTotal = 0,
  uploadsHasMore = false,
  uploadsLoading = false,
  onLoadMore,
}: {
  datasets: Dataset[];
  loading: boolean;
  error: string;
  busy: boolean;
  onRetry: () => void;
  onSelect: (dataset: Dataset) => void;
  onAsk: (dataset: Dataset, question: string) => void | Promise<void>;
  onUpload: (files: File[]) => void;
  onUpdate?: (dataset: Dataset) => void;
  onDelete?: (dataset: Dataset) => void;
  pending?: ReactNode;
  uploadsTotal?: number;
  uploadsHasMore?: boolean;
  uploadsLoading?: boolean;
  onLoadMore?: () => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const builtin = datasets.filter((dataset) => !dataset.id.startsWith("up_"));
  const uploads = datasets.filter((dataset) => dataset.id.startsWith("up_"));

  function handleFiles(files: FileList | null) {
    const list = files ? Array.from(files) : [];
    if (list.length) onUpload(list);
    if (inputRef.current) inputRef.current.value = "";
  }

  return (
    <div className="mx-auto w-full max-w-[1040px]">
      <HomeAsk datasets={datasets} busy={busy} onAsk={onAsk} />

      {pending}

      {loading && datasets.length === 0 ? (
        <div className="mx-auto mt-10 max-w-[820px] space-y-3" aria-busy="true" aria-live="polite">
          <span className="sr-only">正在加载数据集</span>
          {[0, 1, 2].map((index) => (
            <Skeleton key={index} className="h-16 w-full" />
          ))}
        </div>
      ) : error ? (
        <div className="mx-auto mt-10 max-w-[820px]">
          <ErrorState title="数据集加载失败" message={error} onRetry={onRetry} />
        </div>
      ) : datasets.length === 0 ? (
        <div className="mx-auto mt-10 max-w-[820px]">
          <EmptyState
            title="还没有可用的数据源"
            description="运行 scripts/fetch_datasets.py 与 prepare_datasets.py 准备内置数据，或导入自己的 CSV。"
            icon={<Database aria-hidden className="h-5 w-5" />}
          />
        </div>
      ) : (
        <section aria-label="数据源" className="mx-auto mt-12 w-full max-w-[820px]">
          <div className="mb-3 flex items-end gap-3 px-1">
            <div>
              <h2 className="text-[16px] font-semibold tracking-[-0.02em]">数据源</h2>
              <p className="mt-0.5 text-[12px] text-muted">
                选择一份数据开始新的分析，或导入自己的文件。
              </p>
            </div>
            {uploadsTotal > 0 ? (
              <Button
                variant="ghost"
                onClick={() => setManageOpen(true)}
                title={`管理上传数据（${uploadsTotal}）`}
                className="ml-auto min-h-8 shrink-0 px-2.5 text-[12px]"
              >
                管理上传数据
              </Button>
            ) : null}
          </div>

          {builtin.length ? (
            <div className="overflow-hidden rounded-[14px] border border-line bg-surface">
              {builtin.map((dataset) => (
                <DatasetRow
                  key={dataset.id}
                  dataset={dataset}
                  busy={busy}
                  onSelect={onSelect}
                  onUpdate={onUpdate}
                />
              ))}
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
            className={`mt-6 flex min-h-24 cursor-pointer items-center gap-3 rounded-[14px] border border-dashed bg-surface px-4 py-4 transition-colors ${
              dragging ? "border-primary bg-primary-soft" : "border-line-strong hover:border-primary-border"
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
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-[10px] bg-surface-muted text-muted">
              <UploadCloud aria-hidden className="h-5 w-5" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block text-[13px] font-medium text-ink">
                {busy ? "正在解析…" : "导入 CSV / Excel"}
              </span>
              <span className="mt-0.5 block text-[11.5px] text-muted">
                拖入或点击上传 · UTF-8 / GBK · ≤50MB · 一次选中多个文件可创建多表项目
              </span>
            </span>
            <FileUp aria-hidden className="hidden h-4 w-4 shrink-0 text-faint sm:block" />
          </label>

          <p className="mt-5 flex items-center gap-1.5 text-[11.5px] text-faint">
            <FileUp aria-hidden className="h-3.5 w-3.5" />
            数据只在本地 DuckDB 只读沙箱里查询，不会把原始数据整表发给模型。
          </p>
        </section>
      )}

      <UploadedDatasetsDialog
        open={manageOpen}
        onClose={() => setManageOpen(false)}
        uploads={uploads}
        total={uploadsTotal || uploads.length}
        hasMore={uploadsHasMore}
        loading={uploadsLoading}
        busy={busy}
        onSelect={onSelect}
        onUpdate={onUpdate ?? (() => {})}
        onDelete={onDelete}
        onLoadMore={onLoadMore ?? (() => {})}
      />
    </div>
  );
}
