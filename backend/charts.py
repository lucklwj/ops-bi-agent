"""Chart selection: the model/compiler decides *what* to show, this module decides *how*."""

from __future__ import annotations

from statistics import mean

from .analysis_summary import summarize
from .models import ChartSpec, DatasetMeta, MetricRef, QuerySpec, ResultSet


VIEW_LABELS = {
    "period": "期间",
    "current": "本期",
    "previous": "上期",
    "segment": "客户分层",
    "campaign_no": "活动轮次",
    "category": "品类",
    "r_days": "最近购买距今天数",
    "f_orders": "订单数",
    "m_spend": "累计消费",
    "r_score": "R 得分",
    "f_score": "F 得分",
    "m_score": "M 得分",
    "cohort_month": "首购月份",
    "cohort_size": "首购客户数",
    "retained_m1": "第 1 个月回访",
    "retained_m2": "第 2 个月回访",
    "retained_m3": "第 3 个月回访",
    "retained_m4": "第 4 个月回访",
    "retained_m5": "第 5 个月回访",
    "retained_m6": "第 6 个月回访",
    "retained_m7": "第 7 个月回访",
    "retained_m8": "第 8 个月回访",
    "retained_m9": "第 9 个月回访",
    "retained_m10": "第 10 个月回访",
    "retained_m11": "第 11 个月回访",
    "retained_m12": "第 12 个月回访",
}


def _labels(meta: DatasetMeta, metrics: list[MetricRef], columns: list[str]) -> dict[str, str]:
    labels = {column["name"]: column.get("label", column["name"]) for column in meta.columns}
    labels.update(VIEW_LABELS)
    for metric in metrics:
        labels[metric.id] = metric.name
    for column in columns:
        labels.setdefault(column, column)
    return labels


def _analysis_chart(
    spec: QuerySpec,
    meta: DatasetMeta,
    metrics: list[MetricRef],
    result: ResultSet,
    *,
    note_parts: list[str],
) -> ChartSpec | None:
    columns = result.columns
    labels = _labels(meta, metrics, columns)
    kind = spec.intent
    if kind == "cohort":
        retention = [column for column in columns if column.startswith("retention_")]
        labels.update({"cohort": "首购周期", "cohort_size": "队列规模"})
        for index, column in enumerate(retention, start=1):
            labels[column] = f"第 {index} 期留存"
        return ChartSpec(
            type="heatmap",
            x="cohort",
            y=retention,
            title=spec.title or "同期群留存",
            labels=labels,
            number_format={column: "percent" for column in retention},
            note="；".join(note_parts) or None,
            analysis_kind="cohort",
            model_summary=summarize("cohort", columns, result.rows),
        )
    if kind == "funnel":
        labels.update(
            {
                "step": "环节",
                "entities": "人数",
                "step_conversion": "环节转化率",
                "overall_conversion": "累计转化率",
                "dropoff": "流失率",
            }
        )
        return ChartSpec(
            type="funnel",
            x="step",
            y=["entities"],
            title=spec.title or "转化漏斗",
            labels=labels,
            number_format={
                "entities": "integer",
                "step_conversion": "percent",
                "overall_conversion": "percent",
                "dropoff": "percent",
            },
            note="；".join(note_parts) or None,
            analysis_kind="funnel",
            model_summary=summarize("funnel", columns, result.rows),
        )
    if kind == "pareto":
        labels.update(
            {
                "dimension": labels.get(spec.dimensions[0] if spec.dimensions else "dimension", "维度"),
                "metric": metrics[0].name if metrics else "指标",
                "cumulative_share": "累计占比",
                "total_items": "全量对象数",
            }
        )
        metric_format = metrics[0].format if metrics else "number"
        return ChartSpec(
            type="pareto",
            x="dimension",
            y=["metric"],
            title=spec.title or "帕累托分析",
            labels=labels,
            number_format={
                "metric": metric_format,
                "cumulative_share": "percent",
                "total_items": "integer",
            },
            note="；".join(note_parts) or None,
            analysis_kind="pareto",
            model_summary=summarize("pareto", columns, result.rows),
        )
    if kind == "period_compare":
        metric_format = metrics[0].format if metrics else "number"
        labels.update(
            {
                "dimension": labels.get(spec.dimensions[0] if spec.dimensions else "dimension", "维度"),
                "current": "本期",
                "previous": "上期",
                "qoq": "环比",
                "last_year": "去年同期",
                "yoy": "同比",
            }
        )
        return ChartSpec(
            type="table",
            x="dimension" if "dimension" in columns else None,
            y=["current", "previous", "qoq", "last_year", "yoy"],
            title=spec.title or "标准同环比表",
            labels=labels,
            number_format={
                "current": metric_format,
                "previous": metric_format,
                "last_year": metric_format,
                "qoq": "percent",
                "yoy": "percent",
            },
            note="；".join(note_parts) or None,
            analysis_kind="period_compare",
            model_summary=summarize("period_compare", columns, result.rows),
        )
    return None


def build_chart(
    spec: QuerySpec,
    meta: DatasetMeta,
    metrics: list[MetricRef],
    result: ResultSet,
) -> ChartSpec:
    columns = result.columns
    metric_ids = [metric.id for metric in metrics if metric.id in columns]
    non_metric = [column for column in columns if column not in metric_ids]
    dims = [column for column in non_metric if column != "period"]
    has_period = "period" in columns
    is_compare = bool(spec.compare)

    if is_compare:
        # A two-row "this period vs last period" result has no dimension to plot;
        # a table is honest, while a grouped bar needs at least one dimension.
        chart_type = "table" if not dims else "bar"
    elif spec.chart:
        chart_type = spec.chart
    elif spec.intent == "kpi":
        chart_type = "kpi"
    elif spec.intent == "trend":
        chart_type = "line"
    elif spec.intent == "compare":
        chart_type = "bar"
    elif spec.intent == "detail":
        chart_type = "table"
    elif len(metric_ids) == 1 and metrics[0].default_chart == "pie" and len(dims) == 1:
        chart_type = "pie"
    else:
        chart_type = "bar"

    if chart_type == "pie" and len(dims) != 1:
        chart_type = "bar"
    if chart_type not in {"kpi", "table"} and not non_metric:
        chart_type = "kpi"

    number_format = {metric.id: metric.format for metric in metrics}
    labels = _labels(meta, metrics, columns)

    note_parts = []
    if spec.time and spec.time.range:
        note_parts.append(f"区间 {spec.time.range.start} ~ {spec.time.range.end}")
    if result.truncated:
        note_parts.append(f"结果已截断为前 {result.row_count} 行")

    analysis_chart = _analysis_chart(
        spec, meta, metrics, result, note_parts=note_parts
    )
    if analysis_chart is not None:
        return analysis_chart

    if is_compare and dims and has_period:
        x_field: str | None = dims[0]
        series_field: str | None = "period"
    elif has_period and not dims and chart_type != "kpi":
        # Trend rendered as a bar still needs the period axis.
        x_field = "period"
        series_field = None
    else:
        x_field = dims[0] if dims else None
        series_field = None

    chart = ChartSpec(
        type=chart_type,
        x=x_field,
        y=metric_ids,
        series=series_field,
        grain=spec.time.grain if spec.time else None,
        title=spec.title or "、".join(metric.name for metric in metrics),
        number_format=number_format,
        labels=labels,
        unit=meta.unit,
        note="；".join(note_parts) or None,
    )

    if chart_type == "bar" and len(metric_ids) == 1 and dims and not is_compare:
        index = columns.index(metric_ids[0])
        values = [float(row[index]) for row in result.rows if isinstance(row[index], (int, float))]
        if len(values) > 2:
            chart.annotations = [{"kind": "avg_line", "value": round(mean(values), 6)}]
    return chart
