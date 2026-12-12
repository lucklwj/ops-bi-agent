import type { EChartsOption } from "echarts";
import type { ChartSpec } from "@/lib/api/types";
import {
  escapeHtml,
  formatAxis,
  formatPeriod,
  formatPeriodFull,
  formatValue,
  type TimeGrain,
} from "@/lib/format";

export const PALETTE = ["#2f6fed", "#14b8a6", "#f59e0b", "#8b5cf6", "#ef4444", "#0ea5e9", "#84cc16", "#ec4899"];

export function isKpi(chart: ChartSpec): boolean {
  return chart.type === "kpi";
}

export function isTable(chart: ChartSpec): boolean {
  return chart.type === "table";
}

function unique(values: string[]): string[] {
  return Array.from(new Set(values));
}

export function buildChartOption(
  chart: ChartSpec,
  columns: string[],
  rows: Array<Array<string | number | null>>,
): EChartsOption | null {
  if (!columns.length || !rows.length) return null;
  if (chart.type === "kpi" || chart.type === "table") return null;

  const xIndex = chart.x ? columns.indexOf(chart.x) : -1;
  const yIndexes = chart.y.map((metric) => columns.indexOf(metric)).filter((index) => index >= 0);
  if (xIndex < 0 || !yIndexes.length) return null;

  const labelFor = (column: string) => chart.labels[column] ?? column;
  const kindFor = (metric: string) => chart.number_format[metric] ?? "number";
  const displayCategory = (value: unknown) =>
    value === null || value === undefined || value === "" ? "（空）" : String(value);
  const grain: TimeGrain | null =
    chart.grain ?? (chart.x === "period" ? "month" : null);
  // Only the synthesized period column is grain-formatted. A real date dimension
  // (e.g. order_date) must keep its day-level values even when a monthly range is set.
  const periodAxis = chart.x === "period" && Boolean(grain);
  const dateDimension =
    !periodAxis && rows.some((row) => /^\d{4}-\d{2}-\d{2}/.test(String(row[xIndex] ?? "")));
  const years = new Set(
    rows
      .map((row) => String(row[xIndex] ?? "").slice(0, 4))
      .filter((year) => /^\d{4}$/.test(year)),
  );
  const sameYear = years.size <= 1;

  if (chart.type === "pie") {
    const metric = chart.y[0];
    const metricIndex = columns.indexOf(metric);
    const kind = kindFor(metric);
    const data = rows
      .filter((row) => typeof row[metricIndex] === "number")
      .map((row) => ({ name: displayCategory(row[xIndex]), value: Number(row[metricIndex]) }));
    return {
      color: PALETTE,
      tooltip: {
        trigger: "item",
        formatter: (params: any) =>
          `${escapeHtml(params.name)}<br/><b>${escapeHtml(formatValue(params.value, kind))}</b>（${params.percent}%）`,
      },
      legend: { bottom: 0, icon: "circle", itemWidth: 8, itemHeight: 8, textStyle: { color: "#475569" } },
      series: [
        {
          type: "pie",
          radius: ["42%", "68%"],
          center: ["50%", "45%"],
          itemStyle: { borderColor: "#fff", borderWidth: 2, borderRadius: 6 },
          label: { formatter: "{b}\n{d}%", color: "#475569", fontSize: 11 },
          data,
        },
      ],
    };
  }

  const seriesField =
    chart.series && chart.series !== chart.x && columns.includes(chart.series) ? chart.series : null;
  const metricBySeries = new Map<string, string>();
  const categoriesRaw = unique(rows.map((row) => displayCategory(row[xIndex])));
  const seriesValues = seriesField
    ? unique(rows.map((row) => displayCategory(row[columns.indexOf(seriesField)])))
    : [];

  function baseSeries(name: string, data: Array<number | null>, withMarkLine: boolean) {
    return {
      name,
      type: chart.type === "line" ? "line" : "bar",
      smooth: false,
      symbolSize: 6,
      showSymbol: rows.length <= 24,
      barMaxWidth: 56,
      itemStyle: { borderRadius: chart.type === "bar" ? [4, 4, 0, 0] : undefined },
      lineStyle: chart.type === "line" ? { width: 2.4 } : undefined,
      areaStyle: chart.type === "line" && yIndexes.length === 1 ? { opacity: 0.08 } : undefined,
      data,
      markLine:
        withMarkLine && chart.annotations?.length
          ? {
              silent: true,
              symbol: "none",
              lineStyle: { type: "dashed", color: "#94a3b8" },
              label: {
                position: "insideEndTop",
                formatter: `均值 ${formatAxis(chart.annotations[0].value, kindFor(chart.y[0]))}`,
                color: "#64748b",
                fontSize: 11,
              },
              data: [{ yAxis: chart.annotations[0].value }],
            }
          : undefined,
    };
  }

  const series: Array<Record<string, unknown>> = [];
  if (seriesField) {
    const seriesIndex = columns.indexOf(seriesField);
    for (const yIndex of yIndexes) {
      const metric = columns[yIndex];
      for (const seriesValue of seriesValues) {
        const lookup = new Map<string, number | null>();
        for (const row of rows) {
          if (displayCategory(row[seriesIndex]) !== seriesValue) continue;
          const value = row[yIndex];
          lookup.set(displayCategory(row[xIndex]), typeof value === "number" ? value : null);
        }
        const name =
          yIndexes.length > 1
            ? `${labelFor(metric)} · ${labelFor(seriesValue)}`
            : labelFor(seriesValue);
        metricBySeries.set(name, metric);
        series.push(baseSeries(name, categoriesRaw.map((category) => lookup.get(category) ?? null), false));
      }
    }
  } else {
    for (const [order, index] of yIndexes.entries()) {
      const metric = chart.y[order] ?? columns[index];
      const name = labelFor(metric);
      metricBySeries.set(name, metric);
      series.push(
        baseSeries(
          name,
          rows.map((row) => (typeof row[index] === "number" ? row[index] : null)),
          order === 0,
        ),
      );
    }
  }

  const axisData = categoriesRaw;

  return {
    color: PALETTE,
    grid: { left: 8, right: 16, top: 24, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: chart.type === "bar" ? "shadow" : "line" },
      formatter: (params: any) => {
        const items = Array.isArray(params) ? params : [params];
        const rawHead = items[0]?.axisValue ?? items[0]?.name ?? "";
        const head =
          periodAxis && grain
            ? formatPeriodFull(rawHead, grain)
            : dateDimension
              ? formatPeriodFull(rawHead, "day")
              : String(rawHead);
        const lines = items.map((item: any) => {
          const metric = metricBySeries.get(item.seriesName) ?? "";
          return `${item.marker}${escapeHtml(item.seriesName)}: <b>${escapeHtml(
            formatValue(item.value, kindFor(metric)),
          )}</b>`;
        });
        return [escapeHtml(head), ...lines].join("<br/>");
      },
    },
    legend:
      series.length > 1
        ? { bottom: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: "#475569" } }
        : undefined,
    xAxis: {
      type: "category",
      data: axisData,
      axisLine: { lineStyle: { color: "#e2e8f0" } },
      axisTick: { show: false },
      axisLabel: {
        color: "#64748b",
        fontSize: 11,
        hideOverlap: true,
        interval: axisData.length > 14 ? Math.floor(axisData.length / 10) : 0,
        rotate: !periodAxis && !dateDimension && categoriesRaw.some((item) => item.length > 10) ? 24 : 0,
        formatter: (value: string) => {
          if (periodAxis && grain) return formatPeriod(value, grain, sameYear);
          if (dateDimension) return formatPeriodFull(value, "day");
          return value;
        },
      },
    },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: "#f1f5f9" } },
      axisLabel: {
        color: "#94a3b8",
        fontSize: 11,
        formatter: (value: number) => formatAxis(value, kindFor(chart.y[0])),
      },
    },
    series: series as EChartsOption["series"],
  };
}
