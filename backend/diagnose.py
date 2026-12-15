"""Bounded 2-step diagnostic: trend first, then drill into the worst month.

Deterministic by design: the anomaly month and the drilldown dimension come from
the semantic layer and the actual result, not from another model call.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from decimal import Decimal
from typing import Any

from .config import SETTINGS
from .models import DatasetMeta, QuerySpec, ResultSet, TimeRange, TimeSpec

DIAGNOSTIC_RE = re.compile(r"下跌|下降|下滑|回落|走低|减少|变差|掉了|跌了")
ADAPTIVE_DIAGNOSTIC_RE = re.compile(r"为什么|为何|原因|异常|归因")
EXPLICIT_TIME_RE = re.compile(
    r"\d{4}\s*[-/年]\s*\d{1,2}|\d{4}-\d{2}|\d{1,2}\s*月"
)
EXPLICIT_MONTH_RE = re.compile(
    r"(?:(?P<year>20\d{2})\s*[-/年]\s*)?(?P<month>\d{1,2})\s*月"
    r"|(?P<iso_year>20\d{2})-(?P<iso_month>\d{2})"
)
VIEW_DISTINCT_HINTS = {
    "segment": 5,
    "campaign_no": 6,
    "category": 7,
    "accepted": 2,
}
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
    text = question or ""
    if EXPLICIT_TIME_RE.search(text):
        # "为什么 2011-04 英国 GMV 下跌" is a targeted question; do not replace
        # its month/dimension with a generic 12-month template.
        return False
    return bool(DIAGNOSTIC_RE.search(text))


def should_route_diagnostic(question: str, meta: DatasetMeta) -> bool:
    """Whether a non-obvious question is worth an optional router decision.

    This is a candidate gate only; the model still decides whether the second
    step is useful.  Explicit time/compare/new-topic issues must not be guessed
    into a generic drilldown.
    """
    if not SETTINGS.multi_step_enabled or not SETTINGS.adaptive_router_enabled:
        return False
    if not meta.time_field or not meta.capabilities.get("transaction_grain", False):
        return False
    text = question or ""
    if EXPLICIT_TIME_RE.search(text):
        return False
    return bool(ADAPTIVE_DIAGNOSTIC_RE.search(text))


def source_has_time(meta: DatasetMeta, source: str) -> bool:
    if source == meta.table:
        allowed = meta.column_names()
    else:
        allowed = set(meta.views.get(source, {}).get("columns", []))
    return bool(meta.time_field) and meta.time_field in allowed


def explicit_month_range(question: str, anchor: date | None = None) -> TimeRange | None:
    """Parse an explicitly named month; the user's date beats planner defaults.

    Only a single, unambiguous month qualifies. Multi-month ranges/comparisons,
    relative phrases like 近1月, and explicit dates are left to the planner.
    """
    text = question or ""
    matches = list(EXPLICIT_MONTH_RE.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    before = text[max(0, match.start() - 3) : match.start()]
    if "近" in before or "前" in before:
        return None
    if re.search(r"到|至|~|～|—|对比|相比", text):
        return None
    if re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}\s*日", text):
        return None

    year_text = match.group("year") or match.group("iso_year")
    month_text = match.group("month") or match.group("iso_month")
    year = int(year_text) if year_text else (anchor.year if anchor else date.today().year)
    month = int(month_text)
    if not 1 <= month <= 12:
        return None
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    if anchor and end > anchor:
        end = anchor
    if start > end:
        return None
    return TimeRange(start=start, end=end)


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


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def detect_anomaly(spec: QuerySpec, result: ResultSet, anchor: date | None = None) -> dict[str, Any] | None:
    """Find the month with the largest negative period-over-period change."""
    if spec.compare:
        return None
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
        if point is None or not _is_number(value):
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
        # Missing months are not a period-over-period comparison.
        if (current[0].year - previous[0].year) * 12 + (current[0].month - previous[0].month) != 1:
            continue
        delta = current[1] - previous[1]
        if delta >= 0:
            continue
        pct = delta / abs(previous[1]) if previous[1] else None
        if worst is None:
            better = True
        elif pct is not None and worst["pct"] is not None:
            better = pct < worst["pct"]
        elif pct is not None:
            better = True
        elif worst["pct"] is not None:
            better = False
        else:
            better = delta < worst["delta"]
        if not better:
            continue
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
    numeric_types = {"double", "bigint", "integer", "float", "int", "decimal"}

    if source == meta.table:
        candidates = []
        for column in meta.columns:
            name = column["name"]
            if name == meta.time_field or column.get("is_constant"):
                continue
            distinct = int(column.get("distinct") or 0)
            column_type = str(column.get("type") or "").lower()
            if 1 < distinct <= 80 and column_type not in numeric_types:
                candidates.append(column)
        for preferred in DIMENSION_PREFERENCE:
            match = next((column for column in candidates if column["name"] == preferred), None)
            if match:
                return match["name"], match.get("label") or match["name"]
        if candidates:
            chosen = sorted(candidates, key=lambda column: int(column.get("distinct") or 0))[0]
            return chosen["name"], chosen.get("label") or chosen["name"]
        return None

    view_columns = list(meta.views.get(source, {}).get("columns", []))
    for preferred in DIMENSION_PREFERENCE:
        if preferred in view_columns and preferred in VIEW_DISTINCT_HINTS:
            return preferred, preferred
    for name in view_columns:
        if name in VIEW_DISTINCT_HINTS:
            return name, name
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
