"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { DataTable } from "@/features/workbench/components/chart-card";
import type { ChartSpec, ChartPayload } from "@/lib/api/types";

interface SpecShape {
  metrics?: string[];
  dimensions?: string[];
  filters?: Array<{ field: string; op: string; value: unknown }>;
  assumptions?: string[];
  time?: { range?: { start?: string; end?: string }; relative?: string; grain?: string };
}

export function SqlDrawer({
  chart,
  onClose,
  initialStepId,
}: {
  chart: ChartPayload;
  onClose: () => void;
  initialStepId?: string;
}) {
  const steps = chart.steps ?? [];
  const [activeId, setActiveId] = useState<string | null>(
    steps.find((step) => step.step_id === initialStepId)?.step_id ??
      (steps.length ? steps[steps.length - 1].step_id : null),
  );
  const [copied, setCopied] = useState(false);
  const active = steps.find((step) => step.step_id === activeId) ?? null;
  const spec = ((active?.spec ?? chart.spec) ?? {}) as SpecShape;
  const chartSpec: ChartSpec = active?.chart ?? chart.chart;
  const sql = active?.sql ?? chart.sql;
  const columns = active?.columns ?? chart.columns;
  const rows = active?.rows ?? chart.rows;
  const rowCount = active?.row_count ?? chart.row_count;

  async function copy() {
    try {
      await navigator.clipboard.writeText(sql);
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
        {steps.length > 1 ? (
          <div role="tablist" aria-label="分析步骤" className="flex flex-wrap gap-1.5">
            {steps.map((step) => (
              <button
                key={step.step_id}
                type="button"
                role="tab"
                aria-selected={step.step_id === activeId}
                onClick={() => setActiveId(step.step_id)}
                className={`min-h-9 rounded-lg border px-2.5 text-[12px] font-semibold ${
                  step.step_id === activeId
                    ? "border-primary bg-primary-soft text-primary"
                    : "border-line bg-surface text-muted hover:text-ink"
                }`}
              >
                步骤 {step.index} · {step.title}
              </button>
            ))}
          </div>
        ) : null}

        <section>
          <h3 className="mb-1.5 text-[12px] text-muted">本次口径</h3>
          <div className="flex flex-wrap gap-1.5">
            {(spec.metrics ?? []).map((metric) => (
              <span
                key={metric}
                className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
              >
                指标 · {chartSpec.labels[metric] ?? metric}
              </span>
            ))}
            {(spec.dimensions ?? []).map((dimension) => (
              <span
                key={dimension}
                className="rounded-full border border-line bg-surface-muted px-2 py-0.5 text-[11.5px]"
              >
                维度 · {chartSpec.labels[dimension] ?? dimension}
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
            {sql}
          </pre>
        </section>

        <section>
          <h3 className="mb-1.5 text-[12px] text-muted">数据明细（{rowCount} 行）</h3>
          <DataTable chart={chartSpec} columns={columns} rows={rows} />
        </section>

        <p className="text-[11.5px] text-faint">
          图表、SQL 与明细来自同一次查询；多步分析可切换步骤逐段核对。
        </p>
      </div>
    </Dialog>
  );
}
