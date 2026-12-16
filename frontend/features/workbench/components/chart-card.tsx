"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo } from "react";
import { buildChartOption, isKpi, isTable } from "@/lib/charts/option";
import { formatValue } from "@/lib/format";
import type { ChartSpec } from "@/lib/api/types";
import type { ChartCapture } from "@/components/charts/echart";
import { Skeleton } from "@/components/ui/skeleton";

const EChart = dynamic(() => import("@/components/charts/echart"), {
  ssr: false,
  loading: () => <Skeleton className="h-[320px] w-full" />,
});

export function ChartCard({
  chart,
  columns,
  rows,
  hideTitle = false,
  onCaptureReady,
}: {
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
  hideTitle?: boolean;
  onCaptureReady?: (capture: ChartCapture | null) => void;
}) {
  const option = useMemo(() => buildChartOption(chart, columns, rows), [chart, columns, rows]);

  useEffect(() => {
    if (!option || isKpi(chart) || isTable(chart)) {
      onCaptureReady?.(null);
    }
  }, [chart, option, onCaptureReady]);

  if (!columns.length || !rows.length) {
    return <p className="py-8 text-center text-sm text-muted">没有可渲染的数据</p>;
  }

  const header = <ChartHeader chart={chart} hideTitle={hideTitle} />;

  if (isKpi(chart)) {
    return (
      <div>
        {header}
        <div className="grid gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
          {chart.y.map((metric) => {
            const index = columns.indexOf(metric);
            const value = index >= 0 ? rows[0][index] : null;
            return (
              <div key={metric} className="rounded-[12px] border border-line bg-surface px-4 py-3">
                <div className="text-[12px] text-muted">{chart.labels[metric] ?? metric}</div>
                <div className="mt-0.5 text-2xl font-bold tracking-tight">
                  {formatValue(value, chart.number_format[metric])}
                </div>
                {chart.number_format[metric] !== "percent" && chart.unit ? (
                  <div className="text-[11px] text-faint">单位：{chart.unit}</div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  if (isTable(chart)) {
    return (
      <div>
        {header}
        <DataTable chart={chart} columns={columns} rows={rows} />
      </div>
    );
  }

  return (
    <div>
      {header}
      {option ? (
        <EChart
          option={option}
          label={`${chart.title ?? "分析结果"}图表`}
          className="h-[300px] w-full md:h-[340px]"
          onCaptureReady={onCaptureReady}
        />
      ) : (
        <p className="py-8 text-center text-sm text-muted">图表配置不完整，已保留数据表</p>
      )}
      {chart.type === "pie" ? <p className="text-[12px] text-faint">共 {rows.length} 个分组</p> : null}
    </div>
  );
}

function ChartHeader({ chart, hideTitle }: { chart: ChartSpec; hideTitle: boolean }) {
  const percentOnly = chart.y.length > 0 && chart.y.every((metric) => chart.number_format[metric] === "percent");
  return (
    <div className="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-1">
      {hideTitle ? null : <h3 className="text-[15px] font-semibold">{chart.title ?? "分析结果"}</h3>}
      {chart.unit && !percentOnly ? <span className="text-[12px] text-muted">单位：{chart.unit}</span> : null}
      {chart.note ? <span className="ml-auto text-[11.5px] text-faint">{chart.note}</span> : null}
    </div>
  );
}

export function DataTable({
  chart,
  columns,
  rows,
}: {
  chart: ChartSpec;
  columns: string[];
  rows: Array<Array<string | number | null>>;
}) {
  return (
    <div className="max-h-[340px] overflow-auto rounded-[12px] border border-line bg-surface">
      <table className="w-full border-collapse text-[12.5px]">
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column}
                scope="col"
                className="sticky top-0 z-10 border-b border-line bg-surface-muted px-3 py-2 text-left font-semibold text-muted"
              >
                {chart.labels[column] ?? column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, 80).map((row, rowIndex) => (
            <tr key={rowIndex} className="hover:bg-primary-soft/40">
              {row.map((cell, cellIndex) => {
                const column = columns[cellIndex];
                const isNumber = typeof cell === "number";
                const isDelta = chart.analysis_kind === "period_compare" && (column === "qoq" || column === "yoy") && isNumber;
                const deltaClass = isDelta
                  ? cell > 0
                    ? "text-success"
                    : cell < 0
                      ? "text-danger"
                      : "text-muted"
                  : "";
                const prefix = isDelta ? (cell > 0 ? "▲ " : cell < 0 ? "▼ " : "") : "";
                return (
                  <td
                    key={cellIndex}
                    className={`border-b border-line/60 px-3 py-1.5 whitespace-nowrap ${
                      isNumber ? "text-right tabular-nums" : ""
                    } ${deltaClass}`}
                  >
                    {isNumber ? `${prefix}${formatValue(cell, chart.number_format[column])}` : (cell ?? "—")}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
