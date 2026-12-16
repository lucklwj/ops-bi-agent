"""Read-only SQL guard: fail closed on anything that is not one SELECT.

The compiler only emits SELECTs, but the guard runs before every execution so a
future code path cannot quietly bypass table/function restrictions.  Every
top-level result branch (including each UNION/INTERSECT/EXCEPT branch) must
carry a LIMIT.  CTE and intermediate subquery SELECTs are deliberately exempt:
truncating them would change aggregation semantics; they remain protected by
the table allowlist, blocked functions, read-only DuckDB connection, timeout
and result-row budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

BLACKLISTED_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_text",
    "read_blob",
    "glob",
    "install",
    "load",
    "copy",
    "attach",
    "detach",
    "pragma",
    "export_database",
    "import_database",
    "duckdb_extensions",
    "duckdb_settings",
    "duckdb_databases",
    "sniff_csv",
    "parquet_scan",
    "parquet_metadata",
    "parquet_schema",
    # wall-clock functions break the dataset time anchor
    "now",
    "today",
    "current_date",
    "current_time",
    "current_timestamp",
    "localtimestamp",
    "getdate",
    "sysdate",
}

FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Pragma,
    exp.Set,
    exp.CurrentDate,
    exp.CurrentTimestamp,
    exp.CurrentTime,
)


@dataclass
class GuardResult:
    ok: bool
    reason: str = ""
    code: str = ""
    tables: set[str] = field(default_factory=set)
    functions: set[str] = field(default_factory=set)


def _deny(code: str, reason: str) -> GuardResult:
    return GuardResult(ok=False, code=code, reason=reason)


def guard_sql(sql: str, allowed_tables: set[str]) -> GuardResult:
    try:
        statements = [statement for statement in sqlglot.parse(sql, read="duckdb") if statement]
    except Exception as exc:  # noqa: BLE001 - parse failure must never fall through
        return _deny("SQL_PARSE_ERROR", f"SQL 解析失败：{type(exc).__name__}")

    if len(statements) != 1:
        return _deny("MULTI_STATEMENT", "只允许单条 SQL 语句")
    statement = statements[0]
    if not isinstance(statement, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return _deny("NOT_SELECT", "只允许只读查询（SELECT）")

    for node in statement.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return _deny("FORBIDDEN_OPERATION", f"不允许的操作：{type(node).__name__}")

    cte_names = {cte.alias_or_name.lower() for cte in statement.find_all(exp.CTE)}
    tables = {
        table.name.lower()
        for table in statement.find_all(exp.Table)
        if table.name and not table.name.startswith("(")
    }
    unknown = tables - {name.lower() for name in allowed_tables} - cte_names
    if unknown:
        return _deny("TABLE_NOT_ALLOWED", f"表不在白名单：{', '.join(sorted(unknown))}")

    functions: set[str] = set()
    for node in statement.find_all(exp.Func):
        try:
            functions.add(node.sql_name().lower())
        except Exception:  # noqa: BLE001
            continue
        if isinstance(node, exp.Anonymous):
            functions.add(str(node.name).lower())
    blocked = {name for name in functions if name in BLACKLISTED_FUNCTIONS}
    if blocked:
        return _deny("FUNCTION_BLOCKED", f"函数被禁用：{', '.join(sorted(blocked))}")

    def result_branches(node):
        while isinstance(node, exp.Subquery):
            node = node.this
        if isinstance(node, (exp.Union, exp.Intersect, exp.Except)):
            yield from result_branches(node.this)
            yield from result_branches(node.expression)
            return
        yield node

    for branch in result_branches(statement):
        if not isinstance(branch, exp.Select) or branch.args.get("limit") is None:
            return _deny("MISSING_LIMIT", "查询结果分支必须带 LIMIT")

    return GuardResult(ok=True, tables=tables, functions=functions)


def allowed_tables_for(meta, extra: set[str] | None = None) -> set[str]:
    tables = {meta.table} | set(meta.views)
    if extra:
        tables |= extra
    return tables
