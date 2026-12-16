"""Self-contained HTML renderers for single-card briefs and multi-board analysis reports."""

from __future__ import annotations

import base64
import binascii
import html
import logging
import struct
from datetime import datetime
from typing import Any

from .llm import format_value
from .models import ReportSynthesis

LOG = logging.getLogger("bi.report")

PNG_PREFIX = "data:image/png;base64,"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_DIMENSION = 8000


def _png_dimensions(decoded: bytes) -> tuple[int, int] | None:
    if len(decoded) < 24 or decoded[:8] != PNG_MAGIC or decoded[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", decoded[16:24])
    if width <= 0 or height <= 0:
        return None
    return width, height

_CN_DIGITS = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十")


def _cn_section(num: int) -> str:
    if 1 <= num <= 10:
        return _CN_DIGITS[num]
    if 11 <= num <= 19:
        return "十" + _CN_DIGITS[num - 10]
    if 20 <= num <= 99:
        tens, ones = divmod(num, 10)
        return f"{_CN_DIGITS[tens]}十{_CN_DIGITS[ones]}"
    return str(num)


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def validate_png_data_url(data_url: str | None) -> str | None:
    """Validate and canonicalize a PNG data URL; reject non-PNG or oversized payloads."""
    if not data_url or not isinstance(data_url, str):
        return None
    text = data_url.strip()
    if not text.startswith(PNG_PREFIX):
        LOG.warning("rejected non-PNG image payload")
        return None
    raw_b64 = text[len(PNG_PREFIX) :]
    if len(raw_b64) > MAX_IMAGE_BYTES * 4 // 3 + 64:
        LOG.warning("rejected oversized PNG base64 payload")
        return None
    try:
        decoded = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError):
        LOG.warning("rejected malformed base64 image payload")
        return None
    if len(decoded) > MAX_IMAGE_BYTES or not decoded.startswith(PNG_MAGIC):
        LOG.warning("rejected invalid PNG magic or oversized decoded image")
        return None
    dimensions = _png_dimensions(decoded)
    if dimensions is None or max(dimensions) > MAX_IMAGE_DIMENSION:
        LOG.warning("rejected PNG with invalid or excessive dimensions")
        return None
    canonical = base64.b64encode(decoded).decode("ascii")
    return f"{PNG_PREFIX}{canonical}"


def _format_cell(cell: Any, fmt: str | None) -> str:
    if cell is None:
        return "—"
    if isinstance(cell, bool):
        return "是" if cell else "否"
    if isinstance(cell, (int, float)) and fmt:
        return format_value(cell, fmt)
    if isinstance(cell, float):
        return format_value(cell, "number")
    if isinstance(cell, int):
        return f"{cell:,}"
    return str(cell)


def _render_table(
    columns: list[str],
    rows: list[list[Any]],
    labels: dict[str, str],
    formats: dict[str, str],
    *,
    limit: int = 30,
    table_class: str = "report-table",
    analysis_kind: str | None = None,
    model_summary: dict[str, Any] | None = None,
) -> str:
    if not columns or not rows:
        return ""
    if analysis_kind == "pareto":
        truncated = []
        share_index = columns.index("cumulative_share") if "cumulative_share" in columns else -1
        for row in rows:
            truncated.append(row)
            if share_index >= 0 and len(row) > share_index:
                share = row[share_index]
                if isinstance(share, (int, float)) and share >= 0.8:
                    break
        rows = truncated
    ths = "".join(f"<th>{_esc(labels.get(col, col))}</th>" for col in columns)
    body_rows: list[str] = []
    for row in rows[:limit]:
        tds: list[str] = []
        for idx, cell in enumerate(row):
            col = columns[idx] if idx < len(columns) else ""
            is_num = isinstance(cell, (int, float)) and not isinstance(cell, bool)
            classes = ["num"] if is_num else []
            rendered = _format_cell(cell, formats.get(col))
            if analysis_kind == "cohort" and col.startswith("retention_") and isinstance(cell, (int, float)):
                bucket = min(4, max(0, int(float(cell) * 5)))
                classes.append(f"heat-{bucket}")
            if analysis_kind == "period_compare" and col in {"qoq", "yoy"} and isinstance(cell, (int, float)):
                classes.append("delta-up" if cell > 0 else "delta-down" if cell < 0 else "delta-flat")
                rendered = ("▲ " if cell > 0 else "▼ " if cell < 0 else "") + rendered
            cls = f' class="{" ".join(classes)}"' if classes else ""
            tds.append(f"<td{cls}>{_esc(rendered)}</td>")
        body_rows.append(f"<tr>{''.join(tds)}</tr>")
    note = ""
    if analysis_kind == "pareto" and model_summary and model_summary.get("cr80_value_share") is not None:
        note = (
            '<p class="table-note">集中度：前 '
            f"{_esc(str(round((model_summary.get('cr80_item_share') or 0) * 100, 1)))}% "
            f"对象贡献 {_esc(str(round(model_summary.get('cr80_value_share') * 100, 1)))}%</p>"
        )
    return (
        f'<div class="table-wrap"><table class="{table_class}">'
        f"<thead><tr>{ths}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        f"</table>{note}</div>"
    )


def _render_kpi_grid(card: dict[str, Any]) -> str:
    chart = card.get("chart") or {}
    result = card.get("result") or {}
    columns = list(result.get("columns") or [])
    rows = list(result.get("rows") or [])
    if not columns or not rows:
        return ""
    y_cols = list(chart.get("y") or []) or columns
    labels = chart.get("labels") or {}
    formats = chart.get("number_format") or {}
    unit = chart.get("unit") or ""
    items: list[str] = []
    for metric in y_cols:
        if metric not in columns:
            continue
        idx = columns.index(metric)
        val = rows[0][idx]
        fmt = formats.get(metric)
        unit_html = f'<div class="kpi-unit">单位：{_esc(unit)}</div>' if unit and fmt != "percent" else ""
        items.append(
            '<div class="kpi-box">'
            f'<div class="kpi-label">{_esc(labels.get(metric, metric))}</div>'
            f'<div class="kpi-value">{_esc(_format_cell(val, fmt))}</div>'
            f"{unit_html}"
            "</div>"
        )
    if not items:
        return ""
    return f'<div class="kpi-grid">{"".join(items)}</div>'


def _group_cards_by_dataset(
    cards: list[dict[str, Any]],
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Keep the first-seen dataset order while grouping chapters by data source."""
    labels: dict[str, str] = {}
    buckets: dict[str, list[dict[str, Any]]] = {}
    for card in cards:
        key = str(card.get("dataset_id") or card.get("dataset_name") or "__unknown__")
        if key not in buckets:
            buckets[key] = []
            labels[key] = str(card.get("dataset_name") or card.get("dataset_id") or "未标记数据集")
        buckets[key].append(card)
    return [(labels[key], buckets[key]) for key in buckets]


def _extract_overview_metrics(cards: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    """Build rows for section '2.1 核心指标总览' from the selected cards."""
    rows_out: list[tuple[str, str, str, str]] = []
    for card in cards:
        chart = card.get("chart") or {}
        result = card.get("result") or {}
        columns = list(result.get("columns") or [])
        rows = list(result.get("rows") or [])
        if not columns or not rows:
            continue
        labels = chart.get("labels") or {}
        formats = chart.get("number_format") or {}
        dataset = str(card.get("dataset_name") or card.get("dataset_id") or "—")
        note = str(chart.get("note") or "最新口径结果")
        kind = chart.get("analysis_kind")
        summary = chart.get("model_summary") or {}
        if kind in {"cohort", "funnel", "pareto", "period_compare"} and summary:
            title = f"{card.get('title') or kind}"
            if kind == "funnel":
                total = summary.get("total_conversion")
                parts = []
                if isinstance(total, (int, float)):
                    parts.append(f"总转化 {format_value(total, 'percent')}")
                if summary.get("biggest_drop_step") and isinstance(summary.get("biggest_drop_rate"), (int, float)):
                    parts.append(
                        f"最大流失 {summary['biggest_drop_step']} "
                        f"{format_value(-abs(summary['biggest_drop_rate']), 'percent')}"
                    )
                value = "；".join(parts) or "—"
            elif kind == "cohort":
                parts = []
                if isinstance(summary.get("avg_retention_1"), (int, float)):
                    parts.append(f"首期平均留存 {format_value(summary['avg_retention_1'], 'percent')}")
                if summary.get("latest_complete_cohort"):
                    parts.append(f"最近完整队列 {summary['latest_complete_cohort']}")
                value = "；".join(parts) or "—"
            elif kind == "pareto":
                item_share = summary.get("cr80_item_share")
                value_share = summary.get("cr80_value_share")
                value = (
                    f"CR80：前 {format_value(item_share, 'percent')} 对象贡献 "
                    f"{format_value(value_share, 'percent')}"
                    if isinstance(item_share, (int, float)) and isinstance(value_share, (int, float))
                    else "—"
                )
            else:
                current_value = summary.get("current")
                current_format = (chart.get("number_format") or {}).get("current", "number")
                parts = []
                if isinstance(current_value, (int, float)):
                    parts.append(f"本期 {format_value(current_value, current_format)}")
                if isinstance(summary.get("qoq"), (int, float)):
                    parts.append(f"环比 {format_value(summary['qoq'], 'percent')}")
                if isinstance(summary.get("yoy"), (int, float)):
                    parts.append(f"同比 {format_value(summary['yoy'], 'percent')}")
                value = "（" + "，".join(parts) + "）" if parts else "—"
            rows_out.append((title, value, dataset, note))
            continue
        y_cols = [col for col in (chart.get("y") or []) if col in columns]
        if not y_cols:
            y_cols = [col for col in columns if isinstance(rows[0][columns.index(col)], (int, float))]
        if not y_cols:
            continue
        metric = y_cols[0]
        m_idx = columns.index(metric)
        m_name = str(labels.get(metric, metric))
        m_fmt = formats.get(metric)
        if len(rows) == 1:
            val_str = _format_cell(rows[0][m_idx], m_fmt)
            rows_out.append((f"{card.get('title') or m_name}", val_str, dataset, note))
        else:
            x_col = chart.get("x") if chart.get("x") in columns else columns[0]
            x_idx = columns.index(x_col)
            numeric_rows = [
                row for row in rows if isinstance(row[m_idx], (int, float)) and not isinstance(row[m_idx], bool)
            ]
            if not numeric_rows:
                continue
            if chart.get("type") == "line":
                latest = numeric_rows[-1]
                val_str = f"{_format_cell(latest[m_idx], m_fmt)}（期末 {latest[x_idx]}）"
            else:
                top = max(numeric_rows, key=lambda row: row[m_idx])
                val_str = f"{_format_cell(top[m_idx], m_fmt)}（{top[x_idx]} 居首）"
            rows_out.append((f"{card.get('title') or m_name}", val_str, dataset, note))
    return rows_out[:10]


# ---------------------------------------------------------------------------
# 1. Single-card lightweight brief HTML (NOT using the formal multi-page layout)
# ---------------------------------------------------------------------------


def render_card_brief_html(card: dict[str, Any], image: str | None = None) -> str:
    """Lightweight single-page brief matching Workbench brief exports."""
    clean_img = validate_png_data_url(image)
    chart = card.get("chart") or {}
    result = card.get("result") or {}
    insight = card.get("insight") or {}
    columns = list(result.get("columns") or [])
    rows = list(result.get("rows") or [])
    labels = chart.get("labels") or {}
    formats = chart.get("number_format") or {}
    title = str(card.get("title") or "分析简报")
    dataset = str(card.get("dataset_name") or card.get("dataset_id") or "—")
    note = str(chart.get("note") or "见 SQL")

    visual_html = ""
    if clean_img:
        visual_html = (
            '<section class="card-block">'
            f'<img class="chart-img" src="{clean_img}" alt="{_esc(title)}图表" />'
            "</section>"
        )
    elif chart.get("type") == "kpi":
        kpi_html = _render_kpi_grid(card)
        if kpi_html:
            visual_html = f'<section class="card-block">{kpi_html}</section>'
    elif chart.get("type") == "table":
        visual_html = ""
    else:
        visual_html = (
            '<section class="card-block"><p class="muted">'
            "图表截图未生成，请查看下方数据明细。"
            "</p></section>"
        )

    headline_html = ""
    if insight.get("headline"):
        headline_html = (
            '<section class="card-block"><h2>结论</h2>'
            f'<p class="headline">{_esc(insight["headline"])}</p></section>'
        )

    facts = insight.get("facts") or [{"text": item.get("text", "")} for item in (insight.get("bullets") or [])]
    facts_html = ""
    if facts:
        items = "".join(f"<li>{_esc(item.get('text', ''))}</li>" for item in facts if item.get("text"))
        if items:
            facts_html = f'<section class="card-block"><h2>数据事实</h2><ul>{items}</ul></section>'

    hypotheses_html = ""
    if insight.get("hypotheses"):
        items = "".join(
            f"<li>{_esc(h.get('text', ''))}"
            + (f'<span class="muted">（依据：{_esc(h.get("basis"))}）</span>' if h.get("basis") else "")
            + "</li>"
            for h in insight["hypotheses"]
            if h.get("text")
        )
        if items:
            hypotheses_html = f'<section class="card-block"><h2>归因推测（待验证）</h2><ul>{items}</ul></section>'

    caveats_html = ""
    if insight.get("caveats"):
        items = "".join(f"<li>{_esc(c)}</li>" for c in insight["caveats"] if c)
        if items:
            caveats_html = f'<section class="card-block caveat-box"><h2>口径与局限</h2><ul>{items}</ul></section>'

    table_html = ""
    if columns and rows:
        rendered = _render_table(
            columns, rows, labels, formats, limit=50, table_class="brief-table",
            analysis_kind=chart.get("analysis_kind"),
            model_summary=chart.get("model_summary") or {},
        )
        table_html = f'<section class="card-block"><h2>数据明细（前 {min(len(rows), 50)} 行）</h2>{rendered}</section>'

    sql_html = ""
    if card.get("sql"):
        sql_html = f'<section class="card-block"><h2>SQL（只读）</h2><pre><code>{_esc(card["sql"])}</code></pre></section>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(title)} - 分析简报</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; padding: 28px 16px 48px;
      background: #f5f7fb; color: #0f172a;
      font-family: "PingFang SC", "Microsoft YaHei", "Segoe UI", system-ui, sans-serif;
      font-size: 14px; line-height: 1.65;
    }}
    .wrap {{ max-width: 900px; margin: 0 auto; }}
    .header {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 20px 24px; margin-bottom: 14px; }}
    .header h1 {{ margin: 0 0 8px; font-size: 20px; }}
    .meta {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 12.5px; color: #64748b; }}
    .card-block {{
      background: #fff; border: 1px solid #e2e8f0; border-radius: 14px;
      padding: 18px 22px; margin-bottom: 14px; break-inside: avoid;
    }}
    h2 {{ margin: 0 0 10px; font-size: 14.5px; color: #1e293b; }}
    .headline {{ margin: 0; font-size: 15.5px; font-weight: 600; color: #0f172a; }}
    ul {{ margin: 0; padding-left: 20px; }}
    li {{ margin-bottom: 4px; }}
    .muted {{ color: #64748b; font-size: 12.5px; }}
    .caveat-box {{ background: #fffbeb; border-color: #fde68a; color: #92400e; }}
    .caveat-box h2 {{ color: #92400e; }}
    .chart-img {{ display: block; width: 100%; max-width: 780px; height: auto; margin: 0 auto; border-radius: 8px; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }}
    .kpi-box {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; }}
    .kpi-label {{ font-size: 12px; color: #64748b; }}
    .kpi-value {{ font-size: 22px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }}
    .kpi-unit {{ font-size: 11px; color: #94a3b8; }}
    .table-wrap {{ overflow-x: auto; }}
    .brief-table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
    .brief-table th {{ background: #f8fafc; color: #475569; text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; }}
    .brief-table td {{ padding: 7px 10px; border-bottom: 1px solid #f1f5f9; }}
    .brief-table td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .brief-table td.heat-0 {{ background: #f8fafc; }}
    .brief-table td.heat-1 {{ background: #e0f2fe; }}
    .brief-table td.heat-2 {{ background: #bae6fd; }}
    .brief-table td.heat-3 {{ background: #7dd3fc; }}
    .brief-table td.heat-4 {{ background: #38bdf8; color: #0c4a6e; font-weight: 700; }}
    .delta-up {{ color: #047857; font-weight: 700; }}
    .delta-down {{ color: #b91c1c; font-weight: 700; }}
    .delta-flat {{ color: #64748b; }}
    .table-note {{ margin: 6px 0 0; font-size: 12px; color: #475569; }}
    pre {{ margin: 0; background: #0f172a; color: #e2e8f0; padding: 14px 16px; border-radius: 10px; overflow-x: auto; font-size: 12px; line-height: 1.6; }}
    .footer {{ text-align: center; font-size: 12px; color: #94a3b8; margin-top: 16px; }}
    @media print {{
      body {{ background: #fff; padding: 0; }}
      .card-block, .header {{ border-color: #cbd5e1; box-shadow: none; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="header">
      <h1>{_esc(title)}</h1>
      <div class="meta">
        <span>数据集：{_esc(dataset)}</span>
        <span>口径：{_esc(note)}</span>
      </div>
    </header>
    {visual_html}
    {headline_html}
    {facts_html}
    {hypotheses_html}
    {caveats_html}
    {table_html}
    {sql_html}
    <p class="footer">由「运营对话式自助 BI 助手」导出；数字与 SQL 可复核。</p>
  </div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# 2. Multi-board executive report HTML (aligned with user's 11-page reference)
# ---------------------------------------------------------------------------


def render_board_report_html(
    cards: list[dict[str, Any]],
    synthesis: ReportSynthesis,
    *,
    title: str = "运营数据分析综合报告",
    subtitle: str = "专项复盘与策略优化",
    scenario: str = "经营汇报、专题复盘、策略评审",
    images: dict[str, str] | None = None,
) -> str:
    """Render the formal multi-board comprehensive report aligned with the user's reference layout."""
    images = images or {}
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    datasets = sorted(
        {str(card.get("dataset_name") or card.get("dataset_id") or "") for card in cards if card.get("dataset_name") or card.get("dataset_id")}
    )
    notes = [str((card.get("chart") or {}).get("note") or "").strip() for card in cards]
    periods = [note for note in notes if note]
    period_text = periods[0] if len(set(periods)) == 1 and periods else f"基于 {len(cards)} 项分析看板最新口径"

    narratives = {item.card_id: item.narrative for item in synthesis.card_narratives}
    card_groups = _group_cards_by_dataset(cards)
    ordered_cards: list[tuple[str | None, dict[str, Any]]] = []
    previous_dataset = None
    for dataset_heading, dataset_cards in card_groups:
        for card in dataset_cards:
            ordered_cards.append(
                (dataset_heading if dataset_heading != previous_dataset else None, card)
            )
            previous_dataset = dataset_heading

    # Section 2.1: Overview metrics table
    overview_rows = _extract_overview_metrics([card for _, card in ordered_cards])
    overview_table_html = ""
    if overview_rows:
        trs = "".join(
            f"<tr><td>{_esc(metric)}</td><td class=\"num\">{_esc(val)}</td>"
            f"<td>{_esc(ds)}</td><td>{_esc(note)}</td></tr>"
            for metric, val, ds, note in overview_rows
        )
        overview_table_html = (
            '<div class="table-wrap"><table class="report-table">'
            "<thead><tr><th>分析主题 / 指标</th><th>关键数值</th><th>数据来源</th><th>统计口径</th></tr></thead>"
            f"<tbody>{trs}</tbody></table></div>"
        )

    # Sections 3..N: Per-card chapters
    section_num = 3
    figure_num = 1
    topic_blocks: list[str] = []
    appendix_blocks: list[str] = []

    for dataset_heading, card in ordered_cards:
        if dataset_heading:
            topic_blocks.append(
                f'<div class="dataset-divider"><span>数据集</span>'
                f"<strong>{_esc(dataset_heading)}</strong></div>"
            )
        card_id = str(card.get("card_id", ""))
        card_title = str(card.get("title") or "专题分析")
        chart = card.get("chart") or {}
        result = card.get("result") or {}
        columns = list(result.get("columns") or [])
        rows = list(result.get("rows") or [])
        labels = chart.get("labels") or {}
        formats = chart.get("number_format") or {}
        note = str(chart.get("note") or "").strip()

        narrative = narratives.get(card_id, "").strip()
        if not narrative:
            insight = card.get("insight") or {}
            narrative = str(insight.get("headline") or f"以下展示「{card_title}」的核心数据结果与分布表现。")

        table_html = _render_table(
            columns, rows, labels, formats, limit=25, table_class="report-table",
            analysis_kind=chart.get("analysis_kind"),
            model_summary=chart.get("model_summary") or {},
        )

        clean_img = validate_png_data_url(images.get(card_id))
        figure_html = ""
        if clean_img:
            caption_suffix = f"：{note}" if note else ""
            figure_html = (
                '<figure class="report-figure">'
                f'<img src="{clean_img}" alt="{_esc(card_title)}" />'
                f"<figcaption>图 {figure_num} {_esc(card_title)}{_esc(caption_suffix)}</figcaption>"
                "</figure>"
            )
            figure_num += 1
        elif chart.get("type") == "kpi":
            kpi_html = _render_kpi_grid(card)
            if kpi_html:
                figure_html = f'<div class="report-kpi-wrap">{kpi_html}</div>'
        elif chart.get("type") == "table":
            figure_html = ""
        else:
            figure_html = (
                '<p class="prose muted">图表截图未生成，已保留下方数据表供核对。</p>'
            )

        topic_blocks.append(
            f"""
            <section class="chapter">
              <h2><span class="sec-no">{_cn_section(section_num)}、</span>{_esc(card_title)}</h2>
              <h3>{section_num}.1 数据解读与明细</h3>
              <p class="prose">{_esc(narrative)}</p>
              {table_html}
              {figure_html}
            </section>
            """
        )
        section_num += 1

        ds_label = str(card.get("dataset_name") or card.get("dataset_id") or "—")
        sql_text = str(card.get("sql") or "").strip()
        if sql_text:
            appendix_blocks.append(
                f"""
                <details class="appendix-item">
                  <summary>{_esc(card_title)}（{_esc(ds_label)}{f" · {_esc(note)}" if note else ""}）</summary>
                  <pre><code>{_esc(sql_text)}</code></pre>
                </details>
                """
            )

    # Section N+1: Problem Diagnoses
    diag_html = ""
    if synthesis.diagnoses:
        diag_items = "".join(
            f"<h3>{section_num}.{idx} {_esc(diag.title)}</h3><p class=\"prose\">{_esc(diag.detail)}</p>"
            for idx, diag in enumerate(synthesis.diagnoses, start=1)
        )
        diag_html = (
            f'<section class="chapter"><h2><span class="sec-no">{_cn_section(section_num)}、</span>现存问题诊断</h2>'
            f"{diag_items}</section>"
        )
        section_num += 1

    # Section N+2: Warnings
    warn_html = ""
    if synthesis.warnings:
        warn_items = "".join(f"<li>{_esc(item)}</li>" for item in synthesis.warnings if item)
        if warn_items:
            warn_html = (
                f'<section class="chapter"><h2><span class="sec-no">{_cn_section(section_num)}、</span>风险与口径预警</h2>'
                f'<ul class="report-list">{warn_items}</ul></section>'
            )
            section_num += 1

    # Section N+3: Recommendations
    rec = synthesis.recommendations
    rec_parts: list[str] = []
    sub_idx = 1
    for label, items in (
        ("短期决策", rec.short_term),
        ("中期决策", rec.mid_term),
        ("长期决策", rec.long_term),
    ):
        clean_items = [item for item in items if item]
        if clean_items:
            lis = "".join(f"<li>{_esc(item)}</li>" for item in clean_items)
            rec_parts.append(f'<h3>{section_num}.{sub_idx} {label}</h3><ul class="report-list">{lis}</ul>')
            sub_idx += 1
    closing_html = f'<p class="prose closing">{_esc(synthesis.closing)}</p>' if synthesis.closing else ""
    rec_html = ""
    if rec_parts or closing_html:
        rec_html = (
            f'<section class="chapter"><h2><span class="sec-no">{_cn_section(section_num)}、</span>后续优化策略与决策建议</h2>'
            f"{''.join(rec_parts)}{closing_html}</section>"
        )

    appendix_html = ""
    if appendix_blocks:
        appendix_html = (
            '<section class="chapter appendix">'
            '<h2><span class="sec-no">附录、</span>指标口径与底层只读 SQL 核对</h2>'
            '<p class="prose muted">以下只读 SQL 与各专题图表及数据表一一对应，展开即可逐行复核口径。</p>'
            f"{''.join(appendix_blocks)}"
            "</section>"
        )

    engine_note = (
        "离线规则引擎"
        if synthesis.generated_by == "mock"
        else "本地严格出境汇总"
        if synthesis.generated_by == "local"
        else f"AI 综合引擎（{synthesis.generated_by}）"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{_esc(title)}</title>
  <style>
    * {{ box-sizing: border-box; }}
    @page {{
      size: A4;
      margin: 18mm 16mm;
    }}
    body {{
      margin: 0;
      padding: 24px 16px 64px;
      background: #f1f5f9;
      color: #1e293b;
      font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", "Segoe UI", system-ui, sans-serif;
      font-size: 14px;
      line-height: 1.8;
    }}
    .paper {{
      max-width: 820px;
      margin: 0 auto;
      background: #ffffff;
      padding: 56px 56px 64px;
      box-shadow: 0 4px 24px rgba(15, 23, 42, 0.06);
      border-radius: 6px;
    }}
    .cover-page {{
      text-align: center;
      padding: 130px 24px 140px;
      border-bottom: 1px solid #e2e8f0;
      margin-bottom: 48px;
    }}
    .cover-page h1 {{
      margin: 0 0 16px;
      font-size: 28px;
      font-weight: 700;
      letter-spacing: 0.5px;
      color: #0f172a;
    }}
    .cover-subtitle {{
      margin: 0 0 28px;
      font-size: 16px;
      color: #64748b;
    }}
    .cover-meta {{
      margin: 6px 0;
      font-size: 13px;
      color: #64748b;
    }}
    .chapter {{
      margin-bottom: 30px;
    }}
    .dataset-divider {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin: 34px 0 6px;
      padding: 10px 0;
      border-top: 2px solid #dbe4f3;
      break-after: avoid;
    }}
    .dataset-divider span {{
      font-size: 11px;
      letter-spacing: 0.12em;
      color: #64748b;
      text-transform: uppercase;
    }}
    .dataset-divider strong {{
      font-size: 15px;
      color: #0f172a;
    }}
    h2 {{
      margin: 28px 0 14px;
      font-size: 19px;
      font-weight: 700;
      color: #0f172a;
      display: flex;
      align-items: baseline;
      gap: 6px;
    }}
    .sec-no {{
      min-width: 34px;
    }}
    h3 {{
      margin: 18px 0 8px;
      font-size: 15.5px;
      font-weight: 700;
      color: #1e293b;
    }}
    .prose {{
      margin: 0 0 12px;
      text-align: justify;
      color: #334155;
    }}
    .closing {{
      margin-top: 14px;
      padding-top: 10px;
      border-top: 1px dashed #e2e8f0;
    }}
    .muted {{
      color: #64748b;
      font-size: 12.5px;
    }}
    .table-wrap {{
      margin: 14px 0 18px;
      overflow-x: auto;
      break-inside: avoid;
    }}
    .report-table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 12.5px;
      border: 1px solid #e2e8f0;
    }}
    .report-table th {{
      background: #eaf0fb;
      color: #1e293b;
      font-weight: 700;
      text-align: center;
      padding: 8px 10px;
      border: 1px solid #dbe4f3;
    }}
    .report-table td {{
      padding: 7px 10px;
      border: 1px solid #e2e8f0;
      color: #334155;
      text-align: center;
    }}
    .report-table td:first-child {{
      text-align: left;
      font-weight: 500;
    }}
    .report-table td.num {{
      font-variant-numeric: tabular-nums;
    }}
    .report-table td.heat-0 {{ background: #f8fafc; }}
    .report-table td.heat-1 {{ background: #e0f2fe; }}
    .report-table td.heat-2 {{ background: #bae6fd; }}
    .report-table td.heat-3 {{ background: #7dd3fc; }}
    .report-table td.heat-4 {{ background: #38bdf8; color: #0c4a6e; font-weight: 700; }}
    .delta-up {{ color: #047857; font-weight: 700; }}
    .delta-down {{ color: #b91c1c; font-weight: 700; }}
    .delta-flat {{ color: #64748b; }}
    .table-note {{ margin: 6px 0 0; font-size: 12px; color: #475569; }}
    .report-figure {{
      margin: 18px auto 20px;
      text-align: center;
      break-inside: avoid;
    }}
    .report-figure img {{
      display: block;
      max-width: 100%;
      max-height: 360px;
      width: auto;
      height: auto;
      margin: 0 auto;
    }}
    .report-figure figcaption {{
      margin-top: 8px;
      font-size: 12px;
      color: #64748b;
      text-align: center;
    }}
    .report-kpi-wrap {{
      margin: 14px 0 18px;
      break-inside: avoid;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 10px;
    }}
    .kpi-box {{
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      border-radius: 6px;
      padding: 10px 12px;
      text-align: center;
    }}
    .kpi-label {{ font-size: 12px; color: #64748b; }}
    .kpi-value {{ font-size: 20px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; color: #0f172a; }}
    .kpi-unit {{ font-size: 11px; color: #94a3b8; }}
    .report-list {{
      margin: 6px 0 12px;
      padding-left: 22px;
      color: #334155;
    }}
    .report-list li {{
      margin-bottom: 6px;
    }}
    .appendix {{
      margin-top: 36px;
      padding-top: 16px;
      border-top: 1px solid #e2e8f0;
    }}
    .appendix-item {{
      border: 1px solid #e2e8f0;
      border-radius: 6px;
      margin-bottom: 10px;
      padding: 8px 12px;
      background: #f8fafc;
    }}
    .appendix-item summary {{
      cursor: pointer;
      font-size: 12.5px;
      font-weight: 600;
      color: #334155;
    }}
    .appendix-item pre {{
      margin: 10px 0 2px;
      background: #0f172a;
      color: #e2e8f0;
      padding: 10px 12px;
      border-radius: 6px;
      overflow-x: auto;
      font-size: 11.5px;
      line-height: 1.55;
    }}
    @media (max-width: 640px) {{
      .paper {{ padding: 28px 20px; }}
      .cover-page {{ padding: 64px 12px; }}
    }}
    @media print {{
      body {{ background: #ffffff; padding: 0; }}
      .paper {{ max-width: none; box-shadow: none; padding: 0; border-radius: 0; }}
      .cover-page {{
        border-bottom: none;
        margin-bottom: 0;
        padding: 210px 24px 0;
        page-break-after: always;
      }}
      h2, h3 {{ break-after: avoid; }}
    }}
  </style>
</head>
<body>
  <main class="paper">
    <section class="cover-page">
      <h1>{_esc(title)}</h1>
      <p class="cover-subtitle">{_esc(subtitle)}</p>
      <p class="cover-meta">数据来源：{_esc("、".join(datasets) or "已选分析看板")}（{_esc(period_text)}）</p>
      <p class="cover-meta">适用场景：{_esc(scenario)}</p>
      <p class="cover-meta">生成时间：{_esc(generated_at)} · 生成引擎：{_esc(engine_note)}</p>
    </section>

    <section class="chapter">
      <h2><span class="sec-no">一、</span>报告概述</h2>
      <p class="prose">{_esc(synthesis.overview_lead)}</p>
      <p class="prose">{_esc(synthesis.overview_summary)}</p>
    </section>

    <section class="chapter">
      <h2><span class="sec-no">二、</span>整体经营概况</h2>
      <h3>2.1 核心指标总览</h3>
      {overview_table_html or '<p class="prose muted">所选卡片暂无可汇总的指标数值。</p>'}
      <h3>2.2 整体经营判断</h3>
      <p class="prose">{_esc(synthesis.overall_judgement)}</p>
    </section>

    {''.join(topic_blocks)}
    {diag_html}
    {warn_html}
    {rec_html}
    {appendix_html}
  </main>
</body>
</html>"""
