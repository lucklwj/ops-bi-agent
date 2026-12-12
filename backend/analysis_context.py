"""Deterministic session analysis memory.

The model must never invent anchors such as "the month that dropped". This module
derives them from the resolved spec and the actual result set, keeps the payload
small, and exposes a compact string for the planner prompt.
"""

from __future__ import annotations

import json
from datetime import date, datetime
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
    if grain == "year":
        return text[:4]
    if grain == "quarter" and len(text) >= 7:
        month = int(text[5:7])
        return f"{text[:4]} Q{(month - 1) // 3 + 1}"
    if grain == "month" and len(text) >= 7:
        return text[:7]
    return text[:10]


def _derive_anchors(spec: QuerySpec, result: ResultSet) -> list[dict[str, Any]]:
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
    for field, kind in anchor_specs:
        index = result.columns.index(field)
        numeric = [
            row
            for row in result.rows
            if index < len(row) and isinstance(row[metric_index], (int, float))
        ]
        if not numeric:
            continue
        best = max(numeric, key=lambda row: row[metric_index])
        worst = min(numeric, key=lambda row: row[metric_index])
        grain = spec.time.grain if spec.time else None
        best_value = _period_value(best[index], grain) if kind == "period" else _jsonable(best[index])
        anchors.append(
            {
                "kind": f"peak_{kind}" if kind == "period" else "top_group",
                "field": field,
                "value": best_value,
                "label": f"{metric} 最高",
            }
        )
        if kind == "period":
            anchors.append(
                {
                    "kind": "trough_period",
                    "field": field,
                    "value": _period_value(worst[index], grain),
                    "label": f"{metric} 最低",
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
) -> dict[str, Any]:
    goal = (existing.get("goal") or question.strip())[:80]
    filters = [
        {"field": flt.field, "op": flt.op, "value": _jsonable(flt.value)}
        for flt in spec.filters
    ][:MAX_FILTERS]
    time_range = spec.time.range if spec.time else None

    anchors: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for anchor in [*existing.get("anchors", []), *_derive_anchors(spec, result)]:
        if not isinstance(anchor, dict):
            continue
        key = (str(anchor.get("kind")), str(anchor.get("field")), str(anchor.get("value")))
        if key in seen or not key[2] or key[2] == "None":
            continue
        seen.add(key)
        anchors.append(anchor)
    anchors = anchors[-MAX_ANCHORS:]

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


def render_memory(context: dict[str, Any], dataset_id: str) -> str | None:
    """Compact prompt block; a different dataset only inherits the goal."""
    if not context:
        return None
    if context.get("dataset_id") != dataset_id:
        goal = str(context.get("goal") or "").strip()
        return f"会话目标：{goal}" if goal else None
    payload = {key: value for key, value in context.items() if key != "updated_at"}
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > 2000:
        payload.pop("findings", None)
        text = json.dumps(payload, ensure_ascii=False, default=str)[:2000]
    return text


def dump_context(context: dict[str, Any]) -> str:
    return json.dumps(context, ensure_ascii=False, default=str)
