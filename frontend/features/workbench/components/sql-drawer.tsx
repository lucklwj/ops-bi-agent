"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { DataTable } from "@/features/workbench/components/chart-card";
import type { ChartPayload } from "@/lib/api/types";

interface SpecShape {
  metrics?: string[];
  dimensions?: string[];
  filters?: Array<{ field: string; op: string; value: unknown }>;
  assumptions?: string[];
  time?: { range?: { start?: string; end?: string }; relative?: string; grain?: string };
}

export function SqlDrawer({ chart, onClose }: { chart: ChartPayload; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const spec = (chart.spec ?? {}) as SpecShape;

  async function copy() {
    try {
      await navigator.clipboard.writeText(chart.sql);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title="查看 SQL 与数据明细"
      wide
      footer={
        <>
          <Button onClick={copy}>
            {copied ? <Check aria-hidden className="h-3.5 w-3.5" /> : <Copy aria-hidden className="h-3.5 w-3.5" />}
            {copied ? "已复制" : "复制 SQL"}
          </Button>
          <Button variant="primary" onClick={onClose}>
            关闭
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <section>
          <h3 className="mb-1.5 text-[12px] text-muted">本次口径</h3>
          <div className="flex flex-wrap gap-1.5">
            {(spec.metrics ?? []).map((metric) => (
              <span
                key={metric}
                className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
              >
                指标 · {chart.chart.labels[metric] ?? metric}
              </span>
            ))}
            {(spec.dimensions ?? []).map((dimension) => (
              <span
                key={dimension}
                className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
              >
                维度 · {chart.chart.labels[dimension] ?? dimension}
              </span>
            ))}
            {spec.time?.range?.start ? (
              <span className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]">
                区间 · {spec.time.range.start} ~ {spec.time.range.end}
              </span>
            ) : null}
            {(spec.filters ?? []).map((filter, index) => (
              <span
                key={index}
                className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
              >
                过滤 · {filter.field} {filter.op} {filter.value === null ? "" : String(filter.value)}
              </span>
            ))}
            {(spec.assumptions ?? []).map((assumption, index) => (
              <span
                key={`assumption-${index}`}
                className="rounded-full border border-[#fde68a] bg-warning-soft px-2 py-0.5 text-[11.5px] text-warning"
              >
                说明 · {assumption}
              </span>
            ))}
          </div>
        </section>

        <section>
          <h3 className="mb-1.5 text-[12px] text-muted">只读 SQL（与实际执行完全一致）</h3>
          <pre className="overflow-auto rounded-xl bg-[#0f172a] px-4 py-3 font-mono text-[12px] leading-7 whitespace-pre-wrap break-words text-slate-200">
            {chart.sql}
          </pre>
        </section>

        <section>
          <h3 className="mb-1.5 text-[12px] text-muted">数据明细（{chart.row_count} 行）</h3>
          <DataTable chart={chart.chart} columns={chart.columns} rows={chart.rows} />
        </section>

        <p className="text-[11.5px] text-faint">图表、SQL 与明细来自同一次查询，因此口径可以逐行核对。</p>
      </div>
    </Dialog>
  );
}
