"""Deterministic, model-free dataset inspection.

The checks are intentionally small and explainable: a monthly movement, a
missing-data warning, and a top-share concentration warning. Each actionable
finding carries a pre-validated QuerySpec so the UI can run it without another
planning call.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .compile import compile_spec, resolve_spec
from .diagnose import detect_anomaly, pick_dimension
from .duck import DuckSession
from .models import DatasetMeta, MetricRef, QuerySpec, ResultSet, TimeSpec
from .sqlguard import allowed_tables_for, guard_sql


def _jsonable(value: Any) -> Any:
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 6)
    return value


def _run(meta: DatasetMeta, metrics: dict[str, MetricRef], duck: DuckSession, spec: QuerySpec) -> tuple[QuerySpec, ResultSet]:
    resolved = resolve_spec(spec, meta, metrics)
    compiled = compile_spec(resolved, meta, metrics)
    guard = guard_sql(compiled.sql, allowed_tables_for(meta))
    if not guard.ok:
        raise ValueError(guard.reason)
    result = duck.query(compiled.sql)
    return resolved, result


def _pick_metric(meta: DatasetMeta, metrics: dict[str, MetricRef]) -> MetricRef | None:
    if "gmv" in metrics:
        return metrics["gmv"]
    candidates = [
        metric
        for metric in metrics.values()
        if metric.kind == "simple"
        and metric.source == meta.table
        and metric.id not in {"rows"}
        and metric.expr
    ]
    return candidates[0] if candidates else None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _period_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _time_findings(
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
    duck: DuckSession,
) -> list[dict[str, Any]]:
    if not meta.time_field or not meta.capabilities.get("transaction_grain"):
        return []
    metric = _pick_metric(meta, metrics)
    if metric is None:
        return []
    try:
        spec = QuerySpec(
            dataset_id=meta.id,
            source=metric.source,
            intent="trend",
            metrics=[metric.id],
            time=TimeSpec(relative="近12个月", grain="month"),
            limit=24,
            sort="dim",
            chart="line",
        )
        resolved, result = _run(meta, metrics, duck, spec)
    except Exception:  # noqa: BLE001 - inspection is best effort
        return []
    if "period" not in result.columns or metric.id not in result.columns:
        return []
    findings: list[dict[str, Any]] = []
    anomaly = detect_anomaly(resolved, result, meta.anchor)
    p_index = result.columns.index("period")
    m_index = result.columns.index(metric.id)
    points: list[tuple[date, float, Any]] = []
    for row in result.rows:
        point = _period_date(row[p_index])
        value = row[m_index]
        if point is None or not _is_number(value):
            continue
        if meta.anchor and point.year == meta.anchor.year and point.month == meta.anchor.month and meta.anchor.day < 28:
            continue
        points.append((point, float(value), row[p_index]))
    points.sort(key=lambda item: item[0])

    def movement(item: tuple[tuple[date, float, Any], tuple[date, float, Any]]) -> float:
        previous, current = item
        if not previous[1]:
            return 0.0
        return (current[1] - previous[1]) / abs(previous[1])

    movements = [
        (movement((previous, current)), previous, current)
        for previous, current in zip(points, points[1:])
        if (current[0].year - previous[0].year) * 12 + (current[0].month - previous[0].month) == 1
    ]
    if anomaly and anomaly.get("pct") is not None and anomaly["pct"] <= -0.2:
        findings.append(
            {
                "id": f"time_drop:{metric.id}:{anomaly['label']}",
                "kind": "trend_drop",
                "severity": "warning",
                "title": f"{metric.name}出现明显环比下降",
                "detail": f"{anomaly['label']} 较上月下降约 {abs(anomaly['pct']) * 100:.1f}%，建议先看趋势再拆解。",
                "evidence": {
                    "metric": metric.id,
                    "period": anomaly["label"],
                    "pct": anomaly["pct"],
                },
                "action": {
                    "type": "run_spec",
                    "kind": "time_drop",
                    "title": f"查看 {metric.name} 近 12 个月趋势",
                    "question": f"近 12 个月 {metric.name} 月度趋势",
                    "spec": resolved.model_dump(mode="json"),
                },
            }
        )
    spikes = [item for item in movements if item[0] >= 0.2]
    if spikes:
        best = max(spikes, key=lambda item: item[0])
        current = best[2]
        label = str(current[2])[:7]
        findings.append(
            {
                "id": f"time_spike:{metric.id}:{label}",
                "kind": "trend_spike",
                "severity": "info",
                "title": f"{metric.name}出现明显环比上升",
                "detail": f"{label} 较上月上升约 {best[0] * 100:.1f}%。",
                "evidence": {"metric": metric.id, "period": label, "pct": best[0]},
                "action": {
                    "type": "run_spec",
                    "kind": "time_spike",
                    "title": f"查看 {metric.name} 近 12 个月趋势",
                    "question": f"近 12 个月 {metric.name} 月度趋势",
                    "spec": resolved.model_dump(mode="json"),
                },
            }
        )
    return findings


def _missing_findings(meta: DatasetMeta) -> list[dict[str, Any]]:
    findings = []
    for column in sorted(meta.columns, key=lambda item: float(item.get("null_ratio") or 0), reverse=True):
        ratio = float(column.get("null_ratio") or 0)
        if column.get("is_constant") or ratio < 0.2:
            continue
        name = column["name"]
        findings.append(
            {
                "id": f"missing:{name}",
                "kind": "missing",
                "severity": "warning",
                "title": f"字段 {column.get('label') or name} 缺失率较高",
                "detail": f"约 {ratio * 100:.1f}% 的记录为空，做分组统计时请留意口径。",
                "evidence": {"field": name, "null_ratio": ratio},
                "action": {"type": "show_profile", "field": name, "title": "查看字段概览"},
            }
        )
        if len(findings) >= 2:
            break
    return findings


def _concentration_findings(meta: DatasetMeta, metrics: dict[str, MetricRef], duck: DuckSession) -> list[dict[str, Any]]:
    metric = _pick_metric(meta, metrics)
    if metric is None:
        return []
    dimension = pick_dimension(meta, metric.source)
    if dimension is None:
        return []
    field, label = dimension
    try:
        spec = QuerySpec(
            dataset_id=meta.id,
            source=metric.source,
            intent="breakdown",
            metrics=[metric.id],
            dimensions=[field],
            limit=10,
            sort="metric_desc",
            chart="bar",
        )
        resolved, result = _run(meta, metrics, duck, spec)
    except Exception:  # noqa: BLE001
        return []
    if field not in result.columns or metric.id not in result.columns:
        return []
    dim_index = result.columns.index(field)
    metric_index = result.columns.index(metric.id)
    values = [
        (str(row[dim_index]), float(row[metric_index]))
        for row in result.rows
        if _is_number(row[metric_index])
    ]
    total = sum(max(0.0, value) for _, value in values)
    if total <= 0 or len(values) < 3:
        return []
    top_name, top_value = max(values, key=lambda item: item[1])
    share = top_value / total
    if share < 0.5:
        return []
    return [
        {
            "id": f"concentration:{field}:{top_name}",
            "kind": "concentration",
            "severity": "info",
            "title": f"{label}分布较集中",
            "detail": f"「{top_name}」贡献约 {share * 100:.1f}% 的{metric.name}，头部集中度较高。",
            "evidence": {"field": field, "value": top_name, "share": share, "metric": metric.id},
            "action": {
                "type": "run_spec",
                "kind": "concentration",
                "title": f"查看各{label}的{metric.name}",
                "question": f"各{label}的{metric.name}对比",
                "spec": resolved.model_dump(mode="json"),
            },
        }
    ]


def inspect_dataset(meta: DatasetMeta, metrics: dict[str, MetricRef], duck_path: Any) -> list[dict[str, Any]]:
    duck = DuckSession(duck_path, read_only=True)
    try:
        duck.open()
        findings = _time_findings(meta, metrics, duck)
        findings.extend(_missing_findings(meta))
        findings.extend(_concentration_findings(meta, metrics, duck))
    finally:
        duck.close()
    # Keep the panel focused; warnings first, then deterministic order.
    findings.sort(key=lambda item: (0 if item.get("severity") == "warning" else 1, item.get("id", "")))
    return findings[:3]
