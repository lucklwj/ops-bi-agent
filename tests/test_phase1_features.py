"""P1: benchmark plumbing, owner semantics, examples, clarify and inspection."""

from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend.agent import TurnContext, run_turn
from backend.app import app
from backend.compile import compile_spec, resolve_spec
from backend.duck import DuckSession
from backend.examples import retrieve_examples, retrieve_planner_notes, score
from backend.formula import FormulaError, compile_formula, validate_formula
from backend.inspection import inspect_dataset
from backend.llm import LLMResult, MockLLM
from backend.metadata import DatasetRegistry
from backend.models import DatasetMeta, MetricRef, QuerySpec, ResultSet
from backend.retrieval import resolve_retrieval_scorer
from backend.semantics import merge_semantics
from backend.config import SETTINGS
from backend.store import Store

REGISTRY = DatasetRegistry()


def _meta() -> DatasetMeta:
    return DatasetMeta(
        id="up_testmeta",
        name="test.csv",
        table="upload",
        rows=2,
        anchor=date(2026, 1, 2),
        time_field="日期",
        columns=[
            {"name": "日期", "label": "日期", "type": "DATE"},
            {"name": "实付金额", "label": "实付金额", "type": "DOUBLE"},
            {"name": "退款", "label": "退款", "type": "DOUBLE"},
        ],
    )


def _formula() -> dict:
    return {
        "op": "sub",
        "left": {"agg": "sum", "field": "实付金额"},
        "right": {"agg": "sum", "field": "退款"},
    }


def test_formula_is_structured_and_quoted():
    meta = _meta()
    validate_formula(_formula(), meta)
    sql = compile_formula(_formula())
    assert 'SUM("实付金额")' in sql and 'SUM("退款")' in sql
    with pytest.raises(FormulaError):
        validate_formula(
            {"op": "add", "left": {"agg": "sum", "field": "不存在"}, "right": {"const": 1}},
            meta,
        )
    with pytest.raises(FormulaError):
        validate_formula(
            {"op": "add", "left": {"agg": "sum", "field": "日期"}, "right": {"const": 1}},
            meta,
        )


def test_owner_scoped_semantics_merge(tmp_path):
    store = Store(tmp_path / "sem.db")
    meta = _meta()
    metrics = {"rows": MetricRef(id="rows", name="行数", source="upload", expr="COUNT(*)", format="integer")}
    store.add_custom_metric(
        {
            "metric_id": "custom_net",
            "owner_id": "owner-a",
            "dataset_id": meta.id,
            "name": "净 GMV",
            "source": "upload",
            "formula": _formula(),
            "format": "currency",
            "default_chart": "kpi",
            "caveats": [],
            "synonyms": ["净GMV"],
        }
    )
    store.add_term("owner-a", meta.id, "净GMV", "实付减退款", "custom_net")
    merged_a, metrics_a = merge_semantics(store, "owner-a", meta, metrics)
    merged_b, metrics_b = merge_semantics(store, "owner-b", meta, metrics)
    assert "custom_net" in metrics_a and merged_a.glossary[0]["term"] == "净GMV"
    assert "custom_net" not in metrics_b and merged_b.glossary == []
    spec = QuerySpec(dataset_id=meta.id, source="upload", intent="kpi", metrics=["custom_net"])
    resolved = resolve_spec(spec, merged_a, metrics_a)
    compiled = compile_spec(resolved, merged_a, metrics_a)
    assert 'SUM("实付金额")' in compiled.sql
    store.close()


def test_examples_require_approval_and_are_scoped(tmp_path):
    store = Store(tmp_path / "examples.db")
    spec = {
        "dataset_id": "online_retail_ii",
        "source": "order_items",
        "intent": "kpi",
        "metrics": ["gmv"],
        "chart": "kpi",
    }
    store.add_example_candidate("owner-a", "online_retail_ii", "turn-1", "近12个月GMV趋势", spec)
    metrics = REGISTRY.metrics("online_retail_ii") if REGISTRY.get("online_retail_ii").ready else {}
    if metrics:
        assert retrieve_examples(store, "owner-a", "online_retail_ii", "近12个月GMV趋势", metrics=metrics) == []
        example = store.list_examples("owner-a", "online_retail_ii", "pending")[0]
        store.set_example_status(example["example_id"], "owner-a", "approved")
        found = retrieve_examples(store, "owner-a", "online_retail_ii", "近12个月GMV趋势", metrics=metrics)
        assert found and found[0]["question"] == "近12个月GMV趋势"
        assert retrieve_examples(store, "owner-b", "online_retail_ii", "近12个月GMV趋势", metrics=metrics) == []
    assert score("近12个月GMV趋势", "近12个月GMV趋势") > 0.9

    # A custom scorer is the seam a future hybrid/embedding retriever can use.
    store.add_example_candidate("owner-a", "online_retail_ii", "turn-2", "另一个问题", spec)
    custom = store.list_examples("owner-a", "online_retail_ii", "pending")
    if custom:
        store.set_example_status(custom[0]["example_id"], "owner-a", "approved")
        found_custom = retrieve_examples(
            store,
            "owner-a",
            "online_retail_ii",
            "完全无关",
            metrics=metrics,
            scorer=lambda _q, _c, _t: 1.0,
        )
        assert found_custom
    store.close()


def test_runtime_retrieval_scorer_is_configurable():
    original = SETTINGS.retrieval_scorer
    try:
        object.__setattr__(SETTINGS, "retrieval_scorer", "backend.examples:score")
        assert resolve_retrieval_scorer() is score
        object.__setattr__(SETTINGS, "retrieval_scorer", "not-a-module")
        assert resolve_retrieval_scorer() is None
    finally:
        object.__setattr__(SETTINGS, "retrieval_scorer", original)


def test_planner_notes_require_approval_and_are_scoped(tmp_path):
    store = Store(tmp_path / "notes.db")
    spec = {
        "dataset_id": "online_retail_ii",
        "source": "order_items",
        "intent": "trend",
        "metrics": ["gmv"],
    }
    note = store.add_planner_note(
        "owner-a",
        "online_retail_ii",
        "turn-note-1",
        "近12个月GMV趋势",
        reason="repaired",
        spec=spec,
        error_code="REPAIRED",
        error_message="修正了时间范围",
    )
    assert note["status"] == "pending"
    assert note["spec_role"] == "repaired_spec"
    assert retrieve_planner_notes(store, "owner-a", "online_retail_ii", "近12个月GMV趋势") == []
    store.set_planner_note_status(note["note_id"], "owner-a", "approved")
    found = retrieve_planner_notes(store, "owner-a", "online_retail_ii", "近12个月GMV趋势")
    assert found and found[0]["error_code"] == "REPAIRED"
    assert found[0]["spec_role"] == "repaired_spec"
    assert found[0]["spec"]["metrics"] == ["gmv"]
    assert retrieve_planner_notes(store, "owner-b", "online_retail_ii", "近12个月GMV趋势") == []
    assert retrieve_planner_notes(store, "owner-a", "other_dataset", "近12个月GMV趋势") == []

    bad = store.add_planner_note(
        "owner-a",
        "online_retail_ii",
        "turn-note-bad",
        "近12个月GMV趋势",
        reason="feedback_down",
        spec={"intent": "kpi", "metrics": ["wrong_metric"]},
        error_message="用户觉得口径不对",
    )
    assert bad["spec_role"] == "bad_example"
    store.set_planner_note_status(bad["note_id"], "owner-a", "approved")
    bad_found = retrieve_planner_notes(
        store,
        "owner-a",
        "online_retail_ii",
        "近12个月GMV趋势",
        limit=3,
    )
    bad_item = next(item for item in bad_found if item["spec_role"] == "bad_example")
    assert bad_item["spec"] is None
    assert bad_item["error_message"] == "用户觉得口径不对"
    store.close()


def test_clarification_turn_has_no_chart_and_persists():
    meta = REGISTRY.get("online_retail_ii")
    if not meta.ready:
        pytest.skip("dataset not prepared")

    class ClarifyLLM:
        name = "fake"

        def plan_spec(self, *args, **kwargs):
            return LLMResult(
                {
                    "clarification": {
                        "question": "请选择口径",
                        "options": [
                            {
                                "label": "GMV 趋势",
                                "description": "按 GMV",
                                "spec": {
                                    "intent": "trend",
                                    "source": "order_items",
                                    "metrics": ["gmv"],
                                    "time": {"relative": "近12个月", "grain": "month"},
                                    "chart": "line",
                                },
                            },
                            {
                                "label": "订单趋势",
                                "description": "按订单数",
                                "spec": {
                                    "intent": "trend",
                                    "source": "order_items",
                                    "metrics": ["orders"],
                                    "time": {"relative": "近12个月", "grain": "month"},
                                    "chart": "line",
                                },
                            },
                        ],
                    }
                },
                model="fake",
            )

    duck = DuckSession(REGISTRY.template_path(meta.id), read_only=True)
    from backend.store import STORE

    session_id = STORE.add_session(meta.id, meta.name, "builtin")
    try:
        ctx = TurnContext(
            session_id=session_id,
            meta=meta,
            metrics=REGISTRY.metrics(meta.id),
            duck=duck,
            store=STORE,
            llm=ClarifyLLM(),
            mode="fake",
        )
        events = list(run_turn(ctx, "最近业务怎么样"))
        assert [event["event"] for event in events][-2:] == ["clarify", "done"]
        assert events[-1]["data"]["status"] == "needs_clarification"
        assert "chart" not in [event["event"] for event in events]
        turn = STORE.get_turn(events[-1]["data"]["turn_id"])
        assert turn is not None and turn["status"] == "needs_clarification"
        assert turn["clarification"]["options"][0]["label"] == "GMV 趋势"
    finally:
        duck.close()


def test_api_inspection_lifecycle():
    import time

    if not REGISTRY.get("online_retail_ii").ready:
        pytest.skip("dataset not prepared")
    client = TestClient(app)
    session = client.post("/api/sessions", json={"dataset_id": "online_retail_ii"}).json()
    assert session["session_id"]
    payload = client.get("/api/datasets/online_retail_ii/inspection").json()
    for _ in range(40):
        if payload.get("status") in {"ok", "error"}:
            break
        time.sleep(0.1)
        payload = client.get("/api/datasets/online_retail_ii/inspection").json()
    assert payload["status"] == "ok"
    refreshed = client.post("/api/datasets/online_retail_ii/inspection/refresh").json()
    assert refreshed["status"] in {"pending", "running", "ok"}


def test_inspection_is_model_free_and_actionable():
    meta = REGISTRY.get("online_retail_ii")
    if not meta.ready:
        pytest.skip("dataset not prepared")
    findings = inspect_dataset(meta, REGISTRY.metrics(meta.id), REGISTRY.template_path(meta.id))
    assert findings
    assert {item["kind"] for item in findings} & {"trend_drop", "missing", "concentration"}
    assert all(item["action"]["type"] in {"run_spec", "show_profile"} for item in findings)
    assert len(findings) <= 3


def test_v7_turns_table_migrates_without_losing_rows(tmp_path):
    import sqlite3

    path = tmp_path / "old.sqlite3"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT);
        INSERT INTO schema_version VALUES (7, '2026-12-12');
        CREATE TABLE turns (
            turn_id TEXT PRIMARY KEY, session_id TEXT, question TEXT, spec TEXT,
            sql TEXT, chart TEXT, insight TEXT, result TEXT, steps TEXT,
            status TEXT CHECK (status IN ('running','ok','error','empty','interrupted')),
            error TEXT, repairs INTEGER DEFAULT 0, tokens_in INTEGER DEFAULT 0,
            tokens_out INTEGER DEFAULT 0, latency_ms INTEGER DEFAULT 0,
            mode TEXT, feedback TEXT, created_at TEXT
        );
        INSERT INTO turns (turn_id, session_id, question, status, mode, created_at)
        VALUES ('old-turn', 'old-session', '旧问题', 'ok', 'mock', '2026-12-12T00:00:00+00:00');
        """
    )
    con.commit()
    con.close()
    store = Store(path)
    row = store.get_turn("old-turn")
    assert row is not None
    assert row["question"] == "旧问题"
    assert row["status"] == "ok"
    assert row["clarification"] is None
    assert store.execute("SELECT MAX(version) AS v FROM schema_version")[0]["v"] == 12
    assert (tmp_path / "old.sqlite3.pre-v8.bak").exists()
    assert (tmp_path / "old.sqlite3.pre-v9.bak").exists()
    assert (tmp_path / "old.sqlite3.pre-v10.bak").exists()
    assert (tmp_path / "old.sqlite3.pre-v11.bak").exists()
    assert (tmp_path / "old.sqlite3.pre-v12.bak").exists()
    store.close()


def test_api_clarification_event_and_turn_detail(monkeypatch):
    meta = REGISTRY.get("online_retail_ii")
    if not meta.ready:
        pytest.skip("dataset not prepared")

    class ClarifyLLM:
        name = "fake"

        def plan_spec(self, *args, **kwargs):
            return LLMResult(
                {
                    "clarification": {
                        "question": "请选择口径",
                        "options": [
                            {
                                "label": "GMV 趋势",
                                "description": "按 GMV",
                                "spec": {
                                    "intent": "trend",
                                    "source": "order_items",
                                    "metrics": ["gmv"],
                                    "time": {"relative": "近12个月", "grain": "month"},
                                    "chart": "line",
                                },
                            },
                            {
                                "label": "订单趋势",
                                "description": "按订单数",
                                "spec": {
                                    "intent": "trend",
                                    "source": "order_items",
                                    "metrics": ["orders"],
                                    "time": {"relative": "近12个月", "grain": "month"},
                                    "chart": "line",
                                },
                            },
                        ],
                    }
                },
                model="fake",
            )

    state = api_module.get_state()
    previous = state.llm
    state.llm = ClarifyLLM()
    client = TestClient(app)
    try:
        session = client.post("/api/sessions", json={"dataset_id": meta.id}).json()
        events: dict[str, list] = {}
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": session["session_id"], "question": "最近业务怎么样"},
        ) as stream:
            name = None
            for line in stream.iter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: ") and name:
                    events.setdefault(name, []).append(json.loads(line[6:]))
        assert "clarify" in events
        assert events["done"][0]["status"] == "needs_clarification"
        detail = client.get(f"/api/turns/{events['done'][0]['turn_id']}").json()
        assert detail["status"] == "needs_clarification"
        assert detail["clarification"]["options"][0]["label"] == "GMV 趋势"
    finally:
        state.llm = previous


def test_api_custom_metric_and_example_candidate(monkeypatch):
    # The API is exercised with the offline mock model; no API key is needed.
    # Do not enter the lifespan here: tests share the module-level executors.
    client = TestClient(app)
    if True:
        response = client.post(
            "/api/uploads",
            files={
                "file": (
                    "gl.csv",
                    io.BytesIO("日期,实付金额,退款\n2026-01-01,100,10\n2026-01-02,200,20\n".encode()),
                    "text/csv",
                )
            },
        )
        assert response.status_code == 200
        dataset_id = response.json()["upload_id"]
        created = client.post(
            f"/api/datasets/{dataset_id}/custom-metrics",
            json={
                "name": "净 GMV",
                "formula": _formula(),
                "format": "currency",
                "default_chart": "kpi",
            },
        )
        assert created.status_code == 200, created.text
        metric_id = created.json()["metric_id"]
        session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
        assert metric_id in {item["id"] for item in session["dataset"]["metrics"]}
        spec = {
            "intent": "kpi",
            "source": "upload",
            "metrics": [metric_id],
            "chart": "kpi",
        }
        events: dict[str, list] = {}
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"session_id": session["session_id"], "question": "净GMV合计", "spec": spec},
        ) as stream:
            name = None
            for line in stream.iter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: ") and name:
                    events.setdefault(name, []).append(json.loads(line[6:]))
        assert "chart" in events
        assert events["chart"][0]["rows"] == [[270.0]]
        turn_id = events["done"][0]["turn_id"]
        fb = client.post(f"/api/turns/{turn_id}/feedback", json={"value": "up"})
        assert fb.status_code == 200
        assert fb.json()["example_status"] == "pending"
        examples = client.get("/api/examples", params={"dataset_id": dataset_id}).json()
        pending = [item for item in examples["examples"] if item["status"] == "pending"]
        assert pending and pending[0]["turn_id"] == turn_id
        approved = client.post(f"/api/examples/{pending[0]['example_id']}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"

        down = client.post(
            f"/api/turns/{turn_id}/feedback",
            json={"value": "down", "note": "口径不对，应该是净额"},
        )
        assert down.status_code == 200
        assert down.json()["note_status"] == "pending"
        notes = client.get("/api/planner-notes", params={"dataset_id": dataset_id}).json()
        pending_notes = [item for item in notes["notes"] if item["status"] == "pending"]
        assert pending_notes
        assert pending_notes[0]["spec_role"] == "bad_example"
        assert pending_notes[0]["note"] == "口径不对，应该是净额"
        edited = client.patch(
            f"/api/planner-notes/{pending_notes[0]['note_id']}",
            json={"note": "审核人补充：应使用净额口径"},
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["note"] == "审核人补充：应使用净额口径"
        note_approved = client.post(
            f"/api/planner-notes/{pending_notes[0]['note_id']}/approve"
        )
        assert note_approved.status_code == 200, note_approved.text
        assert note_approved.json()["status"] == "approved"
