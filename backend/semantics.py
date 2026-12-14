"""Owner-scoped business glossary and uploaded-dataset derived metrics.

The curated built-in semantics remain immutable. Owners may add aliases and
definitions for any dataset, and may add restricted arithmetic metrics only on
their own uploaded datasets.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from .formula import FormulaError, validate_formula
from .models import DatasetMeta, MetricRef
from .store import Store

MAX_TERMS = 50
MAX_CUSTOM_METRICS = 20
MAX_TERM_LENGTH = 60
MAX_DEFINITION_LENGTH = 300
MAX_NAME_LENGTH = 60
FORMATS = {"number", "currency", "percent", "integer"}
CHARTS = {"bar", "line", "pie", "kpi", "table"}


class SemanticsError(ValueError):
    pass


def _slug(value: str) -> str:
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "_", (value or "").strip()).strip("_")
    if not text:
        text = "metric"
    if text[0].isdigit():
        text = "m_" + text
    return text[:32]


def validate_term(
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
    term: str,
    definition: str,
    metric_id: str | None,
) -> tuple[str, str, str | None]:
    term = (term or "").strip()
    definition = (definition or "").strip()
    metric_id = (metric_id or "").strip() or None
    if not term:
        raise SemanticsError("术语不能为空")
    if len(term) > MAX_TERM_LENGTH:
        raise SemanticsError(f"术语不能超过 {MAX_TERM_LENGTH} 个字符")
    if not definition:
        raise SemanticsError("术语定义不能为空")
    if len(definition) > MAX_DEFINITION_LENGTH:
        raise SemanticsError(f"术语定义不能超过 {MAX_DEFINITION_LENGTH} 个字符")
    if metric_id and metric_id not in metrics:
        raise SemanticsError(f"指标不存在：{metric_id}")
    return term, definition, metric_id


def validate_custom_metric(meta: DatasetMeta, name: str, formula: Any, fmt: str, chart: str) -> str:
    if not meta.id.startswith("up_"):
        raise SemanticsError("自定义公式仅支持上传数据集；内置数据集请添加术语别名")
    name = (name or "").strip()
    if not name:
        raise SemanticsError("自定义指标名称不能为空")
    if len(name) > MAX_NAME_LENGTH:
        raise SemanticsError(f"指标名称不能超过 {MAX_NAME_LENGTH} 个字符")
    if fmt not in FORMATS:
        raise SemanticsError("指标格式非法")
    if chart not in CHARTS:
        raise SemanticsError("默认图表类型非法")
    try:
        validate_formula(formula, meta)
    except FormulaError as exc:
        raise SemanticsError(str(exc)) from exc
    return name


def make_custom_metric(
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
    name: str,
    formula: dict[str, Any],
    *,
    fmt: str = "number",
    chart: str | None = None,
    caveats: list[str] | None = None,
    synonyms: list[str] | None = None,
) -> MetricRef:
    normalized = validate_custom_metric(meta, name, formula, fmt, chart or "bar")
    if len(metrics) >= 200:
        raise SemanticsError("指标数量已达上限")
    metric_id = f"custom_{_slug(normalized)}_{uuid.uuid4().hex[:6]}"
    return MetricRef(
        id=metric_id,
        name=normalized,
        source=meta.table,
        kind="derived",
        formula=formula,
        default_chart=chart or "bar",
        format=fmt,
        caveats=[str(item)[:240] for item in (caveats or []) if str(item).strip()][:5],
        synonyms=[str(item)[:60] for item in (synonyms or []) if str(item).strip()][:8],
    )


def merge_semantics(
    store: Store,
    owner_id: str,
    meta: DatasetMeta,
    metrics: dict[str, MetricRef],
) -> tuple[DatasetMeta, dict[str, MetricRef]]:
    """Apply owner terms and custom metrics to fresh copies.

    Registry and upload metadata objects are shared, so never mutate the inputs.
    Invalid custom metrics are skipped rather than taking a dataset offline.
    """
    merged_meta = meta.model_copy(deep=True)
    merged_metrics = {key: value.model_copy(deep=True) for key, value in metrics.items()}
    for record in store.list_custom_metrics(owner_id, meta.id):
        if not meta.id.startswith("up_") or record.get("source") != meta.table:
            continue
        try:
            validate_formula(record.get("formula"), meta)
            merged_metrics[record["metric_id"]] = MetricRef(
                id=record["metric_id"],
                name=str(record.get("name") or record["metric_id"]),
                source=meta.table,
                kind="derived",
                formula=record.get("formula"),
                format=record.get("format") if record.get("format") in FORMATS else "number",
                default_chart=record.get("default_chart") if record.get("default_chart") in CHARTS else "bar",
                caveats=record.get("caveats") or [],
                synonyms=record.get("synonyms") or [],
            )
        except Exception:  # noqa: BLE001 - a broken custom metric must not break the dataset
            continue
    # Terms are prompt data. They may also act as synonyms for lexical matching.
    glossary: list[dict[str, Any]] = []
    for record in store.list_terms(owner_id, meta.id):
        metric_id = record.get("metric_id")
        if metric_id and metric_id not in merged_metrics:
            metric_id = None
        glossary.append(
            {
                "term": record.get("term", ""),
                "definition": record.get("definition", ""),
                "metric_id": metric_id,
            }
        )
        if metric_id and record.get("term"):
            metric = merged_metrics[metric_id]
            if record["term"] not in metric.synonyms and len(metric.synonyms) < 12:
                metric.synonyms.append(record["term"])
    merged_meta.glossary = glossary
    merged_meta.metrics = [metric.model_dump(mode="json") for metric in merged_metrics.values()]
    return merged_meta, merged_metrics


def list_semantics(store: Store, owner_id: str, dataset_id: str) -> dict[str, Any]:
    terms = store.list_terms(owner_id, dataset_id)
    metrics = store.list_custom_metrics(owner_id, dataset_id)
    return {"terms": terms, "custom_metrics": metrics}
