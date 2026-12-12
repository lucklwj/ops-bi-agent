import type { UiTurn } from "@/lib/state/turn-machine";

/** Keep a Markdown table cell on one line; `|` must not split columns. */
export function markdownCell(value: unknown): string {
  return String(value ?? "")
    .replace(/\\/g, "\\\\")
    .replace(/\|/g, "\\|")
    .replace(/\r\n/g, " ")
    .replace(/\n/g, " ")
    .replace(/\r/g, " ");
}

function appendTable(
  lines: string[],
  labels: Record<string, string>,
  columns: string[],
  rows: Array<Array<string | number | null>>,
  limit: number,
) {
  lines.push("| " + columns.map((column) => markdownCell(labels[column] ?? column)).join(" | ") + " |");
  lines.push("|" + columns.map(() => "---").join("|") + "|");
  rows.slice(0, limit).forEach((row) => {
    lines.push("| " + row.map((cell) => markdownCell(cell)).join(" | ") + " |");
  });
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
      appendTable(lines, step.chart.labels, step.columns, step.rows, 20);
      lines.push("", "```sql", step.sql, "```", "");
    });
  } else {
    lines.push("## 数据", "");
    appendTable(lines, chart.chart.labels, chart.columns, chart.rows, 50);
    lines.push("", "## SQL（只读）", "", "```sql", chart.sql, "```", "");
  }
  lines.push("> 由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。");
  return lines.join("\n");
}

/** Client-side Markdown brief from a completed turn. */
export function downloadBrief(turn: UiTurn) {
  if (!turn.chart) return;
  const markdown = buildBrief(turn);
  if (!markdown) return;
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `bi-brief-${turn.chart.turn_id}.md`;
  anchor.click();
  URL.revokeObjectURL(url);
}
