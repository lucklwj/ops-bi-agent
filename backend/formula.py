"""Restricted arithmetic formulas for owner-defined uploaded metrics.

A formula is structured JSON, never SQL. Only additions/subtractions,
multiplications/divisions and simple aggregates are accepted; fields are always
quoted and column/type checks happen against the dataset metadata before the
formula is stored or loaded.
"""

from __future__ import annotations

from typing import Any

AGGS = {"sum", "avg", "count"}
OPS = {"add": "+", "sub": "-", "mul": "*", "div": "/"}
NUMERIC_TYPES = ("int", "bigint", "integer", "float", "double", "decimal", "numeric")
MAX_DEPTH = 4
MAX_NODES = 16


class FormulaError(ValueError):
    pass


def _quote(identifier: str) -> str:
    if not identifier or "\x00" in identifier or '"' in identifier:
        raise FormulaError("字段名非法")
    return '"' + identifier.replace('"', '""') + '"'


def _is_numeric_type(value: Any) -> bool:
    text = str(value or "").lower()
    return any(token in text for token in NUMERIC_TYPES)


def _walk(node: Any, depth: int = 0) -> int:
    if depth > MAX_DEPTH or not isinstance(node, dict):
        raise FormulaError("公式结构非法或嵌套过深")
    if "const" in node:
        try:
            float(node["const"])
        except (TypeError, ValueError) as exc:
            raise FormulaError("公式常量必须是数字") from exc
        return 1
    if "agg" in node:
        if node.get("agg") not in AGGS:
            raise FormulaError("公式聚合只能是 sum / avg / count")
        field = node.get("field")
        if node["agg"] != "count" and not isinstance(field, str):
            raise FormulaError("聚合缺少字段")
        return 1
    if "op" in node:
        if node.get("op") not in OPS:
            raise FormulaError("公式运算只能是 add / sub / mul / div")
        return 1 + _walk(node.get("left"), depth + 1) + _walk(node.get("right"), depth + 1)
    raise FormulaError("公式节点非法")


def validate_formula(formula: Any, meta: Any) -> None:
    """Validate structure, fields and numeric types against DatasetMeta."""
    nodes = _walk(formula)
    if nodes > MAX_NODES:
        raise FormulaError("公式节点过多")
    allowed = meta.column_names()
    numeric = {
        column["name"]
        for column in meta.columns
        if _is_numeric_type(column.get("type"))
    }

    def visit(node: dict[str, Any]) -> None:
        if "const" in node:
            return
        if "agg" in node:
            if node["agg"] == "count":
                field = node.get("field")
                if field and field not in allowed:
                    raise FormulaError(f"字段不存在：{field}")
                return
            field = node.get("field")
            if field not in allowed:
                raise FormulaError(f"字段不存在：{field}")
            if field not in numeric:
                raise FormulaError(f"聚合字段不是数值列：{field}")
            return
        visit(node["left"])
        visit(node["right"])

    visit(formula)


def compile_formula(formula: Any) -> str:
    """Render validated formula JSON as safe SQL expressions."""
    nodes = _walk(formula)
    if nodes > MAX_NODES:
        raise FormulaError("公式节点过多")

    def render(node: dict[str, Any]) -> str:
        if "const" in node:
            return repr(float(node["const"]))
        if "agg" in node:
            agg = node["agg"]
            if agg == "count":
                field = node.get("field")
                return f"COUNT({_quote(field)})" if field else "COUNT(*)"
            field = _quote(str(node["field"]))
            return f"{agg.upper()}({field})"
        left = render(node["left"])
        right = render(node["right"])
        op = OPS[node["op"]]
        if op == "/":
            # A zero denominator yields NULL instead of raising a DuckDB error.
            return f"(({left}) / NULLIF(({right}), 0))"
        return f"(({left}) {op} ({right}))"

    return render(formula)
