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

/** Client-side Markdown brief from a completed turn. */
export function downloadBrief(turn: UiTurn) {
  if (!turn.chart || !turn.insight) return;
  const { chart, insight } = turn;
  const labels = chart.chart.labels;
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
  lines.push("## 数据", "");
  lines.push("| " + chart.columns.map((column) => markdownCell(labels[column] ?? column)).join(" | ") + " |");
  lines.push("|" + chart.columns.map(() => "---").join("|") + "|");
  chart.rows.slice(0, 50).forEach((row) => {
    lines.push("| " + row.map((cell) => markdownCell(cell)).join(" | ") + " |");
  });
  lines.push("", "## SQL（只读）", "", "```sql", chart.sql, "```", "");
  lines.push("> 由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。");

  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `bi-brief-${chart.turn_id}.md`;
  anchor.click();
  URL.revokeObjectURL(url);
}
