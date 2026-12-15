"""Deterministic summaries for analysis primitives (shared by reports and UI)."""

from __future__ import annotations

from typing import Any

from .models import Insight


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _row_dict(columns: list[str], row: list[Any]) -> dict[str, Any]:
    return {column: row[index] if index < len(row) else None for index, column in enumerate(columns)}


def summarize(
    kind: str,
    columns: list[str],
    rows: list[list[Any]],
) -> dict[str, Any]:
    if kind == "cohort":
        retention_cols = [column for column in columns if column.startswith("retention_")]
        data = [_row_dict(columns, row) for row in rows]
        averages: dict[str, float | None] = {}
        for offset, column in enumerate(retention_cols, start=1):
            values = [_num(item.get(column)) for item in data]
            values = [value for value in values if value is not None]
            averages[f"avg_retention_{offset}"] = sum(values) / len(values) if values else None
        complete = [
            item for item in data
            if retention_cols and all(_num(item.get(column)) is not None for column in retention_cols)
        ]
        latest = complete[-1] if complete else None
        return {
            "kind": "cohort",
            "cohort_count": len(data),
            "periods": len(retention_cols),
            "avg_retention_1": averages.get("avg_retention_1"),
            "avg_retention_3": averages.get("avg_retention_3"),
            "latest_complete_cohort": latest.get("cohort") if latest else None,
            "latest_complete_retention": {
                column: _num(latest.get(column)) for column in retention_cols
            } if latest else {},
            "decay": [averages.get(f"avg_retention_{offset}") for offset in range(1, len(retention_cols) + 1)],
        }
    if kind == "funnel":
        data = [_row_dict(columns, row) for row in rows]
        if not data:
            return {"kind": "funnel"}
        stages = []
        biggest = None
        for item in data:
            stages.append(
                {
                    "step": item.get("step"),
                    "entities": _num(item.get("entities")),
                    "step_conversion": _num(item.get("step_conversion")),
                    "overall_conversion": _num(item.get("overall_conversion")),
                    "dropoff": _num(item.get("dropoff")),
                }
            )
        for index, item in enumerate(data[1:], start=1):
            drop = _num(item.get("dropoff"))
            if drop is not None and (biggest is None or drop > biggest["dropoff"]):
                biggest = {
                    "from_step": data[index - 1].get("step"),
                    "to_step": item.get("step"),
                    "dropoff": drop,
                    "step_conversion": _num(item.get("step_conversion")),
                }
        first = data[0]
        last = data[-1]
        return {
            "kind": "funnel",
            "stage_count": len(data),
            "entry_count": _num(first.get("entities")),
            "exit_count": _num(last.get("entities")),
            "total_conversion": _num(last.get("overall_conversion")),
            "biggest_drop_step": f"{biggest['from_step']}→{biggest['to_step']}" if biggest else None,
            "biggest_drop_rate": biggest["dropoff"] if biggest else None,
            "biggest_drop_conversion": biggest["step_conversion"] if biggest else None,
            "stages": stages,
        }
    if kind == "pareto":
        data = [_row_dict(columns, row) for row in rows]
        total_items = _num(data[0].get("total_items")) if data else None
        if total_items is None or total_items <= 0:
            total_items = float(len(data))
        item_count = int(total_items)
        cumulative = [_num(item.get("cumulative_share")) for item in data]
        crossing = next((index for index, value in enumerate(cumulative) if value is not None and value >= 0.8), None)
        return {
            "kind": "pareto",
            "item_count": item_count,
            "returned_items": len(data),
            "cr80_item_count": crossing + 1 if crossing is not None else None,
            "cr80_item_share": (crossing + 1) / item_count if crossing is not None and item_count else None,
            "cr80_value_share": cumulative[crossing] if crossing is not None else None,
            "top1_value_share": cumulative[0] if cumulative else None,
            "top1_dimension": data[0].get("dimension") if data else None,
        }
    if kind == "period_compare":
        data = [_row_dict(columns, row) for row in rows]
        current = data[0] if data else {}
        return {
            "kind": "period_compare",
            "metric": "current",
            "current": _num(current.get("current")),
            "previous": _num(current.get("previous")),
            "qoq": _num(current.get("qoq")),
            "last_year": _num(current.get("last_year")),
            "yoy": _num(current.get("yoy")),
            "top1_dimension": current.get("dimension"),
        }
    return {"kind": kind}


def insight_from_summary(summary: dict[str, Any]) -> Insight:
    kind = summary.get("kind")
    if kind == "cohort":
        headline = "留存分析已生成"
        facts = []
        if summary.get("avg_retention_1") is not None:
            facts.append(f"首期平均留存率 {summary['avg_retention_1'] * 100:.1f}%")
        if summary.get("avg_retention_3") is not None:
            facts.append(f"第 3 期平均留存率 {summary['avg_retention_3'] * 100:.1f}%")
        latest = summary.get("latest_complete_cohort")
        if latest:
            facts.append(f"最近完整队列 {latest}")
        return Insight(headline=headline, facts=[{"text": fact} for fact in facts], generated_by="local")
    if kind == "funnel":
        total = summary.get("total_conversion")
        facts = []
        if total is not None:
            facts.append(f"端到端总转化率 {total * 100:.1f}%")
        if summary.get("biggest_drop_step") and summary.get("biggest_drop_rate") is not None:
            facts.append(
                f"最大流失环节 {summary['biggest_drop_step']}（流失 {summary['biggest_drop_rate'] * 100:.1f}%）"
            )
        return Insight(headline="漏斗分析已生成", facts=[{"text": fact} for fact in facts], generated_by="local")
    if kind == "pareto":
        facts = []
        if summary.get("top1_dimension"):
            facts.append(f"头部对象为 {summary['top1_dimension']}")
        if summary.get("cr80_item_share") is not None and summary.get("cr80_value_share") is not None:
            facts.append(
                f"前 {summary['cr80_item_share'] * 100:.1f}% 对象贡献 {summary['cr80_value_share'] * 100:.1f}%"
            )
        return Insight(headline="帕累托分析已生成", facts=[{"text": fact} for fact in facts], generated_by="local")
    if kind == "period_compare":
        facts = []
        if summary.get("current") is not None:
            prefix = f"{summary['top1_dimension']} " if summary.get("top1_dimension") else ""
            text = f"{prefix}本期 {summary['current']}"
            if summary.get("qoq") is not None:
                text += f"，环比 {summary['qoq'] * 100:.1f}%"
            if summary.get("yoy") is not None:
                text += f"，同比 {summary['yoy'] * 100:.1f}%"
            facts.append(text)
        return Insight(headline="标准同环比表已生成", facts=[{"text": fact} for fact in facts], generated_by="local")
    return Insight()
