"""Quick end-to-end smoke check without HTTP: compile, guard, execute, chart."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.charts import build_chart  # noqa: E402
from backend.compile import SpecError, compile_spec, resolve_spec  # noqa: E402
from backend.duck import DuckSession  # noqa: E402
from backend.metadata import DatasetRegistry  # noqa: E402
from backend.models import QuerySpec  # noqa: E402
from backend.sqlguard import allowed_tables_for, guard_sql  # noqa: E402


def run(dataset_id: str, spec_dict: dict, registry: DatasetRegistry) -> None:
    meta = registry.get(dataset_id)
    metrics = registry.metrics(dataset_id)
    spec = QuerySpec(**{"dataset_id": dataset_id, **spec_dict})
    resolved = resolve_spec(spec, meta, metrics)
    compiled = compile_spec(resolved, meta, metrics)
    guard = guard_sql(compiled.sql, allowed_tables_for(meta))
    if not guard.ok:
        print("GUARD FAIL:", guard.code, guard.reason)
        print(compiled.sql)
        return
    duck = DuckSession(registry.template_path(dataset_id), read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    chart = build_chart(resolved, meta, [metrics[m] for m in resolved.metrics], result)
    print(f"\n=== {dataset_id} :: {spec_dict.get('title', '')} ===")
    print("SQL:\n" + compiled.sql)
    print("rows:", result.row_count, "cols:", result.columns, "elapsed:", result.elapsed_ms, "ms")
    print("head:", json.dumps(result.rows[:4], ensure_ascii=False, default=str)[:400])
    print("chart:", chart.model_dump(mode="json"))


def main() -> int:
    registry = DatasetRegistry()
    cases = [
        ("customer_personality", {"intent": "breakdown", "source": "customers", "metrics": ["avg_spend"], "dimensions": ["education_level"], "limit": 10}),
        ("customer_personality", {"intent": "kpi", "source": "customers", "metrics": ["response_rate"], "filters": [{"field": "income", "op": "gte", "value": 80000}]}),
        ("customer_personality", {"intent": "kpi", "source": "customers", "metrics": ["web_conversion"]}),
        ("customer_personality", {"intent": "breakdown", "source": "category_spend", "metrics": ["category_amount"], "dimensions": ["category"]}),
        ("online_retail_ii", {"intent": "trend", "source": "order_items", "metrics": ["gmv"], "time": {"relative": "近12个月", "grain": "month"}, "limit": 24}),
        ("online_retail_ii", {"intent": "breakdown", "source": "order_items", "metrics": ["gmv"], "dimensions": ["description"], "filters": [{"field": "description", "op": "not_null"}], "limit": 10}),
        ("online_retail_ii", {"intent": "kpi", "source": "customer_rfm", "metrics": ["repurchase_rate", "repeat_revenue_share"]}),
        ("online_retail_ii", {"intent": "segment", "source": "customer_segments", "metrics": ["rfm_customers"], "dimensions": ["segment"]}),
        ("online_retail_ii", {"intent": "kpi", "source": "order_items", "metrics": ["return_rate"]}),
    ]
    for dataset_id, spec in cases:
        try:
            run(dataset_id, spec, registry)
        except SpecError as exc:
            print("SPEC ERROR", dataset_id, exc.code, exc)

    # negative cases
    for dataset_id, spec in [
        ("online_retail_ii", {"intent": "breakdown", "source": "order_items", "metrics": ["gmv"], "dimensions": ["category"]}),
        ("customer_personality", {"intent": "kpi", "source": "customers", "metrics": ["avg_income", "avg_spend"]}),
    ]:
        try:
            run(dataset_id, spec, registry)
        except (SpecError, ValueError) as exc:
            print("expected rejection:", getattr(exc, "code", "?"), str(exc)[:80])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
