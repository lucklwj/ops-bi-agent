import { AlertTriangle } from "lucide-react";
import type { Dataset } from "@/lib/api/types";

export function DatasetSummary({ dataset }: { dataset: Dataset }) {
  return (
    <div>
      <h3 className="text-[16px] font-semibold">{dataset.name}</h3>
      <p className="mt-0.5 text-[12.5px] text-muted">{dataset.subtitle}</p>
      <dl className="mt-2.5 grid grid-cols-[76px_1fr] gap-x-2.5 gap-y-1 text-[12.5px]">
        <dt className="text-muted">行 × 列</dt>
        <dd>
          {dataset.rows.toLocaleString("zh-CN")} × {dataset.columns.length}
        </dd>
        <dt className="text-muted">数据截至</dt>
        <dd>{dataset.anchor ?? "—"}</dd>
        <dt className="text-muted">粒度</dt>
        <dd>{dataset.grain || "—"}</dd>
        <dt className="text-muted">来源</dt>
        <dd className="text-[11.5px]">{dataset.source || "—"}</dd>
      </dl>
      {dataset.traps.length ? (
        <div className="mt-3 rounded-xl border border-warning-border bg-warning-soft px-3 py-2.5 text-[12px] text-warning">
          <p className="flex items-center gap-1.5 font-semibold">
            <AlertTriangle aria-hidden className="h-3.5 w-3.5" />
            口径提醒
          </p>
          <ul className="mt-1 list-disc space-y-0.5 pr-1 pl-4">
            {dataset.traps.slice(0, 4).map((trap) => (
              <li key={trap}>{trap}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

export function ProfilePanel({
  dataset,
  highlightField,
}: {
  dataset: Dataset;
  highlightField?: string;
}) {
  return (
    <div className="px-4 pb-4">
      <div className="max-h-[240px] overflow-auto">
        {dataset.columns.map((column) => (
          <div
            key={column.name}
            className={`flex items-center gap-2 border-b border-dashed border-line/70 py-1 text-[12.5px] last:border-0 ${
              column.name === highlightField ? "bg-primary-soft" : ""
            }`}
          >
            <code className="font-mono text-[11.5px] text-ink-soft">{column.name}</code>
            <span className="ml-auto text-muted">{column.label}</span>
            {column.is_constant ? (
              <span className="text-[11px] text-warning">常量</span>
            ) : column.null_ratio > 0 ? (
              <span className="text-[11px] text-warning">缺失 {(column.null_ratio * 100).toFixed(1)}%</span>
            ) : null}
          </div>
        ))}
      </div>
    </div>
  );
}
