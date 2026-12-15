"""Clarification for empty results caused by unknown string values.

The planner can guess a value that is not present in the data.  Instead of
blindly repairing the SQL or asking the model to invent another value, we check
the requested low-cardinality field and offer the real values as clarification
options.  The check is local and works in strict egress mode too: no sample
values are sent to a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .compile import SpecError, compile_spec, resolve_spec
from .duck import DuckSession
from .models import (
    Clarification,
    ClarificationOption,
    DatasetMeta,
    QuerySpec,
)
from .sqlguard import allowed_tables_for, guard_sql

MAX_CARDINALITY = 50
# Must cover every value of a column we call low-cardinality.  Using a smaller
# sample was a correctness bug: a valid value absent from the arbitrary first
# 20 scan rows looked "unknown".
MAX_CANDIDATES = MAX_CARDINALITY


@dataclass
class _Mismatch:
    field: str
    label: str
    invalid: str
    candidates: list[str]
    filter_index: int | None = None
    filter_list_index: int | None = None
    funnel_step_index: int | None = None


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _column(meta: DatasetMeta, field: str) -> dict[str, Any]:
    return next((column for column in meta.columns if column.get("name") == field), {})


def _is_low_cardinality(meta: DatasetMeta, field: str) -> bool:
    column = _column(meta, field)
    distinct = int(column.get("distinct") or 0)
    if distinct <= 0 or distinct > MAX_CARDINALITY:
        return False
    type_name = str(column.get("type") or "").lower()
    return any(token in type_name for token in ("char", "text", "string"))


def _values(duck: DuckSession, meta: DatasetMeta, source: str, field: str) -> list[str]:
    sql = (
        f"SELECT {_quote(field)} FROM {_quote(source)} "
        f"WHERE {_quote(field)} IS NOT NULL GROUP BY 1 "
        f"ORDER BY count(*) DESC, {_quote(field)} LIMIT {MAX_CANDIDATES}"
    )
    guard = guard_sql(sql, allowed_tables_for(meta))
    if not guard.ok:
        return []
    result = duck.query(sql, MAX_CANDIDATES)
    return [str(row[0]) for row in result.rows if row and row[0] is not None]


def _rank(candidates: list[str], target: str) -> list[str]:
    return sorted(
        candidates,
        key=lambda value: (-SequenceMatcher(None, target, value).ratio(), value),
    )


def _missing_filter(
    spec: QuerySpec,
    meta: DatasetMeta,
    duck: DuckSession,
) -> _Mismatch | None:
    for index, flt in enumerate(spec.filters):
        if flt.op not in {"eq", "in"} or not isinstance(flt.value, str | list):
            continue
        if not _is_low_cardinality(meta, flt.field):
            continue
        available = _values(duck, meta, spec.source, flt.field)
        if not available:
            continue
        available_set = set(available)
        label = str(_column(meta, flt.field).get("label") or flt.field)
        if flt.op == "eq" and isinstance(flt.value, str):
            if flt.value in available_set:
                continue
            candidates = [value for value in available if value != flt.value]
            if len(candidates) < 2:
                continue
            return _Mismatch(
                field=flt.field,
                label=label,
                invalid=flt.value,
                candidates=_rank(candidates, flt.value)[:3],
                filter_index=index,
            )
        if flt.op == "in" and isinstance(flt.value, list):
            requested = [str(value) for value in flt.value]
            missing = [value for value in requested if value not in available_set]
            if len(missing) != 1:
                continue
            candidates = [value for value in available if value not in set(requested)]
            if len(candidates) < 2:
                continue
            missing_index = requested.index(missing[0])
            return _Mismatch(
                field=flt.field,
                label=label,
                invalid=missing[0],
                candidates=_rank(candidates, missing[0])[:3],
                filter_index=index,
                filter_list_index=missing_index,
            )
    return None


def funnel_step_diagnostics(
    spec: QuerySpec,
    meta: DatasetMeta,
    duck: DuckSession,
) -> tuple[list[str], list[str]]:
    """Return (requested steps absent from data, actual available step values)."""
    analysis = spec.analysis
    if analysis is None or analysis.kind != "funnel" or not analysis.step_field:
        return [], []
    if not _is_low_cardinality(meta, analysis.step_field):
        return [], []
    available = _values(duck, meta, spec.source, analysis.step_field)
    if not available:
        return [], []
    available_set = set(available)
    requested = [str(step) for step in analysis.steps]
    missing = [step for step in requested if step not in available_set]
    return missing, available


def _missing_funnel_step(
    spec: QuerySpec,
    meta: DatasetMeta,
    duck: DuckSession,
) -> _Mismatch | None:
    analysis = spec.analysis
    if analysis is None or analysis.kind != "funnel" or not analysis.step_field:
        return None
    if not _is_low_cardinality(meta, analysis.step_field):
        return None
    available = _values(duck, meta, spec.source, analysis.step_field)
    if not available:
        return None
    available_set = set(available)
    requested = [str(step) for step in analysis.steps]
    missing = [index for index, step in enumerate(requested) if step not in available_set]
    if len(missing) != 1:
        return None
    index = missing[0]
    candidates = [value for value in available if value not in set(requested)]
    if len(candidates) < 2:
        return None
    label = str(_column(meta, analysis.step_field).get("label") or analysis.step_field)
    return _Mismatch(
        field=analysis.step_field,
        label=label,
        invalid=requested[index],
        candidates=_rank(candidates, requested[index])[:3],
        funnel_step_index=index,
    )


def _option_for(spec: QuerySpec, mismatch: _Mismatch, value: str) -> QuerySpec:
    option = spec.model_copy(deep=True)
    if mismatch.filter_index is not None:
        original = option.filters[mismatch.filter_index]
        if mismatch.filter_list_index is not None:
            values = list(original.value)
            values[mismatch.filter_list_index] = value
            updated = original.model_copy(update={"value": values})
        else:
            updated = original.model_copy(update={"value": value})
        option.filters[mismatch.filter_index] = updated
    elif mismatch.funnel_step_index is not None and option.analysis is not None:
        steps = list(option.analysis.steps)
        steps[mismatch.funnel_step_index] = value
        option.analysis = option.analysis.model_copy(update={"steps": steps})
    option.assumptions = [
        *option.assumptions,
        f"根据数据实际取值澄清 {mismatch.field} 的枚举值",
    ]
    return option


def _valid_option(
    option: QuerySpec,
    meta: DatasetMeta,
    metrics: dict[str, Any],
) -> bool:
    try:
        resolved = resolve_spec(option, meta, metrics)
        compiled = compile_spec(resolved, meta, metrics)
        guard = guard_sql(compiled.sql, allowed_tables_for(meta))
        return guard.ok
    except (SpecError, ValueError):
        return False


def build_value_clarification(
    spec: QuerySpec,
    meta: DatasetMeta,
    duck: DuckSession,
    metrics: dict[str, Any],
) -> Clarification | None:
    """Return a 2–3 option clarification when an unknown enum value explains empty results."""
    mismatch = _missing_filter(spec, meta, duck) or _missing_funnel_step(spec, meta, duck)
    if mismatch is None or len(mismatch.candidates) < 2:
        return None
    options: list[ClarificationOption] = []
    for candidate in mismatch.candidates:
        option = _option_for(spec, mismatch, candidate)
        if not _valid_option(option, meta, metrics):
            continue
        label = candidate[:80]
        options.append(
            ClarificationOption(
                label=label,
                description="改用数据中实际存在的值",
                spec=option.model_dump(mode="json"),
                assumptions=list(option.assumptions),
            )
        )
        if len(options) >= 3:
            break
    if len(options) < 2:
        return None
    kind = "漏斗步骤" if mismatch.funnel_step_index is not None else "字段"
    subject = f"「{mismatch.label}」" if kind == "字段" else f"步骤字段「{mismatch.label}」"
    return Clarification(
        question=(
            f"数据中没有找到{subject}的值「{mismatch.invalid}」，"
            "请确认要改用哪个实际值？"
        ),
        options=options,
    )
