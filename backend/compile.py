"""Compile a QuerySpec into read-only SQL.

The model never writes SQL in this product: it proposes a spec, this module turns
it into SQL deterministically. That is what makes metric filters such as
``income IS NOT NULL`` or ``NOT is_cancelled`` structurally guaranteed instead of
a prompt suggestion.
"""

from __future__ import annotations

from datetime import date, timedelta

from .models import CompiledQuery, DatasetMeta, MetricRef, QuerySpec, TimeRange
from .timeanchor import default_range, resolve_relative

MAX_LIMIT = 500
DETAIL_LIMIT = 200


class SpecError(ValueError):
    """A spec that cannot be executed. ``code`` is surfaced to the UI/agent."""

    def __init__(self, message: str, code: str = "SPEC_INVALID") -> None:
        super().__init__(message)
        self.code = code


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("'", "''")
    return f"'{text}'"


def _allowed_fields(meta: DatasetMeta, source: str) -> set[str]:
    if source == meta.table:
        return meta.column_names()
    view = meta.views.get(source)
    if view is None:
        raise SpecError(f"未知数据源 {source}，可用：{meta.table} / {', '.join(meta.views)}", "SOURCE_UNKNOWN")
    return set(view.get("columns", []))


def resolve_spec(spec: QuerySpec, meta: DatasetMeta, metrics: dict[str, MetricRef]) -> QuerySpec:
    """Validate a spec against the dataset and fill in derived fields (time, source)."""
    resolved = spec.model_copy(deep=True)
    resolved.dataset_id = meta.id

    if meta.anchor is None:
        raise SpecError("数据集尚未准备完成，无法执行查询", "DATASET_NOT_READY")

    refs = []
    for metric_id in resolved.metrics:
        metric = metrics.get(metric_id)
        if metric is None:
            raise SpecError(
                f"未知指标 {metric_id}，可用指标：{', '.join(sorted(metrics)[:12])}",
                "METRIC_UNKNOWN",
            )
        refs.append(metric)

    sources = {metric.source for metric in refs}
    if len(sources) > 1:
        raise SpecError(
            f"一次只能查一个数据源，当前指标跨了 {', '.join(sorted(sources))}；请拆成两次提问",
            "MULTI_SOURCE",
        )
    resolved.source = sources.pop()

    # Tolerate the planner naming the table loosely ("orders" for order_items).
    if resolved.source not in {meta.table, *meta.views}:
        if resolved.source.strip().lower() in {
            "order",
            "orders",
            "order_item",
            "order_items",
            "sales",
            "transactions",
            "retail",
        }:
            resolved.source = meta.table

    where_sets = {tuple(sorted(metric.required_where)) for metric in refs}
    if len(where_sets) > 1:
        raise SpecError(
            "这些指标的口径前置过滤不同（例如含退货与否），不能放在同一张图里；请分开提问",
            "MIXED_METRIC_FILTERS",
        )

    allowed = _allowed_fields(meta, resolved.source)
    for dimension in resolved.dimensions:
        if dimension not in allowed:
            raise SpecError(f"字段 {dimension} 不在 {resolved.source} 中", "FIELD_UNKNOWN")
    for flt in resolved.filters:
        if flt.field not in allowed:
            raise SpecError(f"过滤字段 {flt.field} 不在 {resolved.source} 中", "FIELD_UNKNOWN")

    if not meta.capabilities.get("rfm", False) and resolved.source in {"customer_rfm", "customer_segments"}:
        raise SpecError("当前数据集没有 RFM 分层能力", "CAPABILITY_MISSING")
    if resolved.source == "category_spend" and not meta.capabilities.get("category", False):
        raise SpecError("当前数据集没有品类字段，不能做品类分析", "CAPABILITY_MISSING")

    if resolved.intent in {"breakdown", "segment", "compare"} and not resolved.dimensions:
        raise SpecError("对比/拆解需要至少一个维度", "DIMENSION_REQUIRED")

    if resolved.intent == "trend":
        if not meta.time_field:
            raise SpecError("当前数据集没有时间字段，无法做趋势", "CAPABILITY_MISSING")
    resolved.time = _resolve_time(resolved.time, meta, resolved.intent)

    if resolved.compare:
        if resolved.intent == "trend":
            raise SpecError(
                "趋势查询已经按时间展开，不能再叠加本期/上期对比；请改成拆解或 KPI 对比",
                "COMPARE_TREND_CONFLICT",
            )
        if not (resolved.time and resolved.time.range):
            raise SpecError(
                "对比查询需要明确的时间范围（例如“近 3 个月”），否则算不出上一期",
                "COMPARE_NEEDS_TIME",
            )
    return resolved


def _resolve_time(time, meta: DatasetMeta, intent: str):
    """Turn a relative phrase (or nothing) into an absolute range anchored on the data."""
    from .models import TimeSpec

    anchor = meta.anchor
    assert anchor is not None

    if time is None:
        if intent != "trend":
            return None
        time = TimeSpec()

    if time.relative:
        resolved = resolve_relative(time.relative, anchor)
        if resolved is None:
            raise SpecError(f"无法识别的时间表达：{time.relative}", "TIME_UNPARSED")
        return time.model_copy(update={"range": TimeRange(start=resolved.start, end=resolved.end), "anchor": anchor})
    if time.range:
        return time.model_copy(update={"anchor": anchor})
    if intent == "trend":
        months = 12 if meta.capabilities.get("time_series") == "transaction" else 24
        fallback = default_range(anchor, months)
        return time.model_copy(update={"range": TimeRange(start=fallback.start, end=fallback.end), "anchor": anchor})
    return time.model_copy(update={"anchor": anchor})


def _time_predicate(meta: DatasetMeta, field: str, time_range: TimeRange) -> str:
    column = next((column for column in meta.columns if column["name"] == field), {})
    dtype = str(column.get("type", "")).lower()
    quoted = _quote(field)
    if "date" in dtype and "time" not in dtype:
        return f"{quoted} BETWEEN DATE '{time_range.start.isoformat()}' AND DATE '{time_range.end.isoformat()}'"
    end_exclusive = time_range.end + timedelta(days=1)
    return (
        f"{quoted} >= TIMESTAMP '{time_range.start.isoformat()} 00:00:00' "
        f"AND {quoted} < TIMESTAMP '{end_exclusive.isoformat()} 00:00:00'"
    )


def _filter_sql(flt) -> str:
    field = _quote(flt.field)
    if flt.op == "not_null":
        return f"{field} IS NOT NULL"
    if flt.op == "is_null":
        return f"{field} IS NULL"
    if flt.op in {"in", "not_in"}:
        values = flt.value if isinstance(flt.value, (list, tuple)) else [flt.value]
        if not values:
            raise SpecError("in 过滤需要至少一个值", "FILTER_INVALID")
        joined = ", ".join(_literal(value) for value in values)
        return f"{field} {'IN' if flt.op == 'in' else 'NOT IN'} ({joined})"
    operators = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<=", "like": "LIKE"}
    return f"{field} {operators[flt.op]} {_literal(flt.value)}"


def _dim_expressions(spec: QuerySpec, meta: DatasetMeta) -> list[tuple[str, str]]:
    """(expression, alias) pairs for the group-by columns."""
    if spec.intent == "trend":
        assert spec.time and spec.time.range
        field = spec.time.field or meta.time_field
        grain = spec.time.grain or "month"
        return [(f"date_trunc('{grain}', {_quote(field)})", "period")]
    return [(_quote(dimension), dimension) for dimension in spec.dimensions]


def _where_parts(spec: QuerySpec, metrics: list[MetricRef], meta: DatasetMeta) -> list[str]:
    parts: list[str] = []
    for predicate in metrics[0].required_where:
        if predicate not in parts:
            parts.append(predicate)
    for flt in spec.filters:
        parts.append(_filter_sql(flt))
    if spec.time and spec.time.range:
        if spec.source == "cohort_retention":
            field = "cohort_month"
        else:
            field = spec.time.field or meta.time_field
        allowed = _allowed_fields(meta, spec.source)
        if field in allowed:
            parts.append(_time_predicate(meta, field, spec.time.range))
        elif "r_days" in allowed:
            # RFM views are anchored snapshots: "last N days" means recency <= N.
            span = max(1, (spec.time.range.end - spec.time.range.start).days)
            parts.append(f'"r_days" <= {span}')
        else:
            raise SpecError(
                f"{spec.source} 没有可用于时间过滤的字段；请改用其他维度或去掉时间条件",
                "TIME_FIELD_UNAVAILABLE",
            )
    return parts


def _aggregate_block(
    spec: QuerySpec,
    metrics: list[MetricRef],
    meta: DatasetMeta,
    where: list[str],
    period: str | None = None,
) -> str:
    dims = _dim_expressions(spec, meta)
    select_parts = [f"{expr} AS {_quote(alias)}" for expr, alias in dims]
    if period is not None:
        select_parts.append(f"{_literal(period)} AS \"period\"")
    for metric in metrics:
        select_parts.append(f"{metric.expression()} AS {_quote(metric.id)}")

    sql = ["SELECT " + ",\n       ".join(select_parts), f"FROM {_quote(spec.source)}"]
    if where:
        sql.append("WHERE " + "\n  AND ".join(where))
    if dims:
        sql.append("GROUP BY " + ", ".join(str(index + 1) for index in range(len(dims))))
    return "\n".join(sql)


def compile_spec(spec: QuerySpec, meta: DatasetMeta, metrics: dict[str, MetricRef]) -> CompiledQuery:
    resolved = resolve_spec(spec, meta, metrics)
    refs = [metrics[metric_id] for metric_id in resolved.metrics]
    where = _where_parts(resolved, refs, meta)
    limit = max(1, min(resolved.limit, MAX_LIMIT))

    if resolved.intent == "detail":
        if resolved.dimensions:
            columns = resolved.dimensions
        elif resolved.source == meta.table:
            columns = [column["name"] for column in meta.columns][:12]
        else:
            columns = list(meta.views.get(resolved.source, {}).get("columns", []))[:12]
        if not columns:
            raise SpecError(f"{resolved.source} 没有可展示的字段", "SOURCE_EMPTY")
        sql = (
            "SELECT "
            + ", ".join(_quote(column) for column in columns)
            + f"\nFROM {_quote(resolved.source)}"
        )
        if where:
            sql += "\nWHERE " + "\n  AND ".join(where)
        sql += f"\nLIMIT {min(DETAIL_LIMIT, limit)}"
        return CompiledQuery(
            sql=sql,
            columns=columns,
            metric_names=[metrics[metric_id].name for metric_id in resolved.metrics],
            source=resolved.source,
        )

    if resolved.compare:
        if resolved.intent == "trend":
            raise SpecError(
                "趋势查询已经按时间展开，不能再叠加本期/上期对比；请改成拆解或 KPI 对比",
                "COMPARE_TREND_CONFLICT",
            )
        if not (resolved.time and resolved.time.range):
            raise SpecError("对比查询缺少时间范围，算不出上一期", "COMPARE_NEEDS_TIME")
        current = resolved.time.range
        span = (current.end - current.start).days
        prev_end = current.start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span)
        first = _aggregate_block(resolved, refs, meta, where, period="current")
        prev_spec = resolved.model_copy(
            update={
                "time": resolved.time.model_copy(
                    update={"range": TimeRange(start=prev_start, end=prev_end)}
                )
            }
        )
        prev_where = _where_parts(prev_spec, refs, meta)
        second = _aggregate_block(resolved, refs, meta, prev_where, period="previous")
        if resolved.dimensions:
            # Rank groups by this-period value, otherwise LIMIT truncates alphabetically.
            dims_sql = ", ".join(_quote(dimension) for dimension in resolved.dimensions)
            metric_sql = _quote(resolved.metrics[0])
            join = " AND ".join(
                f"r.{_quote(dimension)} IS NOT DISTINCT FROM t.{_quote(dimension)}"
                for dimension in resolved.dimensions
            )
            if resolved.sort == "metric_asc":
                rank_order = f"{metric_sql} ASC NULLS LAST"
            elif resolved.sort == "dim":
                rank_order = ", ".join(
                    f"{_quote(dimension)} ASC NULLS LAST" for dimension in resolved.dimensions
                )
            else:
                rank_order = f"{metric_sql} DESC NULLS LAST"
            sql = (
                "WITH this_period AS (\n"
                + first
                + "\n),\nprevious_period AS (\n"
                + second
                + "\n),\n"
                + f"ranked_groups AS (SELECT {dims_sql} FROM this_period "
                + f"ORDER BY {rank_order} LIMIT {limit})\n"
                + f"SELECT * FROM this_period t WHERE EXISTS "
                + f"(SELECT 1 FROM ranked_groups r WHERE {join})\n"
                + "UNION ALL\n"
                + f"SELECT * FROM previous_period t WHERE EXISTS "
                + f"(SELECT 1 FROM ranked_groups r WHERE {join})\n"
                + f'ORDER BY {dims_sql}, "period"\nLIMIT {limit * 2}'
            )
        else:
            sql = f"{first}\nUNION ALL\n{second}\nORDER BY \"period\"\nLIMIT {limit * 2}"
        return CompiledQuery(
            sql=sql,
            columns=resolved.dimensions + ["period"] + resolved.metrics,
            metric_names=[metric.name for metric in refs],
            source=resolved.source,
        )

    block = _aggregate_block(resolved, refs, meta, where)
    order = ""
    if resolved.intent == "trend":
        order = '\nORDER BY "period"'
    elif resolved.sort == "dim" and resolved.dimensions:
        order = f"\nORDER BY {_quote(resolved.dimensions[0])}"
    elif resolved.sort == "metric_asc":
        order = f"\nORDER BY {_quote(resolved.metrics[0])} ASC NULLS LAST"
    elif resolved.dimensions:
        order = f"\nORDER BY {_quote(resolved.metrics[0])} DESC NULLS LAST"
    sql = f"{block}{order}\nLIMIT {limit}"

    columns = [alias for _, alias in _dim_expressions(resolved, meta)] + resolved.metrics
    return CompiledQuery(
        sql=sql,
        columns=columns,
        metric_names=[metric.name for metric in refs],
        source=resolved.source,
    )


def spec_to_public_dict(spec: QuerySpec) -> dict:
    """JSON-safe spec for the API (dates are already ISO via pydantic)."""
    return spec.model_dump(mode="json")


def today_anchor(meta: DatasetMeta) -> date:
    if meta.anchor is None:
        raise SpecError("数据集尚未准备完成", "DATASET_NOT_READY")
    return meta.anchor
