"""Bounded 2-step diagnostic: trend first, then drill into the worst month.

Deterministic by design: the anomaly month and the drilldown dimension come from
the semantic layer and the actual result, not from another model call.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

from .config import SETTINGS
from .models import DatasetMeta, QuerySpec, ResultSet, TimeRange, TimeSpec

DIAGNOSTIC_RE = re.compile(r"为什么|为何|原因|归因|下跌|下降|下滑|掉了|异常|怎么回事|怎么回")
DIMENSION_PREFERENCE = (
    "country",
    "category",
    "segment",
    "education_level",
    "marital_group",
    "channel",
    "description",
    "stock_code",
)


def should_diagnose(question: str, meta: DatasetMeta) -> bool:
    if not SETTINGS.multi_step_enabled:
        return False
    if not meta.time_field:
        return False
    if not meta.capabilities.get("transaction_grain", False):
        return False
    return bool(DIAGNOSTIC_RE.search(question or ""))


def _period_date(value: Any) -> date | None:
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _month_bounds(period: date, anchor: date | None) -> tuple[date, date]:
    start = period.replace(day=1)
    end = date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])
    if anchor and end > anchor:
        end = anchor
    return start, end


def detect_anomaly(spec: QuerySpec, result: ResultSet, anchor: date | None = None) -> dict[str, Any] | None:
    """Find the month with the largest negative period-over-period change."""
    if "period" not in result.columns:
        return None
    metric = next((item for item in spec.metrics if item in result.columns), None)
    if metric is None:
        return None
    period_index = result.columns.index("period")
    metric_index = result.columns.index(metric)

    points: list[tuple[date, float, str]] = []
    for row in result.rows:
        point = _period_date(row[period_index])
        value = row[metric_index]
        if point is None or not isinstance(value, (int, float)):
            continue
        points.append((point, float(value), str(row[period_index])))
    points.sort(key=lambda item: item[0])
    if len(points) < 3:
        return None
    if anchor and anchor.day < calendar.monthrange(anchor.year, anchor.month)[1]:
        # The anchor month is a partial period (e.g. 2011-12-09); a fake drop at
        # the boundary must not become the drilldown target.
        points = [
            point
            for point in points
            if not (point[0].year == anchor.year and point[0].month == anchor.month)
        ]
        if len(points) < 3:
            return None

    worst = None
    for previous, current in zip(points, points[1:]):
        delta = current[1] - previous[1]
        pct = delta / abs(previous[1]) if previous[1] else None
        if delta >= 0:
            continue
        if worst is None or delta < worst["delta"]:
            start, end = _month_bounds(current[0], anchor)
            worst = {
                "metric": metric,
                "period": current[2],
                "label": start.strftime("%Y-%m"),
                "start": start,
                "end": end,
                "current": current[1],
                "previous": previous[1],
                "delta": delta,
                "pct": round(pct, 4) if pct is not None else None,
                "previous_period": previous[2],
            }
    return worst


def pick_dimension(meta: DatasetMeta, source: str) -> tuple[str, str] | None:
    """Choose a low-cardinality business dimension available on this source."""
    if source == meta.table:
        columns = {column["name"]: column for column in meta.columns}
    else:
        view = meta.views.get(source, {})
        columns = {name: {"name": name, "distinct": 0, "type": ""} for name in view.get("columns", [])}

    for name in DIMENSION_PREFERENCE:
        column = columns.get(name)
        if not column:
            continue
        distinct = int(column.get("distinct") or 0)
        if 1 < distinct <= 80:
            return name, column.get("label") or name
    return None


def build_drill_spec(
    meta: DatasetMeta,
    base: QuerySpec,
    anomaly: dict[str, Any],
    dimension: str,
    dimension_label: str | None = None,
) -> QuerySpec:
    start: date = anomaly["start"]
    end: date = anomaly["end"]
    return base.model_copy(
        deep=True,
        update={
            "intent": "breakdown",
            "dimensions": [dimension],
            "filters": list(base.filters),
            "time": TimeSpec(range=TimeRange(start=start, end=end), grain="month"),
            "compare": False,
            "limit": 10,
            "sort": "metric_desc",
            "chart": "bar",
            "title": f"{anomaly['label']} 的{dimension_label or dimension}贡献",
            "assumptions": [
                *base.assumptions,
                f"自动下钻：{anomaly['label']} 环比下降，按 {dimension_label or dimension} 拆解贡献",
            ],
        },
    )
