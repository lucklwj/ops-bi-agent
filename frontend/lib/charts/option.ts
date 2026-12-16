import type { EChartsOption } from "echarts";
import type { ChartSpec } from "@/lib/api/types";
import { CHART_COLORS, CHART_PALETTE } from "@/lib/charts/palette";
import {
  escapeHtml,
  formatAxis,
  formatPeriod,
  formatPeriodFull,
  formatValue,
  type TimeGrain,
} from "@/lib/format";

export const PALETTE = CHART_PALETTE;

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

  if (chart.type === "funnel") {
    const stepIndex = columns.indexOf("step");
    const valueIndex = columns.indexOf("entities");
    if (stepIndex < 0 || valueIndex < 0) return null;
    const data = rows.map((row) => ({ name: String(row[stepIndex] ?? ""), value: Number(row[valueIndex] ?? 0) }));
    return {
      color: PALETTE,
      tooltip: { trigger: "item", formatter: "{b}: {c}" },
      series: [
        {
          type: "funnel",
          left: "8%",
          right: "8%",
          top: 24,
          bottom: 24,
          sort: "none",
          label: { show: true, position: "inside", formatter: "{b}  {c}" },
          data,
        },
      ],
    };
  }

  if (chart.type === "heatmap") {
    const xIndex = chart.x ? columns.indexOf(chart.x) : 0;
    const yColumns = chart.y.filter((column) => columns.includes(column));
    if (xIndex < 0 || !yColumns.length) return null;
    const cohorts = Array.from(new Set(rows.map((row) => String(row[xIndex] ?? ""))));
    const data: Array<[number, number, number]> = [];
    const max = 1;
    for (const row of rows) {
      const x = cohorts.indexOf(String(row[xIndex] ?? ""));
      yColumns.forEach((column, y) => {
        const value = row[columns.indexOf(column)];
        if (typeof value === "number") data.push([x, y, value]);
      });
    }
    return {
      color: PALETTE,
      tooltip: {
        formatter: (params: any) =>
          `${escapeHtml(cohorts[params.value[0]] ?? "")}<br/>${escapeHtml(
            chart.labels[yColumns[params.value[1]]] ?? yColumns[params.value[1]],
          )}: ${escapeHtml(formatValue(params.value[2], "percent"))}`,
      },
      grid: { left: 12, right: 24, top: 20, bottom: 20, containLabel: true },
      xAxis: {
        type: "category",
        data: cohorts,
        axisLabel: { color: CHART_COLORS.axis, fontSize: 11, rotate: cohorts.length > 8 ? 30 : 0 },
      },
      yAxis: {
        type: "category",
        data: yColumns.map((column) => chart.labels[column] ?? column),
        axisLabel: { color: CHART_COLORS.axis, fontSize: 11 },
      },
      visualMap: {
        min: 0,
        max,
        calculable: false,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        itemWidth: 10,
        inRange: { color: [...CHART_COLORS.heat] },
        text: ["100%", "0%"],
      },
      series: [{ type: "heatmap", data, label: { show: rows.length <= 60, formatter: (p: any) => formatValue(p.value[2], "percent") } }],
    } as EChartsOption;
  }

  if (chart.type === "pareto") {
    const dimIndex = chart.x ? columns.indexOf(chart.x) : columns.indexOf("dimension");
    const metricIndex = columns.indexOf("metric");
    const cumulativeIndex = columns.indexOf("cumulative_share");
    if (dimIndex < 0 || metricIndex < 0) return null;
    const categories = rows.map((row) => String(row[dimIndex] ?? ""));
    const metricKind = chart.number_format.metric ?? "number";
    return {
      color: PALETTE,
      tooltip: { trigger: "axis" },
      legend: { bottom: 0, textStyle: { color: CHART_COLORS.text } },
      grid: { left: 12, right: 56, top: 28, bottom: 32, containLabel: true },
      xAxis: {
        type: "category",
        data: categories,
        axisLabel: { color: CHART_COLORS.axis, fontSize: 11, rotate: categories.length > 8 ? 30 : 0 },
      },
      yAxis: [
        {
          type: "value",
          axisLabel: { color: CHART_COLORS.axisMuted, fontSize: 11, formatter: (value: number) => formatAxis(value, metricKind) },
          splitLine: { lineStyle: { color: CHART_COLORS.grid } },
        },
        {
          type: "value",
          min: 0,
          max: 1,
          axisLabel: { color: CHART_COLORS.axisMuted, fontSize: 11, formatter: (value: number) => formatAxis(value, "percent") },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: chart.labels.metric ?? "指标",
          type: "bar",
          data: rows.map((row) => Number(row[metricIndex] ?? 0)),
          barMaxWidth: 40,
          itemStyle: { borderRadius: [4, 4, 0, 0] },
        },
        {
          name: chart.labels.cumulative_share ?? "累计占比",
          type: "line",
          yAxisIndex: 1,
          data: cumulativeIndex >= 0 ? rows.map((row) => Number(row[cumulativeIndex] ?? 0)) : [],
          symbolSize: 5,
          lineStyle: { width: 2.2 },
          markLine: cumulativeIndex >= 0
            ? { silent: true, symbol: "none", data: [{ yAxis: 0.8 }], label: { formatter: "80%", color: CHART_COLORS.axis } }
            : undefined,
        },
      ],
    } as EChartsOption;
  }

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
      legend: { bottom: 0, icon: "circle", itemWidth: 8, itemHeight: 8, textStyle: { color: CHART_COLORS.text } },
      series: [
        {
          type: "pie",
          radius: ["42%", "68%"],
          center: ["50%", "45%"],
          itemStyle: { borderColor: CHART_COLORS.surface, borderWidth: 2, borderRadius: 6 },
          label: { formatter: "{b}\n{d}%", color: CHART_COLORS.text, fontSize: 11 },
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
              lineStyle: { type: "dashed", color: CHART_COLORS.axisMuted },
              label: {
                position: "insideEndTop",
                formatter: `均值 ${formatAxis(chart.annotations[0].value, kindFor(chart.y[0]))}`,
                color: CHART_COLORS.axis,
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
        ? { bottom: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: CHART_COLORS.text } }
        : undefined,
    xAxis: {
      type: "category",
      data: axisData,
      axisLine: { lineStyle: { color: CHART_COLORS.axisLine } },
      axisTick: { show: false },
      axisLabel: {
        color: CHART_COLORS.axis,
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
      splitLine: { lineStyle: { color: CHART_COLORS.grid } },
      axisLabel: {
        color: CHART_COLORS.axisMuted,
        fontSize: 11,
        formatter: (value: number) => formatAxis(value, kindFor(chart.y[0])),
      },
    },
    series: series as EChartsOption["series"],
  };
}
