"""Core unit tests: time anchor, compiler, guard, and one end-to-end mock turn."""

from __future__ import annotations

import pytest

from backend.agent import TurnContext, run_turn
from backend.compile import SpecError, compile_spec, resolve_spec
from backend.config import SETTINGS
from backend.duck import DuckSession
from backend.llm import MockLLM
from backend.metadata import DatasetRegistry
from backend.models import QuerySpec, ResultSet
from backend.sqlguard import allowed_tables_for, guard_sql
from backend.store import STORE
from backend.timeanchor import resolve_relative
from backend.validate import ungrounded_numbers

REGISTRY = DatasetRegistry()


def ready(dataset_id: str) -> bool:
    try:
        return REGISTRY.get(dataset_id).ready
    except KeyError:
        return False


def compile_case(dataset_id: str, payload: dict):
    meta = REGISTRY.get(dataset_id)
    metrics = REGISTRY.metrics(dataset_id)
    spec = QuerySpec(**{"dataset_id": dataset_id, **payload})
    resolved = resolve_spec(spec, meta, metrics)
    return compile_spec(resolved, meta, metrics), resolved


# ---------------------------------------------------------------------------
# time anchor
# ---------------------------------------------------------------------------


def test_relative_range_uses_anchor_not_today():
    anchor = __import__("datetime").date(2011, 12, 9)
    resolved = resolve_relative("近12个月", anchor)
    assert resolved is not None
    assert resolved.end == anchor
    assert resolved.start.year == 2011 and resolved.start.month == 1


def test_relative_quarter_and_month():
    anchor = __import__("datetime").date(2011, 12, 9)
    quarter = resolve_relative("上季度", anchor)
    assert quarter is not None and quarter.start.month == 7
    last_month = resolve_relative("上月", anchor)
    assert last_month is not None and last_month.start.month == 11


# ---------------------------------------------------------------------------
# compiler
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
def test_metric_required_filter_is_injected():
    compiled, _ = compile_case(
        "customer_personality",
        {"intent": "kpi", "source": "customers", "metrics": ["avg_income"]},
    )
    assert "income IS NOT NULL" in compiled.sql


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_cancellation_filter_is_injected():
    compiled, _ = compile_case(
        "online_retail_ii",
        {"intent": "kpi", "source": "order_items", "metrics": ["gmv"]},
    )
    assert "NOT is_cancelled" in compiled.sql
    assert "quantity > 0" in compiled.sql


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
def test_compare_period_uses_previous_window():
    compiled, _ = compile_case(
        "customer_personality",
        {
            "intent": "kpi",
            "source": "customers",
            "metrics": ["total_spend"],
            "time": {"relative": "最近一个月", "grain": "month"},
            "compare": True,
        },
    )
    assert "UNION ALL" in compiled.sql
    assert "'current'" in compiled.sql
    assert "'previous'" in compiled.sql


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_trend_orders_by_period():
    compiled, _ = compile_case(
        "online_retail_ii",
        {"intent": "trend", "source": "order_items", "metrics": ["gmv"], "time": {"relative": "近12个月", "grain": "month"}},
    )
    assert 'ORDER BY "period"' in compiled.sql
    assert "date_trunc('month'" in compiled.sql


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_rfm_time_filter_falls_back_to_recency():
    compiled, _ = compile_case(
        "online_retail_ii",
        {
            "intent": "kpi",
            "source": "customer_rfm",
            "metrics": ["repurchase_rate"],
            "time": {"relative": "近3个月"},
        },
    )
    assert '"r_days" <=' in compiled.sql


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_category_is_rejected_without_capability():
    with pytest.raises(SpecError) as error:
        compile_case(
            "online_retail_ii",
            {"intent": "breakdown", "source": "order_items", "metrics": ["gmv"], "dimensions": ["category"]},
        )
    assert error.value.code in {"FIELD_UNKNOWN", "CAPABILITY_MISSING"}


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
def test_mixing_metrics_with_different_filters_is_rejected():
    with pytest.raises(SpecError) as error:
        compile_case(
            "customer_personality",
            {"intent": "kpi", "source": "customers", "metrics": ["avg_income", "avg_spend"]},
        )
    assert error.value.code == "MIXED_METRIC_FILTERS"


# ---------------------------------------------------------------------------
# guard
# ---------------------------------------------------------------------------


def test_guard_blocks_file_functions_and_ddl():
    allowed = {"order_items"}
    assert not guard_sql("SELECT * FROM read_csv_auto('x.csv') LIMIT 1", allowed).ok
    assert not guard_sql("SELECT * FROM order_items LIMIT 1; DROP TABLE order_items", allowed).ok
    assert not guard_sql("CREATE TABLE t AS SELECT 1", allowed).ok
    assert not guard_sql("SELECT * FROM secrets LIMIT 1", allowed).ok
    assert not guard_sql("SELECT * FROM order_items", allowed).ok


def test_guard_blocks_wall_clock_expressions():
    allowed = {"order_items"}
    assert not guard_sql("SELECT CURRENT_DATE AS d, count(*) AS n FROM order_items LIMIT 1", allowed).ok
    assert not guard_sql("SELECT now() AS d, count(*) AS n FROM order_items LIMIT 1", allowed).ok


def test_guard_allows_compiled_select():
    result = guard_sql('SELECT COUNT(*) AS n FROM "order_items" WHERE quantity > 0 LIMIT 10', {"order_items"})
    assert result.ok


def test_spec_tolerates_common_planner_spellings():
    spec = QuerySpec(
        dataset_id="online_retail_ii",
        source="orders",
        intent="time_series",
        metrics="gmv",
        dimensions="country",
        filters=[{"field": "country", "op": "=", "value": "United Kingdom"}],
        time={"relative": "近12个月", "grain": "monthly"},
        sort="time_asc",
        chart="area",
        limit=999,
    )
    assert spec.intent == "trend"
    assert spec.metrics == ["gmv"]
    assert spec.dimensions == ["country"]
    assert spec.sort == "dim"
    assert spec.chart == "line"
    assert spec.time is not None and spec.time.grain == "month"
    assert spec.limit == 500
    assert spec.filters[0].op == "eq"


def test_spec_normalizes_object_lists():
    spec = QuerySpec(
        dataset_id="online_retail_ii",
        source="order_items",
        intent="kpi",
        metrics=[{"id": "gmv"}],
        dimensions=[{"field": "country"}],
    )
    assert spec.metrics == ["gmv"]
    assert spec.dimensions == ["country"]


def test_grounding_accepts_ratios_and_ordinals():
    result = ResultSet(
        columns=["country", "active_customers"],
        rows=[["United Kingdom", 5353], ["Germany", 107], ["France", 95]],
        row_count=3,
    )
    # ratio 5353/107 ≈ 50.03
    assert ungrounded_numbers("英国活跃客户数是德国的约 50 倍", result) == []
    # ordinals are not measured values
    assert ungrounded_numbers("前 20 个国家里英国居首", result) == []
    # genuinely invented numbers are still rejected
    assert ungrounded_numbers("凭空出现的 1234.5 人", result) == ["1234.5"]


# ---------------------------------------------------------------------------
# one full mock turn
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_mock_turn_emits_chart_and_grounded_insight():
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-session",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "近12个月GMV月度趋势"))
    finally:
        duck.close()

    assert not any(event["event"] == "error" for event in events)
    chart = next(event["data"] for event in events if event["event"] == "chart")
    insight = next(event["data"] for event in events if event["event"] == "insight")
    done = next(event["data"] for event in events if event["event"] == "done")

    assert chart["chart"]["type"] == "line"
    assert chart["row_count"] == 12
    assert "NOT is_cancelled" in chart["sql"]
    assert insight["headline"]
    assert "无法回溯" not in " ".join(insight["caveats"])
    assert done["status"] == "ok"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_unsupported_question_returns_message_not_crash():
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-session",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "对比各渠道下单用户的转化率"))
    finally:
        duck.close()
    assert any(event["event"] == "error" for event in events)


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_model_unavailable_fails_fast_without_retry():
    from backend.llm import ModelError
    from backend.models import DatasetMeta  # noqa: F401

    class FailingLLM:
        name = "deepseek"

        def plan_spec(self, *_args, **_kwargs):
            raise ModelError("模型调用失败：Error code: 502", "MODEL_CALL_FAILED")

        def write_insight(self, *_args, **_kwargs):  # pragma: no cover - never reached
            raise AssertionError("insight must not be called")

    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-session",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=FailingLLM(),
        mode="deepseek",
    )
    try:
        events = list(run_turn(context, "近12个月GMV月度趋势"))
    finally:
        duck.close()

    error = next(event["data"] for event in events if event["event"] == "error")
    assert error["error"]["code"] == "MODEL_UNAVAILABLE"
    plan_events = [
        event for event in events if event["event"] == "stage" and event["data"]["stage"] == "plan"
    ]
    assert len(plan_events) == 2  # start + error, no repair retry


# ---------------------------------------------------------------------------
# DeepSeek request shape (no network: fake client)
# ---------------------------------------------------------------------------


class _FakeCompletions:
    def __init__(self, content: str) -> None:
        self.content = content
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        from types import SimpleNamespace

        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
        )


class _FakeClient:
    def __init__(self, content: str) -> None:
        from types import SimpleNamespace

        self.completions = _FakeCompletions(content)
        self.chat = SimpleNamespace(completions=self.completions)


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_deepseek_planner_payload_and_parsing():
    from backend.config import Settings
    from backend.llm import DeepSeekLLM

    client = _FakeClient(
        '{"spec": {"intent": "kpi", "source": "order_items", "metrics": ["gmv"]}, "assumptions": ["口径假设"]}'
    )
    llm = DeepSeekLLM(Settings(llm_api_key="test-key"))
    llm.client = client  # type: ignore[assignment]

    meta = REGISTRY.get("online_retail_ii")
    result = llm.plan_spec(meta, REGISTRY.metrics(meta.id), "近12个月GMV是多少")
    assert result.data["spec"]["metrics"] == ["gmv"]
    assert result.tokens_in == 120 and result.tokens_out == 30

    call = client.completions.calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert call["extra_body"] == {"thinking": {"type": "disabled"}}
    assert "online_retail_ii" in call["messages"][1]["content"]
    assert "订单" in call["messages"][1]["content"]
