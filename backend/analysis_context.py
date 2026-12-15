"""Deterministic session analysis memory.

The model must never invent anchors such as "the month that dropped". This module
derives them from the resolved spec and the actual result set, keeps the payload
small, and exposes a compact string for the planner prompt.
"""

from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from .models import DatasetMeta, Insight, QuerySpec, ResultSet

MAX_CONTEXT_CHARS = 4096
MAX_FINDINGS = 5
MAX_ANCHORS = 4
MAX_FILTERS = 6


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)[:120]


def load_context(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict) or value.get("version") != 1:
        return {}
    return value


def _metric_column(spec: QuerySpec, result: ResultSet) -> str | None:
    for metric in spec.metrics:
        if metric in result.columns:
            return metric
    return None


def _period_value(value: Any, grain: str | None) -> str:
    """Normalize a period to the grain the user asked for (month -> YYYY-MM)."""
    text = value.isoformat() if isinstance(value, (datetime, date)) else str(value)
    if not re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text
    if grain == "year":
        return text[:4]
    if grain == "quarter":
        month = int(text[5:7])
        return f"{text[:4]} Q{(month - 1) // 3 + 1}"
    if grain == "month":
        return text[:7]
    return text[:10]


def _period_range(value: Any, grain: str | None, anchor: date | None) -> dict[str, str] | None:
    text = value.isoformat() if isinstance(value, (datetime, date)) else str(value)
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if not match:
        return None
    point = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    if grain == "year":
        start, end = date(point.year, 1, 1), date(point.year, 12, 31)
    elif grain == "quarter":
        quarter_start = (point.month - 1) // 3 * 3 + 1
        start = date(point.year, quarter_start, 1)
        end_month = quarter_start + 2
        end = date(point.year, end_month, calendar.monthrange(point.year, end_month)[1])
    elif grain == "month":
        start = point.replace(day=1)
        end = date(point.year, point.month, calendar.monthrange(point.year, point.month)[1])
    else:
        start = end = point
    if anchor and end > anchor:
        end = anchor
    if start > end:
        return None
    return {"start": start.isoformat(), "end": end.isoformat()}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _derive_anchors(spec: QuerySpec, result: ResultSet, anchor: date | None = None) -> list[dict[str, Any]]:
    if spec.compare:
        # The period column holds current/previous literals, not dates.
        return []
    metric = _metric_column(spec, result)
    if metric is None or not result.rows:
        return []
    anchor_specs = []
    if "period" in result.columns:
        anchor_specs.append(("period", "period"))
    if spec.dimensions and spec.dimensions[0] in result.columns:
        anchor_specs.append((spec.dimensions[0], "group"))

    anchors: list[dict[str, Any]] = []
    metric_index = result.columns.index(metric)
    grain = spec.time.grain if spec.time else None
    for field, kind in anchor_specs:
        index = result.columns.index(field)
        numeric = [
            row
            for row in result.rows
            if index < len(row)
            and row[index] is not None
            and _is_number(row[metric_index])
        ]
        if not numeric:
            continue
        best = max(numeric, key=lambda row: row[metric_index])
        worst = min(numeric, key=lambda row: row[metric_index])
        if kind == "period":
            range_value = _period_range(best[index], grain, anchor)
            anchors.append(
                {
                    "kind": "peak_period",
                    "field": field,
                    "value": _period_value(best[index], grain),
                    "range": range_value,
                    "label": f"{metric} 最高",
                }
            )
            anchors.append(
                {
                    "kind": "trough_period",
                    "field": field,
                    "value": _period_value(worst[index], grain),
                    "range": _period_range(worst[index], grain, anchor),
                    "label": f"{metric} 最低",
                }
            )
        else:
            anchors.append(
                {
                    "kind": "top_group",
                    "field": field,
                    "value": _jsonable(best[index]),
                    "label": f"{metric} 最高分组",
                }
            )
    return anchors


def build_context(
    existing: dict[str, Any],
    question: str,
    spec: QuerySpec,
    result: ResultSet,
    insight: Insight,
    turn_id: str,
    meta: DatasetMeta,
    extra_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    goal = (existing.get("goal") or question.strip())[:80]
    filters = [
        {"field": flt.field, "op": flt.op, "value": _jsonable(flt.value)}
        for flt in spec.filters
    ][:MAX_FILTERS]
    time_range = spec.time.range if spec.time else None

    candidates: list[dict[str, Any]] = [
        *existing.get("anchors", []),
        *_derive_anchors(spec, result, meta.anchor),
    ]
    for step in extra_steps or []:
        step_spec = step.get("spec")
        step_result = step.get("result")
        if isinstance(step_spec, QuerySpec) and isinstance(step_result, ResultSet):
            candidates.extend(_derive_anchors(step_spec, step_result, meta.anchor))
        anomaly = step.get("anomaly")
        if isinstance(anomaly, dict):
            candidates.append(
                {
                    "kind": "anomaly_period",
                    "field": "period",
                    "value": anomaly.get("label"),
                    "range": {
                        "start": anomaly["start"].isoformat(),
                        "end": anomaly["end"].isoformat(),
                    },
                    "label": "异常下跌月",
                }
            )

    # Same kind/field keeps the newest value, so an old peak does not linger.
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for anchor in candidates:
        if not isinstance(anchor, dict):
            continue
        value = anchor.get("value")
        if value is None or str(value) == "None":
            continue
        deduped[(str(anchor.get("kind")), str(anchor.get("field")))] = anchor
    anchors = list(deduped.values())[-MAX_ANCHORS:]

    findings = [str(item) for item in existing.get("findings", []) if item]
    findings.extend(fact.text for fact in insight.facts if fact.text)
    findings = findings[-MAX_FINDINGS:]

    context: dict[str, Any] = {
        "version": 1,
        "goal": goal,
        "dataset_id": meta.id,
        "confirmed": {
            "source": spec.source,
            "metrics": list(spec.metrics),
            "dimensions": list(spec.dimensions),
            "time": (
                {
                    "start": time_range.start.isoformat() if time_range else None,
                    "end": time_range.end.isoformat() if time_range else None,
                    "grain": spec.time.grain if spec.time else None,
                }
                if time_range
                else None
            ),
            "filters": filters,
        },
        "anchors": anchors,
        "findings": findings,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "last_turn_id": turn_id,
    }

    while len(json.dumps(context, ensure_ascii=False, default=str)) > MAX_CONTEXT_CHARS:
        if context["findings"]:
            context["findings"].pop(0)
        elif context["anchors"]:
            context["anchors"].pop(0)
        elif context["confirmed"]["filters"]:
            context["confirmed"]["filters"].pop(0)
        else:
            context.pop("findings", None)
            context["goal"] = context["goal"][:40]
            break
    return context


FOLLOWUP_RE = re.compile(
    r"只看|只要|去掉|取消|改成|换成|换个|按.{0,12}拆解|拆解|各国|分国家|"
    r"峰值|表现|再看|其中|另外|继续|刚才|那个|这个|上一步|上面|该月|"
    r"那(?:个|年|月|\s*\d{1,2}\s*月)|第\s*\d+\s*个月"
)


def is_followup(question: str) -> bool:
    return bool(FOLLOWUP_RE.search(question or ""))


def render_memory(
    context: dict[str, Any],
    dataset_id: str,
    followup: bool = True,
    compact: bool = False,
) -> str | None:
    """Compact prompt block; a different dataset or independent question only gets the goal."""
    if not context:
        return None
    goal = str(context.get("goal") or "").strip()
    if context.get("dataset_id") != dataset_id:
        return f"会话目标：{goal}" if goal else None
    if compact:
        payload = {
            "goal": goal,
            "confirmed": context.get("confirmed") or {},
            "anchors": list(context.get("anchors") or [])[-2:],
        }
        text = json.dumps(payload, ensure_ascii=False, default=str)
        if len(text) > 900:
            payload["anchors"] = payload["anchors"][-1:]
            text = json.dumps(payload, ensure_ascii=False, default=str)
        return text[:900]
    if not followup:
        return (
            f"会话目标：{goal}（本轮是新问题，不要把历史过滤条件/维度带进来）"
            if goal
            else None
        )
    payload = {key: value for key, value in context.items() if key != "updated_at"}
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > 2000:
        payload.pop("findings", None)
        text = json.dumps(payload, ensure_ascii=False, default=str)[:2000]
    return text


def dump_context(context: dict[str, Any]) -> str:
    return json.dumps(context, ensure_ascii=False, default=str)
