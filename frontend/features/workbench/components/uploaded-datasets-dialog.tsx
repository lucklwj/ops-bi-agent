"use client";

import { Database } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Skeleton } from "@/components/ui/skeleton";
import { DatasetRow } from "@/features/workbench/components/dataset-row";
import type { Dataset } from "@/lib/api/types";

export function UploadedDatasetsDialog({
  open,
  onClose,
  uploads,
  total,
  hasMore,
  loading,
  busy,
  onSelect,
  onUpdate,
  onDelete,
  onLoadMore,
}: {
  open: boolean;
  onClose: () => void;
  uploads: Dataset[];
  total: number;
  hasMore: boolean;
  loading: boolean;
  busy: boolean;
  onSelect: (dataset: Dataset) => void;
  onUpdate: (dataset: Dataset) => void;
  onDelete?: (dataset: Dataset) => void;
  onLoadMore: () => void;
}) {
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="管理上传数据"
      footer={
        <Button variant="ghost" onClick={onClose}>
          关闭
        </Button>
      }
    >
      <div className="space-y-3">
        <p className="text-[12.5px] leading-relaxed text-muted">
          首页只保留内置数据源；已上传的数据集集中在这里打开、更新、删除或继续提问。
        </p>
        {uploads.length ? (
          <div className="overflow-hidden rounded-[14px] border border-line bg-surface">
            {uploads.map((dataset) => (
              <DatasetRow
                key={dataset.id}
                dataset={dataset}
                busy={busy}
                onSelect={(item) => {
                  onClose();
                  onSelect(item);
                }}
                onUpdate={(item) => {
                  onClose();
                  onUpdate(item);
                }}
                onDelete={
                  onDelete
                    ? (item) => {
                        onClose();
                        onDelete(item);
                      }
                    : undefined
                }
              />
            ))}
          </div>
        ) : loading ? (
          <div className="space-y-2" aria-busy="true" aria-label="正在加载上传数据">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-16 w-full" />
            ))}
          </div>
        ) : (
          <EmptyState
            title="还没有上传数据"
            description="导入 CSV / Excel 后，会在这里保留入口。"
            icon={<Database aria-hidden className="h-5 w-5" />}
          />
        )}
        {hasMore ? (
          <div className="flex items-center justify-center gap-3">
            <span className="text-[11.5px] text-faint">
              已加载 {uploads.length} / {total} 个上传数据集
            </span>
            <Button
              variant="ghost"
              onClick={onLoadMore}
              disabled={loading || busy}
              className="min-h-8 px-2.5 text-[12px]"
            >
              {loading ? "正在加载…" : "加载更多"}
            </Button>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}
