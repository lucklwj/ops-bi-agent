import { describe, expect, it } from "vitest";
import { buildBrief, buildBriefHtml } from "@/features/workbench/export";
import type { ChartSpec } from "@/lib/api/types";
import type { UiTurn } from "@/lib/state/turn-machine";

function turnFor(chart: ChartSpec, columns: string[], rows: Array<Array<string | number | null>>): UiTurn {
  return {
    id: "brief-semantics",
    question: "分析原语",
    status: "succeeded",
    stages: [],
    chart: {
      turn_id: "turn-semantics",
      chart,
      columns,
      rows,
      row_count: rows.length,
      truncated: false,
      sql: "SELECT 1",
      spec: {},
      metric_names: [],
    },
    insight: {
      headline: "结论",
      facts: [],
      hypotheses: [],
      bullets: [],
      caveats: [],
      next_suggestions: [],
      generated_by: "local",
    },
  };
}

describe("workbench brief semantics", () => {
  it("keeps analysis summary and renders period comparison arrows in both formats", () => {
    const turn = turnFor(
      {
        type: "table",
        x: null,
        y: ["current", "previous", "qoq", "last_year", "yoy"],
        series: null,
        title: "标准同环比表",
        number_format: { current: "number", qoq: "percent", yoy: "percent" },
        labels: { current: "本期", previous: "上期", qoq: "环比", last_year: "去年同期", yoy: "同比" },
        unit: null,
        note: null,
        analysis_kind: "period_compare",
        model_summary: { kind: "period_compare", current: 100, previous: 80, qoq: 0.25, last_year: 50, yoy: 1 },
      },
      ["current", "previous", "qoq", "last_year", "yoy"],
      [[100, 80, 0.25, 50, 1]],
    );
    const markdown = buildBrief(turn) ?? "";
    expect(markdown).toContain("## 分析摘要");
    expect(markdown).toContain("环比：25.0%");
    expect(markdown).toContain("▲ 25.0%");
    expect(markdown).not.toContain("▲ 0.25");
    const html = buildBriefHtml(turn) ?? "";
    expect(html).toContain("delta-up");
    expect(html).toContain("▲ 25.0%");
  });

  it("renders cohort heatmap classes and keeps the shared summary", () => {
    const turn = turnFor(
      {
        type: "heatmap",
        x: "cohort",
        y: ["retention_1"],
        series: null,
        title: "留存热力",
        number_format: { retention_1: "percent" },
        labels: { cohort: "队列", retention_1: "第 1 期" },
        unit: null,
        note: null,
        analysis_kind: "cohort",
        model_summary: { kind: "cohort", avg_retention_1: 0.8 },
      },
      ["cohort", "retention_1"],
      [["2026-01", 0.8]],
    );
    const markdown = buildBrief(turn) ?? "";
    expect(markdown).toContain("首期平均留存率：80.0%");
    expect(markdown).toContain("80.0%");
    expect(markdown).not.toContain("| 0.8 |");
    const html = buildBriefHtml(turn) ?? "";
    expect(html).toContain("heat-4");
    expect(html).toContain("80.0%");
  });

  it("truncates pareto tables at CR80 and includes the note", () => {
    const turn = turnFor(
      {
        type: "pareto",
        x: "dimension",
        y: ["metric"],
        series: null,
        title: "帕累托",
        number_format: { metric: "number", cumulative_share: "percent", total_items: "integer" },
        labels: { dimension: "对象", metric: "金额", cumulative_share: "累计占比", total_items: "全量对象数" },
        unit: null,
        note: null,
        analysis_kind: "pareto",
        model_summary: { kind: "pareto", item_count: 1000, cr80_item_share: 0.2, cr80_value_share: 0.8 },
      },
      ["dimension", "metric", "cumulative_share", "total_items"],
      [
        ["p1", 60, 0.6, 1000],
        ["p2", 25, 0.85, 1000],
        ["p3", 15, 1, 1000],
      ],
    );
    const markdown = buildBrief(turn) ?? "";
    expect(markdown).toContain("前 20.0% 对象贡献 80.0%");
    expect(markdown).toContain("p2");
    expect(markdown).not.toContain("p3");
    const html = buildBriefHtml(turn) ?? "";
    expect(html).toContain("table-note");
    expect(html).toContain("p2");
    expect(html).not.toContain("p3");
  });
});
