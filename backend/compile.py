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


def _canonical_source(meta: DatasetMeta, source: str) -> str:
    if source in {meta.table, *meta.views}:
        return source
    return meta.source_aliases.get(str(source).strip().lower(), source)


def _role_sources(meta: DatasetMeta, role: str) -> set[str]:
    value = meta.source_roles.get(role)
    if isinstance(value, str) and value:
        return {value}
    if isinstance(value, (list, tuple, set)):
        return {str(item) for item in value if item}
    return set()


def _is_cohort_view(meta: DatasetMeta, source: str) -> bool:
    return source in _role_sources(meta, "cohort_view") and bool(
        meta.capabilities.get("cohort", False)
    )


def resolve_spec(spec: QuerySpec, meta: DatasetMeta, metrics: dict[str, MetricRef]) -> QuerySpec:
    """Validate a spec against the dataset and fill in derived fields (time, source)."""
    resolved = spec.model_copy(deep=True)
    resolved.dataset_id = meta.id
    resolved.source = _canonical_source(meta, resolved.source)

    if meta.anchor is None:
        raise SpecError("数据集尚未准备完成，无法执行查询", "DATASET_NOT_READY")

    if resolved.intent in {"cohort", "funnel"}:
        analysis = resolved.analysis
        if analysis is None or analysis.kind != resolved.intent:
            raise SpecError("分析原语缺少匹配的 analysis 配置", "ANALYSIS_CONFIG_MISSING")
        if resolved.compare:
            raise SpecError("分析原语不能叠加 compare 参数", "ANALYSIS_COMPARE_CONFLICT")
        if resolved.intent == "funnel":
            if not analysis.entity_field or not analysis.time_field or not analysis.step_field:
                raise SpecError("漏斗需要 entity_field、time_field 和 step_field", "ANALYSIS_FIELDS_MISSING")
            if len([step for step in analysis.steps if str(step).strip()]) < 2:
                raise SpecError("漏斗至少需要两个步骤", "ANALYSIS_STEPS_REQUIRED")
        elif not _is_cohort_view(meta, resolved.source):
            if not analysis.entity_field or not analysis.time_field:
                raise SpecError("留存需要 entity_field 和 time_field", "ANALYSIS_FIELDS_MISSING")
        if resolved.source not in {meta.table, *meta.views}:
            raise SpecError(f"未知数据源 {resolved.source}", "SOURCE_UNKNOWN")
        allowed = _allowed_fields(meta, resolved.source)
        for flt in resolved.filters:
            if flt.field not in allowed:
                raise SpecError(f"过滤字段 {flt.field} 不在 {resolved.source} 中", "FIELD_UNKNOWN")
        required = [analysis.entity_field, analysis.time_field, analysis.step_field]
        required = [field for field in required if field]
        missing = [field for field in required if field not in allowed]
        if missing:
            raise SpecError("分析字段不存在：" + ", ".join(missing), "ANALYSIS_FIELD_UNKNOWN")
        if analysis.step_field and analysis.steps:
            step_values = [str(step) for step in analysis.steps]
            if len(set(step_values)) != len(step_values):
                raise SpecError("漏斗步骤不能重复", "ANALYSIS_STEPS_DUPLICATE")
        resolved.time = _resolve_time(resolved.time, meta, resolved.intent)
        return resolved

    if not resolved.metrics:
        raise SpecError("该查询类型需要至少一个指标", "METRIC_REQUIRED")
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
        alias = meta.source_aliases.get(resolved.source.strip().lower())
        if alias:
            resolved.source = alias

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

    if (
        not meta.capabilities.get("rfm", False)
        and resolved.source in _role_sources(meta, "rfm_views")
    ):
        raise SpecError("当前数据集没有 RFM 分层能力", "CAPABILITY_MISSING")
    if (
        resolved.source in _role_sources(meta, "category_source")
        and not meta.capabilities.get("category", False)
    ):
        raise SpecError("当前数据集没有品类字段，不能做品类分析", "CAPABILITY_MISSING")

    if resolved.intent in {"breakdown", "segment", "compare"} and not resolved.dimensions:
        raise SpecError("对比/拆解需要至少一个维度", "DIMENSION_REQUIRED")
    if resolved.intent == "pareto":
        if len(resolved.metrics) != 1 or len(resolved.dimensions) != 1:
            raise SpecError("帕累托需要单指标 + 单维度", "PARETO_SHAPE_INVALID")
    if resolved.intent == "period_compare":
        if len(resolved.metrics) != 1 or len(resolved.dimensions) > 1:
            raise SpecError("标准同环比表支持单指标、零或一个维度", "PERIOD_COMPARE_SHAPE_INVALID")

    if resolved.intent == "trend":
        if not meta.time_field:
            raise SpecError("当前数据集没有时间字段，无法做趋势", "CAPABILITY_MISSING")
    resolved.time = _resolve_time(resolved.time, meta, resolved.intent)
    if resolved.intent == "period_compare" and not (resolved.time and resolved.time.range):
        raise SpecError("标准同环比表需要明确时间范围", "PERIOD_COMPARE_NEEDS_TIME")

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
    for predicate in (metrics[0].required_where if metrics else []):
        if predicate not in parts:
            parts.append(predicate)
    for flt in spec.filters:
        parts.append(_filter_sql(flt))
    if spec.time and spec.time.range:
        if _is_cohort_view(meta, spec.source):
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


def _bounded_branch(sql: str, limit: int) -> str:
    """Wrap one top-level UNION branch so SQLGuard can bound each result."""
    return f"(\nSELECT * FROM (\n{sql}\n) AS _branch\nLIMIT {max(1, limit)}\n)"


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


def _shift_year(value: date, years: int) -> date:
    target_year = value.year + years
    day = value.day
    while day > 28:
        try:
            return date(target_year, value.month, day)
        except ValueError:
            day -= 1
    return date(target_year, value.month, day)


def _compile_cohort(resolved: QuerySpec, meta: DatasetMeta, limit: int) -> CompiledQuery:
    analysis = resolved.analysis
    assert analysis is not None
    grain = analysis.cohort_grain
    periods = analysis.cohort_periods
    allowed = _allowed_fields(meta, resolved.source)
    if _is_cohort_view(meta, resolved.source):
        retention_cols = []
        for index in range(1, periods + 1):
            source_col = f"retained_m{index}"
            if source_col in allowed:
                retention_cols.append(
                    f'"{source_col}" / NULLIF("cohort_size", 0) AS "retention_{index}"'
                )
            else:
                retention_cols.append(f'NULL AS "retention_{index}"')
        where = [_filter_sql(flt) for flt in resolved.filters]
        if resolved.time and resolved.time.range:
            where.append(
                _time_predicate(meta, "cohort_month", resolved.time.range)
            )
        sql = (
            'SELECT "cohort_month" AS "cohort", "cohort_size", '
            + ", ".join(retention_cols)
            + f' FROM {_quote(resolved.source)}'
        )
        if where:
            sql += "\nWHERE " + "\n  AND ".join(where)
        sql += f'\nORDER BY "cohort_month"\nLIMIT {max(1, limit)}'
        return CompiledQuery(
            sql=sql,
            columns=["cohort", "cohort_size", *[f"retention_{i}" for i in range(1, periods + 1)]],
            metric_names=["cohort_size"],
            source=resolved.source,
        )

    entity = _quote(str(analysis.entity_field))
    time_field = _quote(str(analysis.time_field))
    filters = [_filter_sql(flt) for flt in resolved.filters]
    filtered_where = "\n  AND ".join(filters) if filters else "TRUE"
    filtered = (
        f'SELECT * FROM {_quote(resolved.source)} WHERE {filtered_where}'
    )
    cohort_filter = "TRUE"
    if resolved.time and resolved.time.range:
        start = resolved.time.range.start
        end = resolved.time.range.end
        cohort_filter = (
            f"cohort >= date_trunc('{grain}', DATE '{start.isoformat()}') "
            f"AND cohort <= date_trunc('{grain}', DATE '{end.isoformat()}')"
        )
    retention = []
    for index in range(1, periods + 1):
        retention.append(
            f'COUNT(DISTINCT CASE WHEN a.period_offset = {index} THEN a.entity END) '
            f'/ NULLIF(s.cohort_size, 0) AS "retention_{index}"'
        )
    sql = (
        "WITH filtered AS (\n" + filtered + "\n),\n"
        "first_events AS (\n"
        f"  SELECT {entity} AS entity, MIN(date_trunc('{grain}', {time_field})) AS cohort\n"
        "  FROM filtered WHERE " + f"{entity} IS NOT NULL\n"
        "  GROUP BY 1\n),\n"
        "cohorts AS (\n  SELECT entity, cohort FROM first_events\n"
        f"  WHERE {cohort_filter}\n),\n"
        "sizes AS (\n  SELECT cohort, COUNT(*) AS cohort_size FROM cohorts GROUP BY 1\n),\n"
        "activity AS (\n"
        f"  SELECT c.cohort, c.entity, date_diff('{grain}', c.cohort, date_trunc('{grain}', e.{time_field})) AS period_offset\n"
        "  FROM filtered e JOIN cohorts c ON e." + _quote(str(analysis.entity_field)) + " = c.entity\n"
        ")\n"
        "SELECT s.cohort AS \"cohort\", s.cohort_size, "
        + ", ".join(retention)
        + "\nFROM sizes s LEFT JOIN activity a ON a.cohort = s.cohort\n"
        "GROUP BY s.cohort, s.cohort_size\n"
        f"ORDER BY s.cohort\nLIMIT {max(1, limit)}"
    )
    return CompiledQuery(
        sql=sql,
        columns=["cohort", "cohort_size", *[f"retention_{i}" for i in range(1, periods + 1)]],
        metric_names=["cohort_size"],
        source=resolved.source,
    )


def _compile_funnel(resolved: QuerySpec, meta: DatasetMeta, limit: int) -> CompiledQuery:
    analysis = resolved.analysis
    assert analysis is not None
    steps = [str(step) for step in analysis.steps if str(step).strip()]
    entity = _quote(str(analysis.entity_field))
    time_field = _quote(str(analysis.time_field))
    step_field = _quote(str(analysis.step_field))
    filters = [_filter_sql(flt) for flt in resolved.filters]
    if resolved.time and resolved.time.range:
        filters.append(_time_predicate(meta, str(analysis.time_field), resolved.time.range))
    where = [f"{entity} IS NOT NULL", f"{step_field} IN ({', '.join(_literal(step) for step in steps)})", *filters]
    source_where = " AND ".join(where)
    t_cols = [f"t{index}" for index in range(1, len(steps) + 1)]
    pivot_cols = []
    for index, step in enumerate(steps, start=1):
        pivot_cols.append(
            f"MAX(CASE WHEN \"step\" = {_literal(step)} THEN first_at END) AS t{index}"
        )
    conditions = []
    for index in range(1, len(steps) + 1):
        cond = [f"t{index} IS NOT NULL"]
        for previous in range(2, index + 1):
            cond.append(f"t{previous} >= t{previous - 1}")
        if analysis.funnel_window_days and index > 1:
            cond.append(f"t{index} <= t1 + INTERVAL '{analysis.funnel_window_days} days'")
        conditions.append(" AND ".join(cond))
    counts = []
    for index, step in enumerate(steps, start=1):
        counts.append(
            f"SELECT {index} AS step_order, {_literal(step)} AS step, "
            f"COUNT(*) FILTER (WHERE {conditions[index - 1]}) AS entities FROM pivoted"
        )
    sql = (
        "WITH filtered AS (\n"
        f"  SELECT * FROM {_quote(resolved.source)} WHERE {source_where}\n),\n"
        "first_steps AS (\n"
        f"  SELECT {entity} AS entity, {step_field} AS step, MIN({time_field}) AS first_at\n"
        "  FROM filtered GROUP BY 1, 2\n),\n"
        "pivoted AS (\n"
        f"  SELECT entity, {', '.join(pivot_cols)} FROM first_steps GROUP BY entity\n),\n"
        "counts AS (\n  " + "\n  UNION ALL\n  ".join(counts) + "\n)\n"
        "SELECT step_order, step, entities, "
        "entities / NULLIF(LAG(entities) OVER (ORDER BY step_order), 0) AS step_conversion, "
        "entities / NULLIF(FIRST_VALUE(entities) OVER (ORDER BY step_order), 0) AS overall_conversion, "
        "1 - entities / NULLIF(LAG(entities) OVER (ORDER BY step_order), 0) AS dropoff "
        f"FROM counts ORDER BY step_order LIMIT {max(1, min(limit, 100))}"
    )
    return CompiledQuery(
        sql=sql,
        columns=["step_order", "step", "entities", "step_conversion", "overall_conversion", "dropoff"],
        metric_names=["entities"],
        source=resolved.source,
    )


def _compile_pareto(resolved: QuerySpec, meta: DatasetMeta, refs: list[MetricRef], where: list[str], limit: int) -> CompiledQuery:
    metric = refs[0]
    dim = _quote(resolved.dimensions[0])
    sql = (
        "WITH grouped AS (\n"
        f"  SELECT {dim} AS \"dimension\", {metric.expression()} AS \"metric\"\n"
        f"  FROM {_quote(resolved.source)}"
        + ("\n  WHERE " + "\n  AND ".join(where) if where else "")
        + "\n  GROUP BY 1\n),\n"
        "ranked AS (\n"
        "  SELECT \"dimension\", \"metric\", "
        "SUM(\"metric\") OVER (ORDER BY \"metric\" DESC NULLS LAST ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) "
        "/ NULLIF(SUM(\"metric\") OVER (), 0) AS \"cumulative_share\", "
        "COUNT(*) OVER () AS \"total_items\"\n"
        "  FROM grouped\n)\n"
        "SELECT \"dimension\", \"metric\", \"cumulative_share\", \"total_items\"\n"
        f"FROM ranked ORDER BY \"metric\" DESC NULLS LAST LIMIT {max(1, limit)}"
    )
    return CompiledQuery(
        sql=sql,
        columns=["dimension", "metric", "cumulative_share", "total_items"],
        metric_names=[metric.name],
        source=resolved.source,
    )


def _compile_period_compare(
    resolved: QuerySpec, meta: DatasetMeta, refs: list[MetricRef], limit: int
) -> CompiledQuery:
    metric = refs[0]
    assert resolved.time and resolved.time.range
    current = resolved.time.range
    span = max(0, (current.end - current.start).days)
    prev_end = current.start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=span)
    last_start = _shift_year(current.start, -1)
    last_end = _shift_year(current.end, -1)
    labels = ["current", "previous", "last_year"]
    ranges = [current, TimeRange(start=prev_start, end=prev_end), TimeRange(start=last_start, end=last_end)]
    dim = _quote(resolved.dimensions[0]) if resolved.dimensions else None
    ctes = []
    for label, time_range in zip(labels, ranges):
        spec = resolved.model_copy(
            update={"time": resolved.time.model_copy(update={"range": time_range})}
        )
        where = _where_parts(spec, refs, meta)
        dim_select = f"{dim} AS \"dimension\"," if dim else ""
        group = f"GROUP BY {dim}" if dim else ""
        ctes.append(
            f"{label} AS (\n"
            f"  SELECT {dim_select} {metric.expression()} AS \"{label}\"\n"
            f"  FROM {_quote(resolved.source)}"
            + ("\n  WHERE " + "\n  AND ".join(where) if where else "")
            + f"\n  {group}\n)"
        )
    if dim:
        ctes.append(
            "dimension_keys AS (\n"
            '  SELECT "dimension" FROM current\n'
            "  UNION\n"
            '  SELECT "dimension" FROM previous\n'
            "  UNION\n"
            '  SELECT "dimension" FROM last_year\n)'
        )
        ctes.append(
            "joined AS (\n"
            '  SELECT k."dimension",\n'
            '         COALESCE(c."current", 0) AS "current",\n'
            '         COALESCE(p."previous", 0) AS "previous",\n'
            '         COALESCE(y."last_year", 0) AS "last_year"\n'
            "  FROM dimension_keys k\n"
            '  LEFT JOIN current c ON c."dimension" IS NOT DISTINCT FROM k."dimension"\n'
            '  LEFT JOIN previous p ON p."dimension" IS NOT DISTINCT FROM k."dimension"\n'
            '  LEFT JOIN last_year y ON y."dimension" IS NOT DISTINCT FROM k."dimension"\n)'
        )
        select_dim = '"dimension", '
        order = '\nORDER BY "current" DESC NULLS LAST, "previous" DESC NULLS LAST, "dimension" ASC NULLS LAST'
    else:
        ctes.append(
            "joined AS (\n"
            '  SELECT COALESCE(c."current", 0) AS "current",\n'
            '         COALESCE(p."previous", 0) AS "previous",\n'
            '         COALESCE(y."last_year", 0) AS "last_year"\n'
            "  FROM current c\n"
            "  LEFT JOIN previous p ON TRUE\n"
            "  LEFT JOIN last_year y ON TRUE\n)"
        )
        select_dim = ""
        order = ""
    sql = (
        "WITH " + ",\n".join(ctes) + "\n"
        "SELECT " + select_dim
        + '"current", "previous", '
        '("current" - "previous") / NULLIF(ABS("previous"), 0) AS "qoq", '
        '"last_year", ("current" - "last_year") / NULLIF(ABS("last_year"), 0) AS "yoy"\n'
        "FROM joined" + order + f"\nLIMIT {max(1, limit)}"
    )
    columns = (["dimension"] if dim else []) + ["current", "previous", "qoq", "last_year", "yoy"]
    return CompiledQuery(
        sql=sql,
        columns=columns,
        metric_names=[metric.name],
        source=resolved.source,
    )


def compile_spec(
    spec: QuerySpec,
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
    *,
    limit_override: int | None = None,
) -> CompiledQuery:
    resolved = resolve_spec(spec, meta, metrics)
    limit = (
        max(1, int(limit_override))
        if limit_override is not None
        else max(1, min(resolved.limit, MAX_LIMIT))
    )

    if resolved.intent == "cohort":
        return _compile_cohort(resolved, meta, limit)
    if resolved.intent == "funnel":
        return _compile_funnel(resolved, meta, limit)
    refs = [metrics[metric_id] for metric_id in resolved.metrics]
    where = _where_parts(resolved, refs, meta)
    if resolved.intent == "pareto":
        return _compile_pareto(resolved, meta, refs, where, limit)
    if resolved.intent == "period_compare":
        return _compile_period_compare(resolved, meta, refs, limit)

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
        detail_limit = limit if limit_override is not None else min(DETAIL_LIMIT, limit)
        sql += f"\nLIMIT {detail_limit}"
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
                + _bounded_branch(
                    f"SELECT * FROM this_period t WHERE EXISTS "
                    f"(SELECT 1 FROM ranked_groups r WHERE {join})",
                    limit,
                )
                + "\nUNION ALL\n"
                + _bounded_branch(
                    f"SELECT * FROM previous_period t WHERE EXISTS "
                    f"(SELECT 1 FROM ranked_groups r WHERE {join})",
                    limit,
                )
                + f'\nORDER BY {dims_sql}, "period"\nLIMIT {limit * 2}'
            )
        else:
            sql = (
                f"{_bounded_branch(first, limit * 2)}"
                "\nUNION ALL\n"
                f"{_bounded_branch(second, limit * 2)}"
                f'\nORDER BY "period"\nLIMIT {limit * 2}'
            )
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
