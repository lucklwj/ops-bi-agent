"""Pydantic contracts shared by the compiler, the agent loop and the HTTP API."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .formula import compile_formula

Intent = Literal[
    "trend", "compare", "breakdown", "kpi", "detail", "segment",
    "cohort", "funnel", "pareto", "period_compare",
]
Grain = Literal["day", "week", "month", "quarter", "year"]
ChartType = Literal["line", "bar", "pie", "kpi", "table", "funnel", "heatmap", "pareto"]

INTENT_ALIASES = {
    "time_series": "trend",
    "timeseries": "trend",
    "trend_line": "trend",
    "comparison": "compare",
    "compare_by": "compare",
    "group_by": "breakdown",
    "breakdowns": "breakdown",
    "distribution": "breakdown",
    "summary": "kpi",
    "number": "kpi",
    "stat": "kpi",
    "rfm": "segment",
    "segments": "segment",
    "table": "detail",
    "detail_rows": "detail",
    "retention": "cohort",
    "cohort_retention": "cohort",
    "funnel_analysis": "funnel",
    "period_table": "period_compare",
    "yoy": "period_compare",
    "pareto_analysis": "pareto",
}

SORT_ALIASES = {
    "time_asc": "dim",
    "time_desc": "dim",
    "period_asc": "dim",
    "dim_asc": "dim",
    "dimension": "dim",
    "asc": "metric_asc",
    "ascending": "metric_asc",
    "desc": "metric_desc",
    "descending": "metric_desc",
    "value_desc": "metric_desc",
    "value_asc": "metric_asc",
}

CHART_ALIASES = {
    "area": "line",
    "spline": "line",
    "column": "bar",
    "histogram": "bar",
    "donut": "pie",
    "ring": "pie",
    "number": "kpi",
    "metric": "kpi",
    "stat": "kpi",
    "grid": "table",
    "detail": "table",
}

GRAIN_ALIASES = {
    "daily": "day",
    "weekly": "week",
    "monthly": "month",
    "quarterly": "quarter",
    "yearly": "year",
    "annual": "year",
    "annually": "year",
}

OP_ALIASES = {
    "==": "eq",
    "=": "eq",
    "equals": "eq",
    "!=": "ne",
    "<>": "ne",
    ">": "gt",
    ">=": "gte",
    "<": "lt",
    "<=": "lte",
    "not in": "not_in",
    "notin": "not_in",
    "contains": "like",
    "is null": "is_null",
    "is not null": "not_null",
}


def _normalize_list(value: Any) -> Any:
    """Accept "gmv", ["gmv"] or [{"id": "gmv"}] from the planner."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                for key in ("id", "name", "field", "metric"):
                    if isinstance(item.get(key), str):
                        out.append(item[key])
                        break
        return out
    return value


class TimeRange(BaseModel):
    start: date
    end: date


class TimeSpec(BaseModel):
    field: str | None = None
    range: TimeRange | None = None
    grain: Grain | None = None
    anchor: date | None = None
    relative: str | None = None

    @field_validator("grain", mode="before")
    @classmethod
    def _normalize_grain(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {"day", "week", "month", "quarter", "year"}:
                return key
            return GRAIN_ALIASES.get(key)
        return value


class FilterSpec(BaseModel):
    field: str
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "like", "not_null", "is_null"]
    value: Any = None

    @field_validator("op", mode="before")
    @classmethod
    def _normalize_op(cls, value: Any) -> Any:
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {"eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "like", "not_null", "is_null"}:
                return key
            alias = OP_ALIASES.get(key)
            if alias is None:
                raise ValueError(f"未知过滤操作符：{value!r}")
            return alias
        return value

    @field_validator("field", mode="before")
    @classmethod
    def _field_is_string(cls, value: Any) -> Any:
        return str(value).strip() if value is not None else value


class AnalysisSpec(BaseModel):
    kind: Literal["cohort", "funnel", "pareto", "period_compare"]
    entity_field: str | None = None
    time_field: str | None = None
    step_field: str | None = None
    steps: list[str] = Field(default_factory=list)
    cohort_grain: Literal["week", "month"] = "month"
    cohort_periods: int = Field(default=12, ge=1, le=24)
    funnel_window_days: int | None = Field(default=None, ge=1, le=365)


class QuerySpec(BaseModel):
    version: int = 1
    dataset_id: str
    source: str
    intent: Intent
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    time: TimeSpec | None = None
    filters: list[FilterSpec] = Field(default_factory=list)
    compare: bool = False
    limit: int = Field(default=20, ge=1, le=500)
    sort: Literal["metric_desc", "metric_asc", "dim"] = "metric_desc"
    chart: ChartType | None = None
    title: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    analysis: AnalysisSpec | None = None

    @field_validator("metrics", "dimensions", mode="before")
    @classmethod
    def _accept_string_or_objects(cls, value: Any) -> Any:
        return _normalize_list(value)

    @field_validator("metrics")
    @classmethod
    def _unique_metrics(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            if item not in seen:
                seen.append(item)
        return seen

    @field_validator("intent", mode="before")
    @classmethod
    def _normalize_intent(cls, value: Any) -> Any:
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {
                "trend", "compare", "breakdown", "kpi", "detail", "segment",
                "cohort", "funnel", "pareto", "period_compare",
            }:
                return key
            alias = INTENT_ALIASES.get(key)
            if alias is None:
                raise ValueError(f"未知查询意图：{value!r}")
            return alias
        return value

    @field_validator("sort", mode="before")
    @classmethod
    def _normalize_sort(cls, value: Any) -> Any:
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {"metric_desc", "metric_asc", "dim"}:
                return key
            alias = SORT_ALIASES.get(key)
            if alias is None:
                raise ValueError(f"未知排序方式：{value!r}")
            return alias
        return value

    @field_validator("chart", mode="before")
    @classmethod
    def _normalize_chart(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            key = value.strip().lower()
            if key in {"line", "bar", "pie", "kpi", "table", "funnel", "heatmap", "pareto"}:
                return key
            alias = CHART_ALIASES.get(key)
            if alias is None:
                raise ValueError(f"未知图表类型：{value!r}")
            return alias
        return value

    @field_validator("limit", mode="before")
    @classmethod
    def _clamp_limit(cls, value: Any) -> Any:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return 20
        return max(1, min(500, number))

    @field_validator("compare", mode="before")
    @classmethod
    def _coerce_compare(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "y"}
        return value

    def time_bounds(self) -> tuple[date, date] | None:
        if self.time and self.time.range:
            return self.time.range.start, self.time.range.end
        return None


class MetricRef(BaseModel):
    """Resolved metric definition (from knowledge/datasets/<id>/metrics.yaml)."""

    id: str
    name: str
    source: str
    kind: Literal["simple", "ratio", "derived"] = "simple"
    expr: str | None = None
    numerator: str | None = None
    denominator: str | None = None
    formula: dict[str, Any] | None = None
    required_where: list[str] = Field(default_factory=list)
    default_chart: ChartType = "bar"
    format: Literal["number", "currency", "percent", "integer"] = "number"
    caveats: list[str] = Field(default_factory=list)
    synonyms: list[str] = Field(default_factory=list)

    def expression(self) -> str:
        if self.kind == "ratio":
            return f"({self.numerator}) / ({self.denominator})"
        if self.kind == "derived":
            if not self.formula:
                raise ValueError(f"derived metric {self.id} has no formula")
            return compile_formula(self.formula)
        if not self.expr:
            raise ValueError(f"metric {self.id} has neither expr nor numerator/denominator")
        return self.expr


class ChartSpec(BaseModel):
    type: ChartType
    x: str | None = None
    y: list[str] = Field(default_factory=list)
    series: str | None = None
    grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    title: str | None = None
    number_format: dict[str, str] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)
    unit: str | None = None
    sort: str | None = None
    note: str | None = None
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    analysis_kind: Literal["cohort", "funnel", "pareto", "period_compare"] | None = None
    model_summary: dict[str, Any] = Field(default_factory=dict)


class InsightBullet(BaseModel):
    text: str
    evidence: dict[str, Any] | None = None


class InsightFact(BaseModel):
    text: str
    step_id: str = "s1"
    evidence: dict[str, Any] | None = None


class InsightHypothesis(BaseModel):
    text: str
    basis: str | None = None


class ClarificationOption(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    description: str = ""
    spec: dict[str, Any]
    assumptions: list[str] = Field(default_factory=list)


class Clarification(BaseModel):
    question: str = Field(min_length=1, max_length=200)
    options: list[ClarificationOption] = Field(min_length=2, max_length=3)


class Insight(BaseModel):
    headline: str = ""
    facts: list[InsightFact] = Field(default_factory=list)
    hypotheses: list[InsightHypothesis] = Field(default_factory=list)
    bullets: list[InsightBullet] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    next_suggestions: list[str] = Field(default_factory=list)
    generated_by: str = "model"

    @model_validator(mode="after")
    def _map_legacy_bullets(self):
        # Older turns/boards only have bullets; expose them as facts for the new UI.
        if not self.facts and self.bullets:
            self.facts = [
                InsightFact(text=bullet.text, step_id="s1", evidence=bullet.evidence)
                for bullet in self.bullets
            ]
        return self


class CardNarrative(BaseModel):
    card_id: str
    narrative: str = ""


class ReportDiagnosis(BaseModel):
    title: str
    detail: str = ""


class ReportRecommendations(BaseModel):
    short_term: list[str] = Field(default_factory=list)
    mid_term: list[str] = Field(default_factory=list)
    long_term: list[str] = Field(default_factory=list)


class ReportSynthesis(BaseModel):
    overview_lead: str = ""
    overview_summary: str = ""
    overall_judgement: str = ""
    card_narratives: list[CardNarrative] = Field(default_factory=list)
    diagnoses: list[ReportDiagnosis] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    recommendations: ReportRecommendations = Field(default_factory=ReportRecommendations)
    closing: str = ""
    generated_by: str = "model"


def normalize_insight_payload(data: Any) -> dict[str, Any]:
    """Tolerate common model shape drift before Pydantic validation."""
    if not isinstance(data, dict):
        return {}
    payload = dict(data)

    def as_list(value: Any) -> list[Any]:
        if value is None:
            return []
        return value if isinstance(value, list) else [value]

    facts = []
    for item in as_list(payload.get("facts")):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        fact = {"text": str(item["text"]).strip()}
        if isinstance(item.get("step_id"), str) and item["step_id"]:
            fact["step_id"] = item["step_id"]
        if isinstance(item.get("evidence"), dict):
            fact["evidence"] = item["evidence"]
        facts.append(fact)
    payload["facts"] = facts

    hypotheses = []
    for item in as_list(payload.get("hypotheses")):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        hypothesis = {"text": str(item["text"]).strip()}
        if isinstance(item.get("basis"), str):
            hypothesis["basis"] = item["basis"]
        hypotheses.append(hypothesis)
    payload["hypotheses"] = hypotheses

    for key in ("caveats", "next_suggestions"):
        payload[key] = [str(item) for item in as_list(payload.get(key)) if item]
    if not isinstance(payload.get("headline"), str):
        payload["headline"] = str(payload.get("headline") or "")
    return payload


class ResultSet(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = False
    elapsed_ms: int = 0


class CompiledQuery(BaseModel):
    sql: str
    columns: list[str]
    metric_names: list[str]
    source: str


class DatasetMeta(BaseModel):
    id: str
    name: str
    subtitle: str = ""
    table: str
    views: dict[str, dict[str, Any]] = Field(default_factory=dict)
    source_aliases: dict[str, str] = Field(default_factory=dict)
    source_roles: dict[str, Any] = Field(default_factory=dict)
    rows: int = 0
    anchor: date | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)
    time_field: str
    time_label: str = ""
    grain: str = ""
    columns: list[dict[str, Any]] = Field(default_factory=list)
    traps: list[str] = Field(default_factory=list)
    source_note: str = ""
    license: str = ""
    unit: str = ""
    ready: bool = True
    missing_reason: str | None = None
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    glossary: list[dict[str, Any]] = Field(default_factory=list)

    def column_names(self) -> set[str]:
        return {column["name"] for column in self.columns}

    def view_columns(self, view: str) -> set[str]:
        return set(self.views.get(view, {}).get("columns", []))

    def all_field_names(self) -> set[str]:
        names = self.column_names()
        for view in self.views.values():
            names.update(view.get("columns", []))
        return names


class StageEvent(BaseModel):
    stage: str
    status: Literal["start", "done", "retry", "error", "skip"]
    label: str = ""
    detail: str = ""
    attempt: int = 0
    elapsed_ms: int = 0
