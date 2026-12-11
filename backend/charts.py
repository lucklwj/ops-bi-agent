"""Chart selection: the model/compiler decides *what* to show, this module decides *how*."""

from __future__ import annotations

from statistics import mean

from .models import ChartSpec, DatasetMeta, MetricRef, QuerySpec, ResultSet


VIEW_LABELS = {
    "period": "期间",
    "segment": "客户分层",
    "campaign_no": "活动轮次",
    "category": "品类",
    "r_days": "最近购买距今天数",
    "f_orders": "订单数",
    "m_spend": "累计消费",
    "r_score": "R 得分",
    "f_score": "F 得分",
    "m_score": "M 得分",
}


def _labels(meta: DatasetMeta, metrics: list[MetricRef], columns: list[str]) -> dict[str, str]:
    labels = {column["name"]: column.get("label", column["name"]) for column in meta.columns}
    labels.update(VIEW_LABELS)
    for metric in metrics:
        labels[metric.id] = metric.name
    return {column: labels.get(column, column) for column in columns}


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

    if spec.chart:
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
    if chart_type != "kpi" and not non_metric:
        chart_type = "kpi"

    number_format = {metric.id: metric.format for metric in metrics}
    labels = _labels(meta, metrics, columns)

    note_parts = []
    if spec.time and spec.time.range:
        note_parts.append(f"区间 {spec.time.range.start} ~ {spec.time.range.end}")
    if result.truncated:
        note_parts.append(f"结果已截断为前 {result.row_count} 行")

    x_field = "period" if chart_type == "line" and "period" in columns else (dims[0] if dims else None)
    chart = ChartSpec(
        type=chart_type,
        x=x_field,
        y=metric_ids,
        series="period" if "period" in columns and chart_type != "line" else None,
        title=spec.title or "、".join(metric.name for metric in metrics),
        number_format=number_format,
        labels=labels,
        unit=meta.unit,
        note="；".join(note_parts) or None,
    )

    if chart_type == "bar" and len(metric_ids) == 1 and dims:
        index = columns.index(metric_ids[0])
        values = [float(row[index]) for row in result.rows if isinstance(row[index], (int, float))]
        if len(values) > 2:
            chart.annotations = [{"kind": "avg_line", "value": round(mean(values), 6)}]
    return chart
