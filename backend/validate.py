"""Result-quality checks and insight number grounding.

Two different questions:
* is the result *plausible* (empty, negative revenue, ratio out of range, too many
  categories)?  -> caveats the user sees
* is every number in the written insight *traceable* to the result? -> otherwise
  the sentence is dropped before it reaches the user
"""

from __future__ import annotations

import calendar
import logging
import re
from decimal import Decimal
from dataclasses import dataclass
from statistics import mean

from .models import DatasetMeta, InsightBullet, MetricRef, QuerySpec, ResultSet

LOGGER = logging.getLogger("bi.grounding")

NUMBER_RE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")
DATE_LIKE_RE = re.compile(
    r"\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?"
    r"|\d{4}\s*年(?:\s*\d{1,2}\s*月)?(?:\s*\d{1,2}\s*日)?"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|(?:0?[1-9]|1[0-2])-(?:0?[1-9]|[12]\d|3[01])(?!\d)"
)
# "前 20 国家", "第 3 名", "Top 10" are ordinals, not measured values.
STRUCTURAL_RE = re.compile(r"(?:前|第|Top|TOP|top)\s*\d+")
FIELD_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _mentions_field(field: str, texts: list[str]) -> bool:
    """Exact token match, so `id` does not collide with `customer_id`."""
    if not field:
        return False
    if field.isascii():
        tokens: set[str] = set()
        for text in texts:
            tokens.update(FIELD_TOKEN_RE.findall(text or ""))
        return field in tokens
    return any(field in (text or "") for text in texts)


def _numbers_in(text: str) -> list[str]:
    """Numeric tokens, ignoring date labels and ordinal markers such as 前 20."""
    cleaned = STRUCTURAL_RE.sub(" ", DATE_LIKE_RE.sub(" ", text or ""))
    return NUMBER_RE.findall(cleaned)


@dataclass
class Issue:
    level: str  # warning | error
    code: str
    message: str


def validate_result(
    spec: QuerySpec,
    metrics: list[MetricRef],
    result: ResultSet,
    meta: DatasetMeta | None = None,
) -> list[Issue]:
    issues: list[Issue] = []
    if result.row_count == 0:
        issues.append(
            Issue(
                "error",
                "EMPTY_RESULT",
                "当前条件下没有数据；可以放宽时间范围、去掉过滤条件或换个维度再看",
            )
        )
        return issues

    by_name = {metric.id: metric for metric in metrics}
    for column_index, column in enumerate(result.columns):
        metric = by_name.get(column)
        if metric is None:
            continue
        values = [row[column_index] for row in result.rows if row[column_index] is not None]
        if not values:
            issues.append(Issue("warning", "ALL_NULL", f"{metric.name} 在所有分组上都为空"))
            continue
        numeric = [float(value) for value in values if isinstance(value, (int, float))]
        if not numeric:
            continue
        if metric.format == "percent":
            out_of_range = [value for value in numeric if value < -0.001 or value > 1.001]
            if out_of_range:
                issues.append(
                    Issue("warning", "RATIO_OUT_OF_RANGE", f"{metric.name} 出现超出 0–100% 的取值，请核对口径")
                )
        if metric.id in {"gmv", "total_spend", "category_amount"} and min(numeric) < 0:
            issues.append(Issue("warning", "NEGATIVE_AMOUNT", f"{metric.name} 出现负值，可能混入了退货或调整行"))

    for dimension in spec.dimensions:
        if dimension in result.columns:
            if result.row_count > 60:
                issues.append(
                    Issue("warning", "HIGH_CARDINALITY", f"按 {dimension} 拆出了 {result.row_count} 个分组，建议看 Top N")
                )
            break

    # A month-anchored trend whose anchor sits mid-month has an incomplete final period.
    if meta is not None and meta.anchor is not None and spec.intent == "trend":
        grain = (spec.time.grain if spec.time else None) or "month"
        anchor = meta.anchor
        if grain == "month":
            last_day = calendar.monthrange(anchor.year, anchor.month)[1]
            if anchor.day < last_day:
                issues.append(
                    Issue(
                        "warning",
                        "PERIOD_INCOMPLETE",
                        f"最后一个月份只统计到 {anchor.isoformat()}，末月不完整，趋势末段与环比请谨慎解读",
                    )
                )

    # Filtering on a field the metric already conditions on makes the metric degenerate.
    for flt in spec.filters:
        for metric in metrics:
            try:
                expression = metric.expression()
            except Exception:  # noqa: BLE001
                continue
            texts = [expression, *metric.required_where]
            if _mentions_field(flt.field, texts):
                issues.append(
                    Issue(
                        "warning",
                        "FILTER_OVERLAPS_METRIC",
                        f"过滤条件 {flt.field} 已包含在指标「{metric.name}」的口径里，结果可能退化为 0% 或 100%",
                    )
                )
                break
    return issues


def _candidates(result: ResultSet) -> set[float]:
    values: set[float] = {float(result.row_count)}
    numeric_columns: dict[int, list[float]] = {}
    for row in result.rows:
        for index, cell in enumerate(row):
            if isinstance(cell, bool) or cell is None:
                continue
            if isinstance(cell, (int, float, Decimal)):
                number = float(cell)
                numeric_columns.setdefault(index, []).append(number)
                values.update({abs(number), abs(number) * 100})
    for numbers in numeric_columns.values():
        if len(numbers) > 1:
            values.update({abs(sum(numbers)), abs(mean(numbers)), abs(max(numbers)), abs(min(numbers))})
            values.add(abs(max(numbers) - min(numbers)))
            first, last = numbers[0], numbers[-1]
            values.add(abs(last - first))
            if first:
                values.add(abs((last - first) / first * 100))
            for previous, current in zip(numbers, numbers[1:]):
                values.add(abs(current - previous))
                if previous:
                    values.add(abs((current - previous) / previous * 100))
            # "约 2 倍""占总量 40%" are derived but still traceable to the result.
            sample = numbers if len(numbers) <= 40 else [first, last, max(numbers), min(numbers)]
            total = sum(numbers)
            for value in sample:
                if total:
                    values.add(abs(value / total * 100))
                for other in sample:
                    if other and other != value:
                        values.add(abs(value / other))
    return values


def _matches(token: float, raw: str, candidates: set[float]) -> bool:
    """Match with the precision actually printed (8.3 accepts 8.334)."""
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    tolerance = 0.5 * (10 ** -decimals) + 1e-9
    for candidate in candidates:
        if abs(token - candidate) <= tolerance:
            return True
        if candidate and abs(token - candidate) / abs(candidate) <= 1e-3:
            return True
    return False


def _ungrounded_from_candidates(text: str, candidates: set[float]) -> list[str]:
    missing: list[str] = []
    for raw in _numbers_in(text):
        token = raw.replace(",", "")
        try:
            value = float(token)
        except ValueError:
            continue
        if abs(value) <= 12 and value == int(value):
            # structural numbers: Top 10, campaign 5, 3 个渠道
            continue
        if _matches(abs(value), raw, candidates):
            continue
        missing.append(raw)
    return missing


def ungrounded_numbers(text: str, result: ResultSet) -> list[str]:
    """Numbers in ``text`` that cannot be traced to the result set."""
    return _ungrounded_from_candidates(text, _candidates(result))


def _candidates_union(results: dict[str, ResultSet]) -> set[float]:
    """Union per-step candidates; never mix column statistics across steps."""
    candidates: set[float] = set()
    for result in results.values():
        candidates |= _candidates(result)
    return candidates


def _missing_numbers(
    text: str,
    results: ResultSet | dict[str, ResultSet],
    extra_candidates: set[float] | None = None,
) -> list[str]:
    if isinstance(results, ResultSet):
        candidates = _candidates(results)
    else:
        candidates = _candidates_union(results)
    if extra_candidates:
        candidates |= extra_candidates
    return _ungrounded_from_candidates(text, candidates)


def strip_ungrounded(
    insight,
    results: ResultSet | dict[str, ResultSet],
    *,
    extra_candidates: set[float] | None = None,
):
    """Keep only facts/hypotheses whose numbers can be traced to a step result."""
    kept_facts = []
    dropped: list[str] = []
    bad_step = False
    for fact in insight.facts:
        if isinstance(results, ResultSet):
            target = results
        else:
            target = results.get(fact.step_id)
            if target is None:
                bad_step = True
                dropped.append(fact.text)
                continue
        if _missing_numbers(fact.text, target, extra_candidates):
            dropped.append(fact.text)
        else:
            kept_facts.append(fact)

    kept_hypotheses = []
    dropped_hypotheses: list[str] = []
    for hypothesis in insight.hypotheses:
        if _missing_numbers(hypothesis.text, results, extra_candidates):
            dropped_hypotheses.append(hypothesis.text)
        else:
            kept_hypotheses.append(hypothesis)

    headline = insight.headline
    headline_replaced = bool(_missing_numbers(headline, results, extra_candidates))
    if headline_replaced:
        headline = "按当前查询结果生成了图表，详见下方数据"

    insight.facts = kept_facts
    insight.hypotheses = kept_hypotheses
    insight.bullets = [
        InsightBullet(text=fact.text, evidence=fact.evidence) for fact in kept_facts
    ]
    insight.headline = headline

    if dropped or headline_replaced:
        LOGGER.info("dropped ungrounded claims: %s", [item[:80] for item in dropped[:3]])
        insight.caveats.append("部分自动生成的结论因数字无法回溯到结果集，已被移除")
    if dropped_hypotheses:
        LOGGER.info("dropped ungrounded hypotheses: %s", [item[:80] for item in dropped_hypotheses[:3]])
        insight.caveats.append("部分归因推测因数字无法回溯到结果集，已被移除")
    if bad_step:
        insight.caveats.append("部分事实引用了不存在的步骤，已被移除")
    return insight


def _keep_grounded_sentences(text: str, candidates: set[float]) -> tuple[str, bool]:
    """Filter out individual sentences containing ungrounded numbers while keeping valid text."""
    if not text or not _ungrounded_from_candidates(text, candidates):
        return text, False
    parts = re.split(r"(?<=[。！？\n])", text)
    kept: list[str] = []
    removed = False
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        if _ungrounded_from_candidates(piece, candidates):
            removed = True
        else:
            kept.append(piece)
    return "".join(kept), removed


def _summary_candidates(value: Any) -> set[float]:
    """Trusted numeric candidates derived by code for analysis primitives."""
    numbers: set[float] = set()
    if isinstance(value, dict):
        for item in value.values():
            numbers |= _summary_candidates(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            numbers |= _summary_candidates(item)
    elif isinstance(value, bool) or value is None:
        pass
    elif isinstance(value, (int, float, Decimal)):
        number = abs(float(value))
        numbers.add(number)
        numbers.add(number * 100)
    return numbers


def summary_candidates(value: Any) -> set[float]:
    """Public candidate helper shared by insight and report grounding."""
    return _summary_candidates(value)


def strip_ungrounded_report(report, cards: list[dict]):
    """Validate synthesized report numbers against the selected cards' result sets."""
    results_by_card: dict[str, ResultSet] = {}
    all_candidates: set[float] = {float(len(cards))}
    summary_candidates: dict[str, set[float]] = {}
    for card in cards:
        raw_result = card.get("result") or {}
        cols = list(raw_result.get("columns") or [])
        rows = list(raw_result.get("rows") or [])
        card_key = str(card.get("card_id", ""))
        summary = (card.get("chart") or {}).get("model_summary") or {}
        card_summary = _summary_candidates(summary)
        summary_candidates[card_key] = card_summary
        all_candidates |= card_summary
        if cols and rows:
            rs = ResultSet(columns=cols, rows=rows, row_count=len(rows))
            results_by_card[card_key] = rs
            all_candidates |= _candidates(rs)

    removed_any = False

    def clean_para(value: str, fallback: str = "") -> str:
        nonlocal removed_any
        cleaned, dropped = _keep_grounded_sentences(value, all_candidates)
        if dropped:
            removed_any = True
        return cleaned or fallback

    report.overview_lead = clean_para(report.overview_lead)
    report.overview_summary = clean_para(
        report.overview_summary, "本报告汇总了所选看板的最新数据结果与核心口径。"
    )
    report.overall_judgement = clean_para(report.overall_judgement)
    report.closing = clean_para(report.closing)

    cleaned_narratives = []
    for item in report.card_narratives:
        rs = results_by_card.get(item.card_id)
        cand = (_candidates(rs) if rs else all_candidates) | summary_candidates.get(item.card_id, set())
        text, dropped = _keep_grounded_sentences(item.narrative, cand)
        if dropped:
            removed_any = True
        if text:
            cleaned_narratives.append(item.model_copy(update={"narrative": text}))
    report.card_narratives = cleaned_narratives

    cleaned_diagnoses = []
    for diag in report.diagnoses:
        if _ungrounded_from_candidates(diag.title, all_candidates):
            removed_any = True
            continue
        detail, dropped = _keep_grounded_sentences(diag.detail, all_candidates)
        if dropped:
            removed_any = True
        if detail or diag.title:
            cleaned_diagnoses.append(diag.model_copy(update={"detail": detail}))
    report.diagnoses = cleaned_diagnoses

    def clean_list(items: list[str]) -> list[str]:
        nonlocal removed_any
        out: list[str] = []
        for item in items:
            if _ungrounded_from_candidates(item, all_candidates):
                removed_any = True
            else:
                out.append(item)
        return out

    report.warnings = clean_list(report.warnings)
    report.recommendations.short_term = clean_list(report.recommendations.short_term)
    report.recommendations.mid_term = clean_list(report.recommendations.mid_term)
    report.recommendations.long_term = clean_list(report.recommendations.long_term)

    if removed_any:
        note = "部分综合摘要语句因数字无法回溯到所选看板结果集，已被自动移除"
        if note not in report.warnings:
            report.warnings.append(note)
    return report
