import { describe, expect, it } from "vitest";
import { buildChartOption } from "@/lib/charts/option";
import type { ChartSpec } from "@/lib/api/types";

const base: ChartSpec = {
  type: "bar",
  x: "channel",
  y: ["orders"],
  series: null,
  title: "订单数",
  number_format: { orders: "integer" },
  labels: { channel: "渠道", orders: "订单数" },
  unit: "美元",
  note: null,
};

describe("buildChartOption", () => {
  it("maps a bar chart to a category axis and one series", () => {
    const option = buildChartOption(base, ["channel", "orders"], [
      ["抖音", 12],
      ["搜索", 9],
    ]);
    expect(option).not.toBeNull();
    const series = option!.series as any[];
    expect(series[0].type).toBe("bar");
    expect(series[0].name).toBe("订单数");
    expect(series[0].data).toEqual([12, 9]);
    expect((option!.xAxis as any).data).toEqual(["抖音", "搜索"]);
  });

  it("renders funnel, heatmap and pareto primitives", () => {
    const funnel = buildChartOption(
      { ...base, type: "funnel", x: "step", y: ["entities"], number_format: { entities: "integer" } },
      ["step_order", "step", "entities"],
      [[1, "visit", 3], [2, "cart", 2]],
    );
    expect((funnel!.series as any[])[0].type).toBe("funnel");
    const heatmap = buildChartOption(
      {
        ...base,
        type: "heatmap",
        x: "cohort",
        y: ["retention_1", "retention_2"],
        labels: { cohort: "队列", retention_1: "第 1 期", retention_2: "第 2 期" },
      },
      ["cohort", "retention_1", "retention_2"],
      [["2026-01-01", 0.5, 0.3]],
    );
    expect((heatmap!.series as any[])[0].type).toBe("heatmap");
    const pareto = buildChartOption(
      { ...base, type: "pareto", x: "dimension", y: ["metric"], labels: { metric: "金额", cumulative_share: "累计" } },
      ["dimension", "metric", "cumulative_share"],
      [["a", 80, 0.8], ["b", 20, 1]],
    );
    expect((pareto!.series as any[]).map((item) => item.type)).toEqual(["bar", "line"]);
  });

  it("returns null for kpi and table charts", () => {
    expect(buildChartOption({ ...base, type: "kpi" }, ["channel", "orders"], [["抖音", 1]])).toBeNull();
    expect(buildChartOption({ ...base, type: "table" }, ["channel", "orders"], [["抖音", 1]])).toBeNull();
  });

  it("adds an average mark line when the compiler provided an annotation", () => {
    const option = buildChartOption(
      { ...base, annotations: [{ kind: "avg_line", value: 10 }] },
      ["channel", "orders"],
      [
        ["抖音", 12],
        ["搜索", 8],
      ],
    );
    const series = option!.series as any[];
    expect(series[0].markLine.data[0].yAxis).toBe(10);
  });

  it("formats month periods while keeping raw axis values for tooltips", () => {
    const option = buildChartOption(
      { ...base, type: "line", x: "period", labels: { period: "期间" } },
      ["period", "orders"],
      [
        ["2011-01-01 00:00:00", 10],
        ["2011-02-01 00:00:00", 20],
      ],
    );
    expect((option!.xAxis as any).data).toEqual([
      "2011-01-01 00:00:00",
      "2011-02-01 00:00:00",
    ]);
    const formatter = (option!.xAxis as any).axisLabel.formatter;
    expect(formatter("2011-01-01 00:00:00")).toBe("1月");

    const html = (option!.tooltip as any).formatter([
      { axisValue: "2011-01-01 00:00:00", seriesName: "订单数", value: 10, marker: "" },
    ]);
    expect(html).toContain("2011-01");
  });

  it("keeps day-level labels when the query grain is day", () => {
    const option = buildChartOption(
      { ...base, type: "line", x: "period", grain: "day", labels: { period: "日期" } },
      ["period", "orders"],
      [
        ["2011-12-01 00:00:00", 10],
        ["2011-12-02 00:00:00", 20],
      ],
    );
    const formatter = (option!.xAxis as any).axisLabel.formatter;
    expect(formatter("2011-12-01 00:00:00")).toBe("12/1");
    expect(formatter("2011-12-02 00:00:00")).toBe("12/2");
  });

  it("keeps year-level labels when the query grain is year", () => {
    const option = buildChartOption(
      { ...base, type: "bar", x: "period", grain: "year", labels: { period: "年份" } },
      ["period", "orders"],
      [
        ["2011-01-01 00:00:00", 10],
        ["2012-01-01 00:00:00", 20],
      ],
    );
    const formatter = (option!.xAxis as any).axisLabel.formatter;
    expect(formatter("2011-01-01 00:00:00")).toBe("2011");
    expect(formatter("2012-01-01 00:00:00")).toBe("2012");
  });

  it("does not fold a real date dimension into the range grain", () => {
    const option = buildChartOption(
      {
        ...base,
        type: "bar",
        x: "order_date",
        grain: "month",
        labels: { order_date: "下单日期" },
      },
      ["order_date", "orders"],
      [
        ["2011-12-01 00:00:00", 10],
        ["2011-12-02 00:00:00", 20],
      ],
    );
    expect((option!.xAxis as any).data).toEqual([
      "2011-12-01 00:00:00",
      "2011-12-02 00:00:00",
    ]);
    const formatter = (option!.xAxis as any).axisLabel.formatter;
    expect(formatter("2011-12-01 00:00:00")).toBe("2011-12-01");
    expect(formatter("2011-12-02 00:00:00")).toBe("2011-12-02");
  });

  it("detects a date dimension even when the first row is null", () => {
    const option = buildChartOption(
      {
        ...base,
        type: "bar",
        x: "order_date",
        grain: "month",
        labels: { order_date: "下单日期" },
      },
      ["order_date", "orders"],
      [
        [null, 10],
        ["2011-12-02 00:00:00", 20],
      ],
    );
    expect((option!.xAxis as any).data).toEqual(["（空）", "2011-12-02 00:00:00"]);
    const formatter = (option!.xAxis as any).axisLabel.formatter;
    expect(formatter("2011-12-02 00:00:00")).toBe("2011-12-02");
  });

  it("labels null compare groups as （空）", () => {
    const option = buildChartOption(
      {
        ...base,
        x: "country",
        y: ["gmv"],
        series: "period",
        labels: { country: "国家", gmv: "GMV", current: "本期", previous: "上期" },
        number_format: { gmv: "currency" },
      },
      ["country", "period", "gmv"],
      [
        [null, "current", 10],
        [null, "previous", 8],
        ["英国", "current", 5],
        ["英国", "previous", 4],
      ],
    );
    expect((option!.xAxis as any).data).toEqual(["（空）", "英国"]);
  });

  it("pivots compare rows into current/previous series", () => {
    const compare: ChartSpec = {
      ...base,
      x: "country",
      y: ["gmv"],
      series: "period",
      grain: "month",
      labels: { country: "国家", gmv: "GMV", current: "本期", previous: "上期" },
      number_format: { gmv: "currency" },
    };
    const option = buildChartOption(
      compare,
      ["country", "period", "gmv"],
      [
        ["英国", "current", 100],
        ["英国", "previous", 80],
        ["德国", "current", 50],
        ["德国", "previous", 40],
      ],
    );
    const series = option!.series as any[];
    expect((option!.xAxis as any).data).toEqual(["英国", "德国"]);
    expect(series.map((item) => item.name)).toEqual(["本期", "上期"]);
    expect(series[0].data).toEqual([100, 50]);
    expect(series[1].data).toEqual([80, 40]);
  });

  it("escapes HTML in tooltips", () => {
    const option = buildChartOption(
      { ...base, x: "channel" },
      ["channel", "orders"],
      [["<img src=x onerror=alert(1)>", 1]],
    );
    const formatter = (option!.tooltip as any).formatter;
    const html = formatter([
      { axisValue: "<img src=x>", seriesName: "<b>渠道</b>", value: 1, marker: "" },
    ]);
    expect(html).not.toContain("<img src=x>");
    expect(html).not.toContain("<b>渠道</b>");
    expect(html).toContain("&lt;img src=x&gt;");
  });
});
