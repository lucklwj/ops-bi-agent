import type { ChartSpec } from "@/lib/api/types";
import { escapeHtml, formatValue } from "@/lib/format";
import type { UiTurn } from "@/lib/state/turn-machine";

export interface BriefImages {
  main?: string | null;
  steps?: Record<string, string | null>;
}

/** Keep a Markdown table cell on one line; `|` must not split columns. */
export function markdownCell(value: unknown): string {
  return String(value ?? "")
    .replace(/\\/g, "\\\\")
    .replace(/\|/g, "\\|")
    .replace(/\r\n/g, " ")
    .replace(/\n/g, " ")
    .replace(/\r/g, " ");
}

function briefNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function paretoNote(chart: ChartSpec): string | null {
  const summary = (chart.model_summary ?? {}) as Record<string, unknown>;
  if (
    chart.analysis_kind === "pareto" &&
    briefNumber(summary.cr80_item_share) &&
    briefNumber(summary.cr80_value_share)
  ) {
    return `集中度：前 ${formatValue(summary.cr80_item_share, "percent")} 对象贡献 ${formatValue(summary.cr80_value_share, "percent")}`;
  }
  return null;
}

function displayRows(
  chart: ChartSpec | undefined,
  columns: string[],
  rows: Array<Array<string | number | null>>,
): Array<Array<string | number | null>> {
  if (chart?.analysis_kind !== "pareto" || !columns.includes("cumulative_share")) return rows;
  const shareIndex = columns.indexOf("cumulative_share");
  const selected: Array<Array<string | number | null>> = [];
  for (const row of rows) {
    selected.push(row);
    const share = row[shareIndex];
    if (typeof share === "number" && share >= 0.8) break;
  }
  return selected;
}

function appendTable(
  lines: string[],
  labels: Record<string, string>,
  columns: string[],
  rows: Array<Array<string | number | null>>,
  limit: number,
  chart?: ChartSpec,
) {
  const selected = displayRows(chart, columns, rows);
  lines.push("| " + columns.map((column) => markdownCell(labels[column] ?? column)).join(" | ") + " |");
  lines.push("|" + columns.map(() => "---").join("|") + "|");
  selected.slice(0, limit).forEach((row) => {
    lines.push(
      "| " +
        row
          .map((cell, index) => {
            const column = columns[index];
            let rendered =
              chart && typeof cell === "number"
                ? formatValue(cell, chart.number_format[column])
                : markdownCell(cell);
            if (
              chart?.analysis_kind === "period_compare" &&
              (column === "qoq" || column === "yoy") &&
              typeof cell === "number" &&
              cell !== 0
            ) {
              rendered = `${cell > 0 ? "▲" : "▼"} ${rendered}`;
            }
            return rendered;
          })
          .join(" | ") +
        " |",
    );
  });
  const note = chart ? paretoNote(chart) : null;
  if (note) lines.push("", note);
}

function analysisSummary(chart: ChartSpec): string[] {
  const kind = chart.analysis_kind;
  const summary = (chart.model_summary ?? {}) as Record<string, unknown>;
  const number = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
  if (kind === "funnel") {
    const lines: string[] = [];
    if (number(summary.total_conversion)) {
      lines.push(`端到端总转化率：${formatValue(summary.total_conversion, "percent")}`);
    }
    if (typeof summary.biggest_drop_step === "string" && number(summary.biggest_drop_rate)) {
      lines.push(`最大流失环节：${summary.biggest_drop_step}（流失 ${formatValue(summary.biggest_drop_rate, "percent")}）`);
    }
    return lines;
  }
  if (kind === "cohort") {
    const lines: string[] = [];
    if (number(summary.avg_retention_1)) {
      lines.push(`首期平均留存率：${formatValue(summary.avg_retention_1, "percent")}`);
    }
    if (number(summary.avg_retention_3)) {
      lines.push(`第 3 期平均留存率：${formatValue(summary.avg_retention_3, "percent")}`);
    }
    if (typeof summary.latest_complete_cohort === "string") {
      lines.push(`最近完整队列：${summary.latest_complete_cohort}`);
    }
    return lines;
  }
  if (kind === "pareto") {
    const lines: string[] = [];
    if (number(summary.cr80_item_share) && number(summary.cr80_value_share)) {
      lines.push(
        `CR80：前 ${formatValue(summary.cr80_item_share, "percent")} 对象贡献 ${formatValue(summary.cr80_value_share, "percent")}`,
      );
    }
    return lines;
  }
  if (kind === "period_compare") {
    const lines: string[] = [];
    const format = chart.number_format.current ?? "number";
    if (number(summary.current)) lines.push(`本期：${formatValue(summary.current, format)}`);
    if (number(summary.qoq)) lines.push(`环比：${formatValue(summary.qoq, "percent")}`);
    if (number(summary.yoy)) lines.push(`同比：${formatValue(summary.yoy, "percent")}`);
    return lines;
  }
  return [];
}

/** Build the Markdown brief; exported separately so it can be unit-tested. */
export function buildBrief(turn: UiTurn): string | null {
  if (!turn.chart || !turn.insight) return null;
  const { chart, insight } = turn;
  const lines: string[] = [`# ${chart.chart.title ?? turn.question}`, ""];
  lines.push(`- 问题：${turn.question}`);
  lines.push(`- 口径：${chart.chart.note ?? "见 SQL"}`);
  lines.push("");
  lines.push("## 结论", "", insight.headline, "");
  const summary = analysisSummary(chart.chart);
  if (summary.length) {
    lines.push("## 分析摘要", "");
    summary.forEach((item) => lines.push(`- ${item}`));
    lines.push("");
  }

  const facts = insight.facts?.length
    ? insight.facts
    : (insight.bullets ?? []).map((bullet) => ({ text: bullet.text }));
  if (facts.length) {
    lines.push("## 数据事实", "");
    facts.forEach((fact) => lines.push(`- ${fact.text}`));
    lines.push("");
  }
  if (insight.hypotheses?.length) {
    lines.push("## 归因推测（待验证）", "");
    insight.hypotheses.forEach((hypothesis) =>
      lines.push(`- ${hypothesis.text}${hypothesis.basis ? `（依据：${hypothesis.basis}）` : ""}`),
    );
    lines.push("");
  }
  if (insight.caveats.length) {
    lines.push("## 口径与局限", "");
    insight.caveats.forEach((caveat) => lines.push(`- ${caveat}`));
    lines.push("");
  }

  const steps = chart.steps ?? [];
  if (steps.length > 1) {
    lines.push("## 分析步骤", "");
    steps.forEach((step) => {
      lines.push(`### 步骤 ${step.index}：${step.title}`, "");
      if (step.purpose) lines.push(step.purpose, "");
      appendTable(lines, step.chart.labels, step.columns, step.rows, 20, step.chart);
      lines.push("", "```sql", step.sql, "```", "");
    });
  } else {
    lines.push("## 数据", "");
    appendTable(lines, chart.chart.labels, chart.columns, chart.rows, 50, chart.chart);
    lines.push("", "## SQL（只读）", "", "```sql", chart.sql, "```", "");
  }
  lines.push("> 由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。");
  return lines.join("\n");
}

function safePngSrc(image: string | null | undefined): string | null {
  if (!image || typeof image !== "string") return null;
  const trimmed = image.trim();
  return /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(trimmed) ? trimmed : null;
}

function renderHtmlTable(
  chart: ChartSpec,
  columns: string[],
  rows: Array<Array<string | number | null>>,
  limit: number,
): string {
  if (!columns.length || !rows.length) return "";
  const ths = columns
    .map((column) => `<th>${escapeHtml(chart.labels[column] ?? column)}</th>`)
    .join("");
  const trs = displayRows(chart, columns, rows)
    .slice(0, limit)
    .map((row) => {
      const tds = row
        .map((cell, index) => {
          const column = columns[index];
          const isNum = typeof cell === "number";
          const classes: string[] = [];
          if (isNum) classes.push("num");
          let text = isNum ? formatValue(cell, chart.number_format[column]) : (cell ?? "—");
          if (chart.analysis_kind === "cohort" && column.startsWith("retention_") && isNum) {
            classes.push(`heat-${Math.min(4, Math.max(0, Math.floor(cell * 5)))}`);
          }
          if (
            chart.analysis_kind === "period_compare" &&
            (column === "qoq" || column === "yoy") &&
            isNum
          ) {
            classes.push(cell > 0 ? "delta-up" : cell < 0 ? "delta-down" : "delta-flat");
            if (cell !== 0) text = `${cell > 0 ? "▲" : "▼"} ${text}`;
          }
          const cls = classes.length ? ` class="${classes.join(" ")}"` : "";
          return `<td${cls}>${escapeHtml(text)}</td>`;
        })
        .join("");
      return `<tr>${tds}</tr>`;
    })
    .join("");
  const note = paretoNote(chart);
  return `<div class="table-wrap"><table class="brief-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>${
    note ? `<p class="table-note">${escapeHtml(note)}</p>` : ""
  }</div>`;
}

function renderKpiHtml(
  chart: ChartSpec,
  columns: string[],
  rows: Array<Array<string | number | null>>,
): string {
  if (chart.type !== "kpi" || !columns.length || !rows.length) return "";
  const boxes = chart.y
    .map((metric) => {
      const index = columns.indexOf(metric);
      const value = index >= 0 ? rows[0][index] : null;
      const fmt = chart.number_format[metric];
      const unitHtml =
        fmt !== "percent" && chart.unit
          ? `<div class="kpi-unit">单位：${escapeHtml(chart.unit)}</div>`
          : "";
      return (
        '<div class="kpi-box">' +
        `<div class="kpi-label">${escapeHtml(chart.labels[metric] ?? metric)}</div>` +
        `<div class="kpi-value">${escapeHtml(formatValue(value, fmt))}</div>` +
        `${unitHtml}</div>`
      );
    })
    .join("");
  return boxes ? `<div class="kpi-grid">${boxes}</div>` : "";
}

function renderVisualBlock(
  chart: ChartSpec,
  columns: string[],
  rows: Array<Array<string | number | null>>,
  image: string | null | undefined,
  alt: string,
): string {
  const src = safePngSrc(image);
  if (src) {
    return `<img class="chart-img" src="${src}" alt="${escapeHtml(alt)}" />`;
  }
  if (chart.type === "table") return "";
  const kpi = renderKpiHtml(chart, columns, rows);
  if (kpi) return kpi;
  return '<p class="muted">图表截图未生成，请查看下方数据明细。</p>';
}

/** Build a lightweight self-contained HTML brief with embedded chart PNGs. */
export function buildBriefHtml(turn: UiTurn, images?: BriefImages): string | null {
  if (!turn.chart || !turn.insight) return null;
  const { chart, insight } = turn;
  const title = chart.chart.title ?? turn.question;
  const steps = chart.steps ?? [];

  const facts = insight.facts?.length
    ? insight.facts
    : (insight.bullets ?? []).map((bullet) => ({ text: bullet.text }));
  const factsHtml = facts.length
    ? `<section class="card-block"><h2>数据事实</h2><ul>${facts
        .map((fact) => `<li>${escapeHtml(fact.text)}</li>`)
        .join("")}</ul></section>`
    : "";

  const summary = analysisSummary(chart.chart);
  const summaryHtml = summary.length
    ? `<section class="card-block"><h2>分析摘要</h2><ul>${summary
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join("")}</ul></section>`
    : "";

  const hypothesesHtml = insight.hypotheses?.length
    ? `<section class="card-block"><h2>归因推测（待验证）</h2><ul>${insight.hypotheses
        .map(
          (item) =>
            `<li>${escapeHtml(item.text)}${
              item.basis ? `<span class="muted">（依据：${escapeHtml(item.basis)}）</span>` : ""
            }</li>`,
        )
        .join("")}</ul></section>`
    : "";

  const caveatsHtml = insight.caveats.length
    ? `<section class="card-block caveat-box"><h2>口径与局限</h2><ul>${insight.caveats
        .map((caveat) => `<li>${escapeHtml(caveat)}</li>`)
        .join("")}</ul></section>`
    : "";

  let bodySections: string;
  if (steps.length > 1) {
    const stepBlocks = steps
      .map((step) => {
        const visual = renderVisualBlock(
          step.chart,
          step.columns,
          step.rows,
          images?.steps?.[step.step_id],
          step.title,
        );
        const table = renderHtmlTable(step.chart, step.columns, step.rows, 20);
        return (
          '<section class="card-block">' +
          `<h2>步骤 ${step.index}：${escapeHtml(step.title)}</h2>` +
          (step.purpose ? `<p class="muted">${escapeHtml(step.purpose)}</p>` : "") +
          visual +
          table +
          `<pre><code>${escapeHtml(step.sql)}</code></pre>` +
          "</section>"
        );
      })
      .join("");
    bodySections = stepBlocks;
  } else {
    const visual = renderVisualBlock(
      chart.chart,
      chart.columns,
      chart.rows,
      images?.main,
      `${title}图表`,
    );
    const visualSection = visual ? `<section class="card-block">${visual}</section>` : "";
    const table = renderHtmlTable(chart.chart, chart.columns, chart.rows, 50);
    const tableSection = table
      ? `<section class="card-block"><h2>数据明细（前 ${Math.min(chart.rows.length, 50)} 行）</h2>${table}</section>`
      : "";
    const sqlSection = `<section class="card-block"><h2>SQL（只读）</h2><pre><code>${escapeHtml(
      chart.sql,
    )}</code></pre></section>`;
    bodySections = visualSection + tableSection + sqlSection;
  }

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${escapeHtml(title)} - 分析简报</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 28px 16px 48px;
      background: #fcfcfb; color: #18181b;
      font-family: Geist, "PingFang SC", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
      font-size: 14px; line-height: 1.65;
    }
    .wrap { max-width: 900px; margin: 0 auto; }
    .header { background: #fff; border: 1px solid #e7e7e5; border-radius: 14px; padding: 20px 24px; margin-bottom: 14px; }
    .header h1 { margin: 0 0 8px; font-size: 20px; }
    .meta { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12.5px; color: #71717a; }
    .card-block {
      background: #fff; border: 1px solid #e7e7e5; border-radius: 14px;
      padding: 18px 22px; margin-bottom: 14px; break-inside: avoid;
    }
    h2 { margin: 0 0 10px; font-size: 14.5px; color: #1e293b; }
    .headline { margin: 0; font-size: 15.5px; font-weight: 600; color: #0f172a; }
    ul { margin: 0; padding-left: 20px; }
    li { margin-bottom: 4px; }
    .muted { color: #71717a; font-size: 12.5px; margin: 0 0 10px; }
    .caveat-box { background: #fff8e9; border-color: #f0d28a; color: #a16207; }
    .caveat-box h2 { color: #a16207; }
    .chart-img { display: block; width: 100%; max-width: 780px; height: auto; margin: 0 auto 12px; border-radius: 8px; }
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; margin-bottom: 12px; }
    .kpi-box { background: #f6f6f5; border: 1px solid #e7e7e5; border-radius: 10px; padding: 12px 14px; }
    .kpi-label { font-size: 12px; color: #71717a; }
    .kpi-value { font-size: 22px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }
    .kpi-unit { font-size: 11px; color: #94a3b8; }
    .table-wrap { overflow-x: auto; margin-bottom: 12px; }
    .brief-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
    .brief-table th { background: #f6f6f5; color: #475569; text-align: left; padding: 8px 10px; border-bottom: 1px solid #e7e7e5; }
    .brief-table td { padding: 7px 10px; border-bottom: 1px solid #f1f5f9; }
    .brief-table td.num { text-align: right; font-variant-numeric: tabular-nums; }
    .brief-table td.heat-0 { background: #f6f6f5; }
    .brief-table td.heat-1 { background: #e0f2fe; }
    .brief-table td.heat-2 { background: #bae6fd; }
    .brief-table td.heat-3 { background: #7dd3fc; }
    .brief-table td.heat-4 { background: #38bdf8; color: #0c4a6e; font-weight: 700; }
    .delta-up { color: #1f8a5b; font-weight: 700; }
    .delta-down { color: #c43d3d; font-weight: 700; }
    .delta-flat { color: #71717a; }
    .table-note { margin: 6px 0 0; font-size: 12px; color: #475569; }
    pre { margin: 0; background: #0f172a; color: #e7e7e5; padding: 14px 16px; border-radius: 10px; overflow-x: auto; font-size: 12px; line-height: 1.6; }
    .footer { text-align: center; font-size: 12px; color: #94a3b8; margin-top: 16px; }
    @media print {
      body { background: #fff; padding: 0; }
      .card-block, .header { border-color: #cbd5e1; box-shadow: none; }
    }
  </style>
</head>
<body>
  <div class="wrap">
    <header class="header">
      <h1>${escapeHtml(title)}</h1>
      <div class="meta">
        <span>问题：${escapeHtml(turn.question)}</span>
        <span>口径：${escapeHtml(chart.chart.note ?? "见 SQL")}</span>
      </div>
    </header>
    <section class="card-block">
      <h2>结论</h2>
      <p class="headline">${escapeHtml(insight.headline)}</p>
    </section>
    ${summaryHtml}
    ${factsHtml}
    ${hypothesesHtml}
    ${caveatsHtml}
    ${bodySections}
    <p class="footer">由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。</p>
  </div>
</body>
</html>`;
}

/** Trigger browser download for a generated Blob and immediately release its object URL. */
export function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

/** Client-side self-contained HTML brief (with embedded chart images) from a completed turn. */
export function downloadBrief(turn: UiTurn, images?: BriefImages) {
  if (!turn.chart) return;
  const html = buildBriefHtml(turn, images);
  if (!html) return;
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  triggerBlobDownload(blob, `bi-brief-${turn.chart.turn_id}.html`);
}
