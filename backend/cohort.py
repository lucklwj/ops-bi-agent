"""Deterministic first-purchase cohort retention template.

The question is a cohort analysis, not a single aggregate.  A fixed, compiled
QuerySpec over the ``cohort_retention`` view keeps it inside the existing
compiler / SQL guard / chart / insight pipeline.
"""

from __future__ import annotations

import re

from .models import DatasetMeta, MetricRef, QuerySpec

COHORT_RE = re.compile(r"首购|新客|新客户|cohort|留存|回来购买|回访|次月|后续月份", re.IGNORECASE)
COHORT_MONTHS = 12


def _cohort_view(meta: DatasetMeta) -> str | None:
    value = meta.source_roles.get("cohort_view")
    if isinstance(value, str) and value in meta.views:
        return value
    return None


def should_cohort(question: str, meta: DatasetMeta) -> bool:
    if not meta.capabilities.get("cohort", False):
        return False
    if _cohort_view(meta) is None:
        return False
    return bool(COHORT_RE.search(question or ""))


def cohort_metrics(metrics: dict[str, MetricRef]) -> list[str]:
    wanted = ["cohort_size", *[f"retained_m{index}" for index in range(1, COHORT_MONTHS + 1)]]
    return [metric_id for metric_id in wanted if metric_id in metrics]


def cohort_spec(meta: DatasetMeta, metrics: dict[str, MetricRef]) -> QuerySpec | None:
    source = _cohort_view(meta)
    if source is None or not meta.capabilities.get("cohort", False):
        return None
    return QuerySpec(
        dataset_id=meta.id,
        source=source,
        intent="cohort",
        metrics=[],
        analysis={"kind": "cohort", "cohort_periods": COHORT_MONTHS},
        limit=30,
        sort="dim",
        chart="heatmap",
        title="新客首购后的月度留存热力",
        assumptions=[
            "首购月 = 客户最早一笔正向商品购买月份",
            "mN 留存率 = 首购后第 N 个月仍有购买的去重客户数 / 首购月队列规模，不要求连续每个月购买",
            "整体 cohort，未按国家/品类拆分",
            "2011-12 首购月不完整；尚未到第 N 个月的 cohort 该列为空",
        ],
    )
