import type { EChartsOption } from "echarts";
import type { ChartSpec } from "@/lib/api/types";
import { formatAxis, formatTimeLabel, formatValue } from "@/lib/format";

export const PALETTE = ["#2f6fed", "#14b8a6", "#f59e0b", "#8b5cf6", "#ef4444", "#0ea5e9", "#84cc16", "#ec4899"];

export function isKpi(chart: ChartSpec): boolean {
  return chart.type === "kpi";
}

export function isTable(chart: ChartSpec): boolean {
  return chart.type === "table";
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
  const isTimeAxis = chart.x === "period" || /date|month|period/i.test(chart.x ?? "");

  if (chart.type === "pie") {
    const metric = chart.y[0];
    const metricIndex = columns.indexOf(metric);
    const kind = kindFor(metric);
    const data = rows
      .filter((row) => typeof row[metricIndex] === "number")
      .map((row) => ({ name: String(row[xIndex] ?? ""), value: Number(row[metricIndex]) }));
    return {
      color: PALETTE,
      tooltip: {
        trigger: "item",
        formatter: (params: any) =>
          `${params.name}<br/><b>${formatValue(params.value, kind)}</b>（${params.percent}%）`,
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

  const categories = rows.map((row) => String(row[xIndex] ?? ""));
  const timeLabels = categories.map((item) => formatTimeLabel(item));
  const sameYear = new Set(timeLabels.map((label) => label.slice(0, 4))).size === 1;
  const axisData = isTimeAxis ? timeLabels : categories;

  const series = yIndexes.map((index, order) => {
    const metric = chart.y[order] ?? columns[index];
    const kind = kindFor(metric);
    return {
      name: labelFor(metric),
      type: chart.type === "line" ? "line" : "bar",
      smooth: false,
      symbolSize: 6,
      showSymbol: rows.length <= 24,
      barMaxWidth: 56,
      itemStyle: { borderRadius: chart.type === "bar" ? [4, 4, 0, 0] : undefined },
      lineStyle: chart.type === "line" ? { width: 2.4 } : undefined,
      areaStyle: chart.type === "line" && yIndexes.length === 1 ? { opacity: 0.08 } : undefined,
      data: rows.map((row) => (typeof row[index] === "number" ? row[index] : null)),
      markLine:
        order === 0 && chart.annotations?.length
          ? {
              silent: true,
              symbol: "none",
              lineStyle: { type: "dashed", color: "#94a3b8" },
              label: {
                position: "insideEndTop",
                formatter: `均值 ${formatAxis(chart.annotations[0].value, kind)}`,
                color: "#64748b",
                fontSize: 11,
              },
              data: [{ yAxis: chart.annotations[0].value }],
            }
          : undefined,
    };
  });

  return {
    color: PALETTE,
    grid: { left: 8, right: 16, top: 24, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: chart.type === "bar" ? "shadow" : "line" },
      formatter: (params: any) => {
        const items = Array.isArray(params) ? params : [params];
        const head = items[0]?.axisValueLabel ?? items[0]?.name ?? "";
        const lines = items.map((item: any) => {
          const metric = chart.y[item.seriesIndex] ?? "";
          return `${item.marker}${item.seriesName}: <b>${formatValue(item.value, kindFor(metric))}</b>`;
        });
        return [head, ...lines].join("<br/>");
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
        rotate: !isTimeAxis && categories.some((item) => item.length > 10) ? 24 : 0,
        formatter: (value: string) => {
          if (!isTimeAxis) return value;
          return sameYear ? `${Number(value.slice(5, 7))}月` : value.slice(2);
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
