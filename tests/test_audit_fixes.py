"""Regression tests for the 2026-12-12 correctness audit."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import duckdb
import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend import uploads as uploads_module
from backend.agent import TurnContext, _narrow_incompatible_metrics, run_turn
from backend.analysis_context import (
    build_context,
    dump_context,
    is_followup,
    load_context,
    render_memory,
)
from backend.app import app
from backend.charts import build_chart
from backend.cohort import cohort_spec, should_cohort
from backend.compile import SpecError, compile_spec, resolve_spec
from backend.config import SETTINGS
from backend.diagnose import (
    detect_anomaly,
    pick_dimension,
    should_diagnose,
    should_route_diagnostic,
    source_has_time,
)
from backend.duck import DuckSession
from backend.llm import DeepSeekLLM, LLMResult, MockLLM, insight_payload
from backend.metadata import DatasetRegistry, describe_meta
from backend.models import (
    DatasetMeta,
    Insight,
    InsightFact,
    InsightHypothesis,
    MetricRef,
    QuerySpec,
    ResultSet,
    TimeRange,
    normalize_insight_payload,
)
from backend.store import STORE, Store
from backend.sqlguard import allowed_tables_for, guard_sql
from backend.timeanchor import detect_relative, resolve_relative
from backend.uploads import UploadError, is_upload_id, load_upload, save_upload
from backend.validate import strip_ungrounded, validate_result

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
    return compile_spec(resolved, meta, metrics), resolved, meta, metrics


def upload_meta() -> tuple[DatasetMeta, dict[str, MetricRef]]:
    meta = DatasetMeta(
        id="up_0123abcd",
        name="渠道日报.csv",
        table="upload",
        grain="一行一条记录",
        columns=[{"name": "amount", "label": "amount", "type": "DOUBLE"}],
        capabilities={"upload": True},
        time_field="",
        unit="",
        ready=True,
    )
    metric = MetricRef(
        id="sum_amount",
        name="amount合计",
        source="upload",
        kind="simple",
        expr='SUM("amount")',
        format="number",
        default_chart="bar",
        synonyms=["amount"],
    )
    return meta, {"sum_amount": metric}


# ---------------------------------------------------------------------------
# A1: uploaded datasets can be described for the planner
# ---------------------------------------------------------------------------


def test_describe_meta_supports_uploads():
    meta, metrics = upload_meta()
    text = describe_meta(meta, metrics)
    assert "up_0123abcd" in text
    assert "sum_amount" in text


def test_deepseek_planner_prompt_handles_upload_dataset():
    meta, metrics = upload_meta()

    class Capture(DeepSeekLLM):
        def __init__(self) -> None:  # skip SDK init
            self.prompt = ""

        def _chat(self, system: str, user: str, **_kwargs) -> LLMResult:
            self.prompt = user
            return LLMResult({"spec": {"intent": "kpi", "source": "upload", "metrics": ["sum_amount"]}}, model="deepseek")

    llm = Capture()
    llm.plan_spec(meta, metrics, "amount 合计是多少")
    assert "up_0123abcd" in llm.prompt
    assert "sum_amount" in llm.prompt


# ---------------------------------------------------------------------------
# A2: the resolved spec is what gets validated, shown and persisted
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_turn_uses_resolved_time_range():
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-resolved",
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

    chart = next(event["data"] for event in events if event["event"] == "chart")
    insight = next(event["data"] for event in events if event["event"] == "insight")
    done = next(event["data"] for event in events if event["event"] == "done")

    assert "区间" in (chart["chart"]["note"] or "")
    time_range = chart["spec"]["time"]["range"]
    assert time_range["start"] < time_range["end"]
    assert time_range["end"] == "2011-12-09"
    assert any("时间口径" in caveat for caveat in insight["caveats"])
    stored = STORE.get_turn(done["turn_id"])
    assert stored["spec"]["time"]["range"]["end"] == "2011-12-09"


# ---------------------------------------------------------------------------
# A3: compare / detail guards and chart metadata
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_compare_requires_a_time_range():
    with pytest.raises(SpecError) as error:
        compile_case(
            "online_retail_ii",
            {"intent": "kpi", "source": "order_items", "metrics": ["gmv"], "compare": True},
        )
    assert error.value.code == "COMPARE_NEEDS_TIME"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_compare_rejects_trend():
    with pytest.raises(SpecError) as error:
        compile_case(
            "online_retail_ii",
            {
                "intent": "trend",
                "source": "order_items",
                "metrics": ["gmv"],
                "time": {"relative": "近3个月", "grain": "month"},
                "compare": True,
            },
        )
    assert error.value.code == "COMPARE_TREND_CONFLICT"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_detail_on_view_uses_view_columns():
    compiled, _resolved, _meta, _metrics = compile_case(
        "online_retail_ii",
        {"intent": "detail", "source": "customer_rfm", "metrics": ["avg_customer_spend"], "limit": 5},
    )
    assert '"r_days"' in compiled.sql
    assert '"customer_id"' in compiled.sql
    duck = DuckSession(REGISTRY.template_path("online_retail_ii"), read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert result.row_count > 0


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_compare_chart_uses_period_series_and_grain():
    compiled, resolved, meta, metrics = compile_case(
        "online_retail_ii",
        {
            "intent": "breakdown",
            "source": "order_items",
            "metrics": ["gmv"],
            "dimensions": ["country"],
            "time": {"relative": "近1个月", "grain": "month"},
            "compare": True,
            "limit": 5,
        },
    )
    duck = DuckSession(REGISTRY.template_path("online_retail_ii"), read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    chart = build_chart(resolved, meta, [metrics["gmv"]], result)
    assert chart.type == "bar"
    assert chart.series == "period"
    assert chart.x == "country"
    assert chart.grain == "month"
    assert chart.labels["current"] == "本期"
    assert chart.labels["previous"] == "上期"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_compare_top_n_ranks_by_current_metric():
    payload = {
        "intent": "breakdown",
        "source": "order_items",
        "metrics": ["gmv"],
        "dimensions": ["country"],
        "time": {"relative": "近1个月", "grain": "month"},
        "compare": True,
        "limit": 3,
    }
    compiled, _resolved, meta, _metrics = compile_case("online_retail_ii", payload)
    top_payload = {**payload, "compare": False}
    top_compiled, _resolved_top, _meta_top, _metrics_top = compile_case("online_retail_ii", top_payload)
    assert guard_sql(compiled.sql, allowed_tables_for(meta)).ok
    duck = DuckSession(REGISTRY.template_path("online_retail_ii"), read_only=True)
    try:
        compared = duck.query(compiled.sql)
        top = duck.query(top_compiled.sql)
    finally:
        duck.close()
    countries = {row[0] for row in compared.rows}
    assert len(countries) == 3
    assert countries == {row[0] for row in top.rows}
    assert len(compared.rows) == 6


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_compare_without_dimension_becomes_table():
    compiled, resolved, meta, metrics = compile_case(
        "online_retail_ii",
        {
            "intent": "kpi",
            "source": "order_items",
            "metrics": ["gmv"],
            "time": {"relative": "近1个月", "grain": "month"},
            "compare": True,
        },
    )
    duck = DuckSession(REGISTRY.template_path("online_retail_ii"), read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    chart = build_chart(resolved, meta, [metrics["gmv"]], result)
    assert chart.type == "table"
    assert chart.series is None


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_trend_bar_keeps_period_axis():
    compiled, resolved, meta, metrics = compile_case(
        "online_retail_ii",
        {
            "intent": "trend",
            "source": "order_items",
            "metrics": ["gmv"],
            "time": {"relative": "近6个月", "grain": "month"},
            "chart": "bar",
        },
    )
    duck = DuckSession(REGISTRY.template_path("online_retail_ii"), read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    chart = build_chart(resolved, meta, [metrics["gmv"]], result)
    assert chart.type == "bar"
    assert chart.x == "period"
    assert chart.series is None


# ---------------------------------------------------------------------------
# B2: empty results are not failures
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_empty_turn_persists_without_error_code():
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-empty",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(
            run_turn(
                context,
                "2020 年英国的 GMV",
                spec_override={
                    "intent": "detail",
                    "source": "order_items",
                    "metrics": ["gmv"],
                    "filters": [{"field": "country", "op": "eq", "value": "United Kingdom"}],
                    "time": {"range": {"start": "2020-01-01", "end": "2020-01-31"}},
                },
            )
        )
    finally:
        duck.close()
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["status"] == "empty"
    stored = STORE.get_turn(done["turn_id"])
    assert stored["error"] is None


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_incompatible_metrics_are_narrowed_not_fatal():
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-narrow",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(
            run_turn(
                context,
                "近12个月 GMV 与活跃客户数",
                spec_override={
                    "intent": "kpi",
                    "source": "order_items",
                    "metrics": ["gmv", "active_customers"],
                    "time": {"relative": "近12个月"},
                },
            )
        )
    finally:
        duck.close()
    done = next(event["data"] for event in events if event["event"] == "done")
    chart = next(event["data"] for event in events if event["event"] == "chart")
    plan_done = next(
        event["data"]
        for event in events
        if event["event"] == "stage" and event["data"]["stage"] == "plan" and event["data"]["status"] == "done"
    )
    assert done["status"] == "ok"
    assert chart["chart"]["y"] == ["gmv"]
    assert "口径" in (plan_done.get("detail") or "")
    assert any("口径" in assumption for assumption in chart["spec"]["assumptions"])
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert any("口径" in caveat for caveat in insight["caveats"])


def test_narrowing_ignores_required_where_order():
    first = MetricRef(
        id="a", name="A", source="upload", kind="simple", expr="SUM(x)", required_where=["x > 0", "y > 0"]
    )
    second = MetricRef(
        id="b", name="B", source="upload", kind="simple", expr="SUM(y)", required_where=["y > 0", "x > 0"]
    )
    spec = QuerySpec(dataset_id="up_x", source="upload", intent="kpi", metrics=["a", "b"])
    narrowed, notes = _narrow_incompatible_metrics(spec, {"a": first, "b": second})
    assert narrowed.metrics == ["a", "b"]
    assert notes == []


def test_repair_exhausted_reports_actual_repair_count():
    meta = REGISTRY.get("online_retail_ii") if ready("online_retail_ii") else None
    if meta is None:
        pytest.skip("dataset not prepared")

    class BrokenPlanner:
        name = "mock"

        def plan_spec(self, *_args, **_kwargs):
            raise SpecError("unknown metric", "METRIC_UNKNOWN")

    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-repairs",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=BrokenPlanner(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "永远失败的问题"))
    finally:
        duck.close()
    error = next(event["data"] for event in events if event["event"] == "error")
    assert error["error"]["code"] == "REPAIR_EXHAUSTED"
    turns = STORE.list_turns("test-repairs", limit=10)
    assert turns[-1]["repairs"] == SETTINGS.max_repairs


def test_relative_phrase_detection_matches_resolver():
    anchor = date(2011, 12, 9)
    phrases = ["上个月", "这个月", "上个季度", "这个季度", "年初至今", "全年", "半年", "近3个月"]
    for phrase in phrases:
        assert detect_relative(phrase), phrase
        assert resolve_relative(phrase, anchor), phrase

    meta = REGISTRY.get("online_retail_ii")
    spec = MockLLM().plan_spec(meta, REGISTRY.metrics(meta.id), "上个月GMV").data["spec"]
    assert spec["time"]["relative"] == "上个月"


def test_compare_keeps_null_dimension_and_honours_sort():
    csv = (
        "date,category,amount\n"
        "2024-02-01,A,10\n"
        "2024-02-01,,20\n"
        "2024-02-01,B,30\n"
        "2024-01-31,A,5\n"
        "2024-01-31,,6\n"
        "2024-01-31,B,7\n"
    )
    upload = save_upload("null-dim.csv", csv.encode("utf-8"))
    meta = upload["meta"]
    metrics = upload["metrics"]
    payload = {
        "dataset_id": meta.id,
        "source": "upload",
        "intent": "breakdown",
        "metrics": ["sum_amount"],
        "dimensions": ["category"],
        "time": {"range": {"start": "2024-02-01", "end": "2024-02-03"}},
        "compare": True,
        "limit": 3,
    }
    spec = QuerySpec(**payload)
    resolved = resolve_spec(spec, meta, metrics)
    compiled = compile_spec(resolved, meta, metrics)
    assert "IS NOT DISTINCT FROM" in compiled.sql
    duck = DuckSession(upload["duck_path"], read_only=True)
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert len(result.rows) == 6
    assert any(row[0] is None for row in result.rows)

    ascending = resolve_spec(QuerySpec(**{**payload, "sort": "metric_asc"}), meta, metrics)
    assert '"sum_amount" ASC NULLS LAST' in compile_spec(ascending, meta, metrics).sql
    by_dimension = resolve_spec(QuerySpec(**{**payload, "sort": "dim"}), meta, metrics)
    assert '"category" ASC NULLS LAST' in compile_spec(by_dimension, meta, metrics).sql


# ---------------------------------------------------------------------------
# B3: monitor window and recent failures
# ---------------------------------------------------------------------------


def test_monitor_window_uses_datetime_and_filters_failures(tmp_path):
    store = Store(path=tmp_path / "monitor.sqlite3")
    now = datetime.now(timezone.utc)

    def add_turn(turn_id: str, status: str, created: datetime) -> None:
        store.execute(
            "INSERT INTO turns (turn_id, session_id, question, status, error, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (turn_id, "s-test", "q", status, "boom", created.isoformat(timespec="seconds")),
        )

    add_turn("recent-ok", "ok", now - timedelta(hours=1))
    add_turn("recent-error", "error", now - timedelta(hours=2))
    add_turn("recent-running", "running", now - timedelta(minutes=5))
    add_turn("old-error", "error", now - timedelta(days=8))
    add_turn("boundary-old", "ok", now - timedelta(days=7, hours=2))

    summary = store.monitor_summary(days=7)
    assert summary["total_turns"] == 3
    ids = {item["turn_id"] for item in summary["recent_failures"]}
    assert "recent-error" in ids
    assert "recent-running" not in ids
    assert "old-error" not in ids
    store.close()


# ---------------------------------------------------------------------------
# C1: uploads
# ---------------------------------------------------------------------------


def test_upload_path_traversal_is_rejected():
    assert not is_upload_id("up_../../etc")
    assert load_upload("up_../../etc") is None
    assert load_upload("up_0123abcd") is None or True  # may not exist; must not raise


def test_upload_time_field_and_small_numeric_columns():
    csv = (
        "order_date,date,amount\n"
        "2024-01-01,2024-02-01,10\n"
        "2024-01-02,2024-02-02,20\n"
    )
    result = save_upload("two-rows.csv", csv.encode("utf-8"))
    meta = result["meta"]
    assert meta.time_field == "order_date"
    # "date" is a substring of "order_date" but must remain a usable dimension.
    assert any("date" in question["text"] for question in meta.questions)
    # two distinct values used to be filtered out by `distinct > 2`
    assert "sum_amount" in result["metrics"]


def test_upload_dt_column_is_parsed_as_date():
    csv = "dt,amount\n2024-01-01,10\n2024-01-02,20\n"
    result = save_upload("dt.csv", csv.encode("utf-8"))
    meta = result["meta"]
    assert meta.time_field == "dt"
    assert meta.anchor == date(2024, 1, 2)


def test_validate_content_tolerates_split_multibyte_character():
    head = b"a" * 8191 + "中".encode("utf-8")[:2]
    uploads_module._validate_content(head, ".csv")  # must not raise
    gbk_head = b"a" * 8191 + "中".encode("gbk")[:1]
    uploads_module._validate_content(gbk_head, ".csv")  # must not raise


def test_upload_rejection_leaves_no_directory():
    before = {path.name for path in uploads_module.UPLOAD_ROOT.glob("up_*")}
    with pytest.raises(UploadError):
        save_upload("binary.csv", b"\x00\x01\x02")
    after = {path.name for path in uploads_module.UPLOAD_ROOT.glob("up_*")}
    assert after == before


def test_upload_parse_failure_removes_folder(monkeypatch):
    before = {path.name for path in uploads_module.UPLOAD_ROOT.glob("up_*")}

    def boom(*_args, **_kwargs):
        raise RuntimeError("parse failed")

    monkeypatch.setattr(uploads_module, "_finalize_upload", boom)
    with pytest.raises(RuntimeError):
        save_upload("ok.csv", b"a,b\n1,2\n")
    after = {path.name for path in uploads_module.UPLOAD_ROOT.glob("up_*")}
    assert after == before


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
def test_prepared_data_nulls_suspicious_birth_years():
    connection = duckdb.connect(str(REGISTRY.template_path("customer_personality")), read_only=True)
    try:
        bad = connection.execute(
            "SELECT count(*) FROM customers WHERE birth_year IN (1893, 1899, 1900) AND age IS NOT NULL"
        ).fetchone()[0]
        total = connection.execute("SELECT count(*) FROM customers").fetchone()[0]
    finally:
        connection.close()
    assert bad == 0
    assert total == 2240


# ---------------------------------------------------------------------------
# D2: MockLLM rules
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
def test_mock_prefers_the_dimension_explicitly_introduced_by_按():
    meta = REGISTRY.get("customer_personality")
    result = MockLLM().plan_spec(meta, REGISTRY.metrics(meta.id), "按学历看婚姻状态的人均消费")
    spec = result.data["spec"]
    assert spec["dimensions"][0] == "education_level"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_mock_trend_without_relative_time_still_uses_trend_intent():
    meta = REGISTRY.get("online_retail_ii")
    result = MockLLM().plan_spec(meta, REGISTRY.metrics(meta.id), "GMV月度趋势")
    spec = result.data["spec"]
    assert spec["intent"] == "trend"
    assert spec["chart"] == "line"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_mock_patch_keeps_time_only_followup_but_replans_on_metric_switch():
    meta = REGISTRY.get("online_retail_ii")
    llm = MockLLM()
    metrics = REGISTRY.metrics(meta.id)
    first = llm.plan_spec(meta, metrics, "近12个月GMV月度趋势")
    previous = QuerySpec(**{"dataset_id": meta.id, **first.data["spec"]})

    patched = llm.plan_spec(meta, metrics, "最近三个月呢", previous)
    patched_spec = patched.data["spec"]
    assert patched_spec["time"]["relative"] in {"近3个月", "最近三个月", "近三个月"}
    assert "gmv" in patched_spec["metrics"]

    # A different source must replan instead of silently keeping the old metric.
    switched = llm.plan_spec(meta, metrics, "最近的复购率", previous)
    assert switched.data["spec"]["metrics"] == ["repurchase_rate"]


# ---------------------------------------------------------------------------
# D1: data egress + session/cache behaviour
# ---------------------------------------------------------------------------


def test_data_egress_strict_omits_rows():
    meta, metrics = upload_meta()
    spec = QuerySpec(dataset_id=meta.id, source="upload", intent="kpi", metrics=["sum_amount"])
    result = ResultSet(columns=["amount"], rows=[[1], [2]], row_count=2)
    payload = insight_payload(meta, spec, list(metrics.values()), result, [], include_rows=False)
    assert payload["rows"] == []
    assert payload["columns"] == ["amount"]


class _DummyDuck:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _dummy_session(session_id: str, duck: _DummyDuck) -> api_module.SessionState:
    meta, metrics = upload_meta()
    return api_module.SessionState(
        session_id=session_id,
        meta=meta,
        metrics=metrics,
        duck=duck,  # type: ignore[arg-type]
        kind="upload",
    )


def test_session_cache_ttl_and_capacity():
    state = api_module.AppState(registry=REGISTRY, llm=MockLLM(), ttl_seconds=10, max_sessions=1)
    duck = _DummyDuck()
    session = _dummy_session("s1", duck)
    state.touch(session)
    state.evict(now=time.monotonic() + 11)
    assert duck.closed is True
    assert "s1" not in state.sessions

    first, second = _DummyDuck(), _DummyDuck()
    state.touch(_dummy_session("s2", first))
    state.touch(_dummy_session("s3", second))
    state.evict()
    assert first.closed is True  # LRU overflow closed the oldest
    assert "s3" in state.sessions


def test_active_turn_is_not_evicted_and_blocks_a_second_turn():
    state = api_module.AppState(registry=REGISTRY, llm=MockLLM(), ttl_seconds=1, max_sessions=8)
    duck = _DummyDuck()
    session = _dummy_session("s4", duck)
    assert session.begin_turn() is True
    assert session.begin_turn() is False
    state.touch(session)
    state.evict(now=time.monotonic() + 100)
    assert duck.closed is False
    session.end_turn()
    assert session.begin_turn() is True


def test_capacity_eviction_skips_active_sessions():
    state = api_module.AppState(registry=REGISTRY, llm=MockLLM(), ttl_seconds=60, max_sessions=1)
    active_duck, idle_duck = _DummyDuck(), _DummyDuck()
    active = _dummy_session("active", active_duck)
    assert active.begin_turn() is True
    idle = _dummy_session("idle", idle_duck)
    state.touch(active)
    state.touch(idle)
    state.evict()
    assert "active" in state.sessions
    assert active_duck.closed is False
    assert idle_duck.closed is True


# ---------------------------------------------------------------------------
# HTTP: traversal, concurrent turn, pin/refresh persistence
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def _stream(client: TestClient, session_id: str, question: str, spec: dict | None = None) -> dict:
    events: dict[str, list] = {}
    payload: dict = {"session_id": session_id, "question": question}
    if spec:
        payload["spec"] = spec
    with client.stream("POST", "/api/chat/stream", json=payload) as response:
        name = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                events.setdefault(name, []).append(json.loads(line[6:]))
    return events


def test_api_rejects_traversal_dataset_id(client: TestClient):
    response = client.post("/api/sessions", json={"dataset_id": "up_../../etc"})
    assert response.status_code == 404


def test_api_rejects_concurrent_turn(client: TestClient):
    datasets = client.get("/api/datasets").json()["datasets"]
    dataset = next(item for item in datasets if item["id"] == "online_retail_ii")
    if not dataset["ready"]:
        pytest.skip("dataset not prepared")
    session = client.post("/api/sessions", json={"dataset_id": "online_retail_ii"}).json()
    state = api_module.get_state()
    live = state.sessions[session["session_id"]]
    live.active_turn = "test"
    live.active_since = time.monotonic()
    try:
        response = client.post(
            "/api/chat/stream",
            json={"session_id": session["session_id"], "question": "GMV 趋势"},
        )
        assert response.status_code == 409
    finally:
        live.active_turn = None


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_refresh_persists_new_sql_and_pin_requires_ok_turn(client: TestClient):
    datasets = client.get("/api/datasets").json()["datasets"]
    dataset = next(item for item in datasets if item["id"] == "online_retail_ii")
    session = client.post("/api/sessions", json={"dataset_id": dataset["id"]}).json()
    question = dataset["questions"][0]
    events = _stream(client, session["session_id"], question["text"], question["spec"])
    turn_id = events["done"][0]["turn_id"]

    card = client.post("/api/boards", json={"turn_id": turn_id, "title": "刷新持久化"}).json()
    refresh = client.post(f"/api/boards/{card['card_id']}/refresh")
    assert refresh.status_code == 200
    refreshed_sql = refresh.json()["sql"]
    cards = client.get("/api/boards").json()["cards"]
    stored = next(item for item in cards if item["card_id"] == card["card_id"])
    assert stored["sql"] == refreshed_sql
    assert stored["result"]["columns"] == refresh.json()["columns"]

    STORE.update_turn(turn_id, status="error")
    try:
        blocked = client.post("/api/boards", json={"turn_id": turn_id})
        assert blocked.status_code == 409
    finally:
        STORE.update_turn(turn_id, status="ok")

    STORE.update_card(card["card_id"], spec={"bad": True})
    invalid = client.post(f"/api/boards/{card['card_id']}/refresh")
    assert invalid.status_code in {409, 422}

    stored = next(
        item for item in client.get("/api/boards").json()["cards"] if item["card_id"] == card["card_id"]
    )
    assert stored["insight"] is None

    STORE.update_card(
        card["card_id"],
        result={"columns": ["name"], "rows": [["a|b\nc"]]},
        chart={"type": "table", "x": None, "y": ["name"], "labels": {"name": "名称"}},
    )
    export = client.get(f"/api/boards/{card['card_id']}/export.md")
    assert "a\\|b c" in export.text


def test_filter_overlap_uses_tokens_and_required_where():
    metric = MetricRef(
        id="gmv",
        name="GMV",
        source="order_items",
        kind="simple",
        expr="SUM(line_revenue)",
        required_where=["quantity > 0", "NOT is_cancelled"],
    )
    overlapping = QuerySpec(
        dataset_id="d",
        source="order_items",
        intent="kpi",
        metrics=["gmv"],
        filters=[{"field": "is_cancelled", "op": "eq", "value": True}],
    )
    result = ResultSet(columns=["gmv"], rows=[[1.0]], row_count=1)
    codes = {issue.code for issue in validate_result(overlapping, [metric], result)}
    assert "FILTER_OVERLAPS_METRIC" in codes

    unrelated = QuerySpec(
        dataset_id="d",
        source="order_items",
        intent="kpi",
        metrics=["gmv"],
        filters=[{"field": "country", "op": "eq", "value": "United Kingdom"}],
    )
    assert not any(
        issue.code == "FILTER_OVERLAPS_METRIC" for issue in validate_result(unrelated, [metric], result)
    )

    customer_metric = MetricRef(
        id="count_id", name="客户数", source="order_items", kind="simple", expr="SUM(customer_id)"
    )
    short_field = QuerySpec(
        dataset_id="d",
        source="order_items",
        intent="kpi",
        metrics=["count_id"],
        filters=[{"field": "id", "op": "gt", "value": 0}],
    )
    assert not any(
        issue.code == "FILTER_OVERLAPS_METRIC"
        for issue in validate_result(short_field, [customer_metric], result)
    )


def test_ratio_expression_is_parenthesized():
    metric = MetricRef(
        id="mix",
        name="混合比率",
        source="order_items",
        kind="ratio",
        numerator="SUM(a) + SUM(b)",
        denominator="SUM(c) - SUM(d)",
    )
    assert metric.expression() == "(SUM(a) + SUM(b)) / (SUM(c) - SUM(d))"


def test_normalize_insight_payload_tolerates_model_drift():
    raw = {
        "headline": 123,
        "facts": ["一条字符串事实", {"text": "带步骤的事实", "step_id": None}, {"text": ""}],
        "hypotheses": "一条推测",
        "caveats": "单条说明",
        "next_suggestions": ["下一步"],
    }
    payload = normalize_insight_payload(raw)
    insight = Insight(**payload)
    assert insight.headline == "123"
    assert [fact.text for fact in insight.facts] == ["一条字符串事实", "带步骤的事实"]
    assert insight.facts[1].step_id == "s1"
    assert insight.hypotheses[0].text == "一条推测"
    assert insight.caveats == ["单条说明"]


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_cohort_question_uses_deterministic_template():
    meta = REGISTRY.get("online_retail_ii")
    metrics = REGISTRY.metrics(meta.id)
    question = "新客户首购后，后续月份还有多少人回来购买？"
    assert should_cohort(question, meta) is True
    customer = REGISTRY.get("customer_personality")
    assert should_cohort("新客户首购后还有多少人回来购买", customer) is False

    spec = cohort_spec(meta, metrics)
    assert spec is not None
    assert spec.source == "cohort_retention"
    assert spec.intent == "cohort"
    assert spec.analysis is not None and spec.analysis.kind == "cohort"

    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=metrics,
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, question))
    finally:
        duck.close()
    done = next(event["data"] for event in events if event["event"] == "done")
    chart = next(event["data"] for event in events if event["event"] == "chart")
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert done["status"] == "ok"
    assert chart["spec"]["source"] == "cohort_retention"
    assert chart["chart"]["type"] == "heatmap"
    assert chart["chart"]["analysis_kind"] == "cohort"
    assert chart["row_count"] == 25
    assert len(chart["columns"]) == 14
    assert "cohort_size" in chart["columns"] and "retention_12" in chart["columns"]
    assert insight["facts"]
    assert any("首购" in item for item in chart["spec"]["assumptions"])


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_cohort_time_filter_compiles_on_cohort_month():
    meta = REGISTRY.get("online_retail_ii")
    metrics = REGISTRY.metrics(meta.id)
    spec = cohort_spec(meta, metrics)
    assert spec is not None
    payload = spec.model_dump(mode="json")
    payload["metrics"] = ["cohort_size", "retained_m1", "retained_m3"]
    payload["time"] = {"range": {"start": "2011-01-01", "end": "2011-01-31"}, "grain": "month"}
    compiled = compile_spec(QuerySpec(**payload), meta, metrics)
    assert "cohort_month" in compiled.sql
    assert "2011-01-01" in compiled.sql


def test_followup_words_and_new_question():
    for question in (
        "只看英国",
        "按商品拆解",
        "异常月各国贡献",
        "峰值表现",
        "去掉收入过滤",
        "换成柱状图",
        "那4月呢",
        "那第3个月呢",
    ):
        assert is_followup(question), question
    assert is_followup("各渠道转化率怎么样呢") is False


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_previous_is_only_sent_for_followups():
    class Capture(MockLLM):
        def __init__(self) -> None:
            self.previous_seen: list[QuerySpec | None] = []
            self.memory_seen: list[str | None] = []

        def plan_spec(self, meta, metrics, question, previous=None, memory=None):  # noqa: ANN001
            self.previous_seen.append(previous)
            self.memory_seen.append(memory)
            return super().plan_spec(meta, metrics, question, previous, memory)

    meta = REGISTRY.get("online_retail_ii")
    previous = QuerySpec(
        dataset_id=meta.id,
        source="order_items",
        intent="trend",
        metrics=["gmv"],
        time={"relative": "近12个月", "grain": "month"},
    )
    context = {
        "goal": "英国 GMV",
        "dataset_id": meta.id,
        "confirmed": {"filters": [{"field": "country", "op": "eq", "value": "United Kingdom"}]},
    }

    for question, expect_previous in (
        ("近12个月GMV趋势", False),
        ("只看英国", True),
    ):
        llm = Capture()
        duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
        turn_context = TurnContext(
            session_id=f"history-{question}",
            meta=meta,
            metrics=REGISTRY.metrics(meta.id),
            duck=duck,
            store=STORE,
            llm=llm,
            mode="mock",
            analysis_context=context,
        )
        try:
            events = list(run_turn(turn_context, question, previous=previous))
        finally:
            duck.close()
        assert any(event["event"] == "done" for event in events)
        assert (llm.previous_seen[0] is not None) is expect_previous
        if expect_previous:
            assert llm.memory_seen[0] and "United Kingdom" in llm.memory_seen[0]
        else:
            assert llm.memory_seen[0] and "不要把历史过滤条件" in llm.memory_seen[0]
            assert "United Kingdom" not in llm.memory_seen[0]


def test_grounding_never_mixes_step_column_stats():
    first = ResultSet(columns=["a"], rows=[[100.0]], row_count=10)
    second = ResultSet(columns=["a"], rows=[[50.0]], row_count=20)
    insight = Insight(
        headline="总计 150，共 30 行",
        facts=[InsightFact(text="第一步为 100", step_id="s1")],
    )
    stripped = strip_ungrounded(insight, {"s1": first, "s2": second})
    assert stripped.headline != "总计 150，共 30 行"
    assert stripped.facts[0].text == "第一步为 100"


def test_decimal_values_are_grounded_and_detected():
    result = ResultSet(
        columns=["period", "gmv"],
        rows=[
            ["2011-01-01", Decimal("100.5")],
            ["2011-02-01", Decimal("90.5")],
            ["2011-03-01", Decimal("80.5")],
        ],
        row_count=3,
    )
    spec = QuerySpec(dataset_id="d", source="t", intent="trend", metrics=["gmv"])
    anomaly = detect_anomaly(spec, result)
    assert anomaly is not None and anomaly["label"] == "2011-03"
    insight = Insight(
        headline="从 100.5 降到 80.5",
        facts=[InsightFact(text="期末为 80.5", step_id="s1")],
    )
    stripped = strip_ungrounded(insight, result)
    assert stripped.facts


def test_explicit_month_range_and_memory_followup_gating():
    from backend.diagnose import explicit_month_range

    anchor = date(2011, 12, 9)
    month = explicit_month_range("为什么2011-04英国GMV下跌", anchor)
    assert month == TimeRange(start=date(2011, 4, 1), end=date(2011, 4, 30))
    assert explicit_month_range("4月怎么跌了", anchor).start == date(2011, 4, 1)
    assert explicit_month_range("2011-01 到 2011-11 的 GMV 趋势", anchor) is None
    assert explicit_month_range("对比 2011-10 和 2011-11", anchor) is None
    assert explicit_month_range("近1月 GMV 走势", anchor) is None
    assert explicit_month_range("最近1月 GMV 走势", anchor) is None
    assert explicit_month_range("2011-04-15 发生了什么", anchor) is None

    context = {
        "goal": "看英国 GMV",
        "dataset_id": "online_retail_ii",
        "confirmed": {"filters": [{"field": "country", "value": "UK"}]},
        "anchors": [{"kind": "anomaly_period", "value": "2011-04"}],
    }
    independent = render_memory(context, "online_retail_ii", followup=False)
    assert independent and "不要把历史过滤条件" in independent
    assert "United Kingdom" not in independent
    followup = render_memory(context, "online_retail_ii", followup=True)
    assert followup and "UK" in followup
    compact = render_memory(context, "online_retail_ii", compact=True)
    assert compact and "confirmed" in compact and "findings" not in compact
    assert len(compact) <= 900


# ---------------------------------------------------------------------------
# 5th round: diagnostic intent protection, dimensions, grounding, memory
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_diagnostic_trigger_respects_explicit_time_and_tone():
    meta = REGISTRY.get("online_retail_ii")
    assert should_diagnose("为什么最近 GMV 下跌", meta) is True
    assert should_diagnose("为什么 2011-04 英国 GMV 下跌", meta) is False
    assert should_diagnose("为什么客单价异常高", meta) is False
    assert should_diagnose("为什么最近复购率下降", meta) is True


@pytest.mark.skipif(not ready("customer_personality"), reason="dataset not prepared")
@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_adaptive_router_gate_excludes_explicit_time_and_non_diagnostic_questions():
    meta = REGISTRY.get("online_retail_ii")
    assert should_route_diagnostic("为什么最近 GMV 变化", meta) is True
    assert should_route_diagnostic("为什么 2011-04 英国 GMV 变化", meta) is False
    assert should_route_diagnostic("近 12 个月 GMV 趋势", meta) is False
    customer = REGISTRY.get("customer_personality")
    assert should_route_diagnostic("为什么收入变化", customer) is False


def test_diagnostic_skips_sources_without_the_dataset_time_field():
    meta = REGISTRY.get("customer_personality")
    assert source_has_time(meta, "customers") is True
    assert source_has_time(meta, "category_spend") is False


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_diagnostic_does_not_force_trend_on_customer_rfm(monkeypatch):
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-view-diagnostic",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "为什么最近复购率下降"))
    finally:
        duck.close()
    error = next((event["data"] for event in events if event["event"] == "error"), None)
    done = next(event["data"] for event in events if event["event"] == "done")
    assert error is None
    assert done["status"] == "ok"
    chart = next(event["data"] for event in events if event["event"] == "chart")
    assert chart["spec"]["source"] == "customer_rfm"
    assert not chart.get("steps")


def test_pick_dimension_handles_upload_chinese_columns_and_views():
    csv = "日期,地区,金额\n2024-01-01,北京,10\n2024-01-02,上海,20\n2024-01-03,广州,30\n"
    upload = save_upload("regions.csv", csv.encode("utf-8"))
    chosen = pick_dimension(upload["meta"], "upload")
    assert chosen is not None and chosen[0] == "地区"

    meta = REGISTRY.get("online_retail_ii")
    assert pick_dimension(meta, "customer_segments")[0] == "segment"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_diagnostic_without_dimension_explains_instead_of_false_negative(monkeypatch):
    import backend.agent as agent_module

    monkeypatch.setattr(agent_module, "pick_dimension", lambda *_args, **_kwargs: None)
    meta = REGISTRY.get("online_retail_ii")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-no-dimension",
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "为什么最近 GMV 下跌"))
    finally:
        duck.close()
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert any("没有可自动拆解" in caveat for caveat in insight["caveats"])


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_diagnostic_memory_includes_anomaly_and_drill_anchors():
    meta = REGISTRY.get("online_retail_ii")
    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        list(run_turn(context, "为什么最近 GMV 下跌"))
    finally:
        duck.close()
    stored = load_context(STORE.get_session(session_id)["analysis_context"])
    kinds = {(anchor["kind"], anchor["field"]) for anchor in stored["anchors"]}
    assert ("anomaly_period", "period") in kinds
    assert ("top_group", "country") in kinds
    anomaly = next(anchor for anchor in stored["anchors"] if anchor["kind"] == "anomaly_period")
    assert anomaly["range"]["start"].endswith("-01")
    assert anomaly["range"]["end"] <= "2011-12-09"


def test_compare_turn_memory_has_no_current_or_previous_anchors():
    if not ready("online_retail_ii"):
        pytest.skip("dataset not prepared")
    meta = REGISTRY.get("online_retail_ii")
    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        list(
            run_turn(
                context,
                "近三个月 GMV 环比",
                spec_override={
                    "intent": "kpi",
                    "source": "order_items",
                    "metrics": ["gmv"],
                    "time": {"relative": "近3个月", "grain": "month"},
                    "compare": True,
                },
            )
        )
    finally:
        duck.close()
    stored = load_context(STORE.get_session(session_id)["analysis_context"])
    values = {str(anchor.get("value")) for anchor in stored.get("anchors", [])}
    assert "current" not in values
    assert "previous" not in values


def test_grounding_merges_steps_and_rejects_unknown_step():
    first = ResultSet(columns=["a"], rows=[[100.0]], row_count=1)
    second = ResultSet(columns=["b"], rows=[[50.0]], row_count=1)
    insight = Insight(
        headline="100 与 50 同时出现",
        facts=[
            InsightFact(text="整体为 100", step_id="s1"),
            InsightFact(text="英国为 50", step_id="s2"),
            InsightFact(text="不存在步骤的 100", step_id="s9"),
        ],
        hypotheses=[],
    )
    stripped = strip_ungrounded(insight, {"s1": first, "s2": second})
    assert stripped.headline == "100 与 50 同时出现"
    assert [fact.step_id for fact in stripped.facts] == ["s1", "s2"]
    assert any("不存在的步骤" in caveat for caveat in stripped.caveats)

    dated = Insight(
        headline="2011 年 4 月 GMV 为 100",
        facts=[InsightFact(text="2011 年 4 月 GMV 为 100", step_id="s1")],
    )
    kept = strip_ungrounded(dated, {"s1": first})
    assert kept.facts and kept.headline == "2011 年 4 月 GMV 为 100"


def test_detect_anomaly_skips_missing_months_and_prefers_percentage():
    spec = QuerySpec(dataset_id="d", source="t", intent="trend", metrics=["gmv"])
    gapped = ResultSet(
        columns=["period", "gmv"],
        rows=[
            ["2011-01-01", 100],
            ["2011-02-01", 110],
            ["2011-04-01", 50],
        ],
        row_count=3,
    )
    assert detect_anomaly(spec, gapped) is None

    percentage = ResultSet(
        columns=["period", "gmv"],
        rows=[
            ["2011-01-01", 100],
            ["2011-02-01", 200],
            ["2011-03-01", 100],
            ["2011-04-01", 1100],
            ["2011-05-01", 950],
        ],
        row_count=5,
    )
    anomaly = detect_anomaly(spec, percentage)
    assert anomaly is not None and anomaly["label"] == "2011-03"


def test_mock_uses_memory_range_for_followup():
    meta, metrics = upload_meta()
    memory = json.dumps(
        {
            "version": 1,
            "dataset_id": meta.id,
            "anchors": [
                {
                    "kind": "anomaly_period",
                    "field": "period",
                    "value": "2011-04",
                    "range": {"start": "2011-04-01", "end": "2011-04-30"},
                }
            ],
        }
    )
    spec = MockLLM().plan_spec(meta, metrics, "看下刚才那个月的 amount", memory=memory).data["spec"]
    assert spec["time"]["range"]["start"] == "2011-04-01"


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_strict_egress_uses_local_insight():
    meta = REGISTRY.get("online_retail_ii")
    original = SETTINGS.data_egress
    object.__setattr__(SETTINGS, "data_egress", "strict")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id="test-strict",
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
        object.__setattr__(SETTINGS, "data_egress", original)
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert insight["generated_by"] == "local"
    assert insight["facts"]


# ---------------------------------------------------------------------------
# M1: facts / hypotheses + session analysis memory
# ---------------------------------------------------------------------------


def test_legacy_bullets_are_mapped_to_facts():
    insight = Insight(headline="h", bullets=[{"text": "GMV 为 100"}])
    assert insight.facts[0].text == "GMV 为 100"
    assert insight.facts[0].step_id == "s1"


def test_grounding_separates_facts_and_hypotheses():
    result = ResultSet(columns=["gmv"], rows=[[100.0]], row_count=1)
    insight = Insight(
        headline="GMV 为 100",
        facts=[InsightFact(text="GMV 为 100"), InsightFact(text="凭空出现 999")],
        hypotheses=[
            InsightHypothesis(text="可能与季节有关"),
            InsightHypothesis(text="增长了 42%"),
        ],
    )
    stripped = strip_ungrounded(insight, result)
    assert [fact.text for fact in stripped.facts] == ["GMV 为 100"]
    assert [item.text for item in stripped.hypotheses] == ["可能与季节有关"]
    assert any("推测" in caveat for caveat in stripped.caveats)


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_analysis_context_persists_anchors_and_memory():
    meta = REGISTRY.get("online_retail_ii")
    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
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
    assert any(event["event"] == "insight" for event in events)

    row = STORE.get_session(session_id)
    stored = load_context(row["analysis_context"])
    assert stored["goal"] == "近12个月GMV月度趋势"
    assert stored["confirmed"]["metrics"] == ["gmv"]
    assert stored["confirmed"]["time"]["end"] == "2011-12-09"
    peak = next(anchor for anchor in stored["anchors"] if anchor["kind"] == "peak_period")
    assert peak["value"] == "2011-11"

    same = render_memory(stored, meta.id)
    other = render_memory(stored, "customer_personality")
    assert same and "peak_period" in same
    assert other and "peak_period" not in other


def test_deepseek_planner_prompt_includes_session_memory():
    meta, metrics = upload_meta()

    class Capture(DeepSeekLLM):
        def __init__(self) -> None:  # skip SDK init
            self.prompt = ""

        def _chat(self, system: str, user: str, **_kwargs) -> LLMResult:
            self.prompt = user
            return LLMResult({"spec": {"intent": "kpi", "source": "upload", "metrics": ["sum_amount"]}}, model="deepseek")

    llm = Capture()
    llm.plan_spec(
        meta,
        metrics,
        "继续看",
        memory='{"goal": "看渠道"}',
        notes=[
            {
                "question": "各渠道转化率",
                "reason": "repaired",
                "error_code": "REPAIRED",
                "spec": {"intent": "kpi", "source": "upload", "metrics": ["sum_amount"]},
            }
        ],
    )
    assert "会话分析记忆" in llm.prompt
    assert "看渠道" in llm.prompt
    assert "已审核易错提醒" in llm.prompt
    assert "REPAIRED" in llm.prompt


def test_store_migrates_analysis_context_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE sessions (session_id TEXT PRIMARY KEY, dataset_id TEXT, dataset_name TEXT, kind TEXT, created_at TEXT);"
    )
    connection.close()
    store = Store(path=path)
    try:
        columns = {
            row[1] for row in store.execute("PRAGMA table_info(sessions)")
        }
    finally:
        store.close()
    assert "analysis_context" in columns


def test_export_contains_facts_and_hypotheses(client: TestClient):
    card_id = STORE.add_card(
        {
            "title": "事实/推测导出",
            "dataset_id": "online_retail_ii",
            "dataset_name": "交易",
            "chart": {"type": "table", "x": None, "y": [], "labels": {}},
            "result": {"columns": ["gmv"], "rows": [[1]]},
            "insight": {
                "headline": "结论",
                "facts": [{"text": "GMV 为 1", "step_id": "s1"}],
                "hypotheses": [{"text": "可能与季节有关", "basis": "历史规律"}],
            },
            "spec": {},
            "sql": "SELECT 1",
        }
    )
    export = client.get(f"/api/boards/{card_id}/export.md")
    assert "## 数据事实" in export.text
    assert "## 归因推测（待验证）" in export.text
    assert "（依据：历史规律）" in export.text


# ---------------------------------------------------------------------------
# M2: bounded two-step diagnostic
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_diagnostic_turn_builds_two_steps():
    meta = REGISTRY.get("online_retail_ii")
    assert should_diagnose("为什么最近 GMV 下跌", meta) is True
    assert should_diagnose("近12个月GMV趋势", meta) is False
    customer = REGISTRY.get("customer_personality")
    assert should_diagnose("为什么收入下降", customer) is False

    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "为什么最近 GMV 下跌"))
    finally:
        duck.close()
    chart = next(event["data"] for event in events if event["event"] == "chart")
    insight = next(event["data"] for event in events if event["event"] == "insight")
    done = next(event["data"] for event in events if event["event"] == "done")

    assert done["status"] == "ok"
    assert [step["step_id"] for step in chart["steps"]] == ["s1", "s2"]
    assert chart["diagnostic"]["dimension"]["field"] == "country"
    assert chart["diagnostic"]["anomaly"]["period"] != "2011-12"
    assert any(fact.get("step_id") == "s2" for fact in insight["facts"])
    assert any("结构变化" in item["text"] for item in insight["hypotheses"])
    stored = STORE.get_turn(done["turn_id"])
    assert len(stored["steps"]) == 2


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_adaptive_router_can_skip_or_allow_soft_diagnostic():
    meta = REGISTRY.get("online_retail_ii")

    class RoutedMock(MockLLM):
        def __init__(self, step2: bool) -> None:
            self.step2 = step2

        def route_diagnostic(self, *_args, **_kwargs) -> LLMResult:
            return LLMResult(
                {"step2": self.step2, "reason": "soft diagnostic"},
                model="mock",
            )

    def run(step2: bool):
        duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
        context = TurnContext(
            session_id=STORE.add_session(meta.id, meta.name, "builtin"),
            meta=meta,
            metrics=REGISTRY.metrics(meta.id),
            duck=duck,
            store=STORE,
            llm=RoutedMock(step2),
            mode="deepseek",
        )
        try:
            events = list(run_turn(context, "为什么最近 GMV 变化"))
        finally:
            duck.close()
        return (
            next(event["data"] for event in events if event["event"] == "chart"),
            next(event["data"] for event in events if event["event"] == "insight"),
        )

    skipped_chart, skipped_insight = run(False)
    assert "steps" not in skipped_chart
    assert any("路由判断无需第二步下钻" in item for item in skipped_insight["caveats"])
    allowed_chart, _ = run(True)
    assert [step["step_id"] for step in allowed_chart["steps"]] == ["s1", "s2"]


def test_deepseek_router_prompt_contains_anomaly_and_dimension():
    meta, metrics = upload_meta()

    class Capture(DeepSeekLLM):
        def __init__(self) -> None:  # skip SDK init
            self.prompt = ""

        def _chat(self, system: str, user: str, **_kwargs) -> LLMResult:
            self.prompt = user
            return LLMResult({"step2": True, "reason": "ok"}, model="deepseek")

    llm = Capture()
    spec = QuerySpec(dataset_id=meta.id, source="upload", intent="trend", metrics=["sum_amount"])
    result = ResultSet(columns=["period", "sum_amount"], rows=[["2026-01-01", 10.0]], row_count=1)
    reply = llm.route_diagnostic(
        meta,
        "为什么最近金额变化",
        spec,
        result,
        {"label": "2026-01", "pct": -0.2, "metric": "sum_amount", "delta": -2.0},
        ("amount", "金额"),
    )
    assert reply.data["step2"] is True
    assert "candidate_dimension" in llm.prompt
    assert "2026-01" in llm.prompt


@pytest.mark.skipif(not ready("online_retail_ii"), reason="dataset not prepared")
def test_pin_can_select_a_diagnostic_step(client: TestClient):
    meta = REGISTRY.get("online_retail_ii")
    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    context = TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=REGISTRY.metrics(meta.id),
        duck=duck,
        store=STORE,
        llm=MockLLM(),
        mode="mock",
    )
    try:
        events = list(run_turn(context, "为什么最近 GMV 下跌"))
    finally:
        duck.close()
    done = next(event["data"] for event in events if event["event"] == "done")
    response = client.post(
        "/api/boards",
        json={"turn_id": done["turn_id"], "step_id": "s2", "title": "异常月拆解"},
    )
    assert response.status_code == 200
    card_id = response.json()["card_id"]
    card = STORE.get_card(card_id)
    assert card["chart"]["x"] == "country"
    assert card["insight"]["facts"]
    assert all(fact.get("step_id") == "s2" for fact in card["insight"]["facts"])
    assert any("仅包含步骤" in caveat for caveat in card["insight"]["caveats"])
    missing = client.post(
        "/api/boards",
        json={"turn_id": done["turn_id"], "step_id": "s9"},
    )
    assert missing.status_code == 404
