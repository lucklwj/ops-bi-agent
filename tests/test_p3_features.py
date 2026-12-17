"""P3 tests: data updates, full-result export and analysis primitives."""

from __future__ import annotations

import csv
import io
import json
import time
import uuid
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend import report as report_module
from backend import uploads as uploads_module
from backend.agent import TurnContext, run_turn
from backend.analysis_summary import summarize
from backend.app import app
from backend.compile import compile_spec
from backend.config import SETTINGS
from backend.llm import LLMResult, MockLLM, insight_payload
from backend.metadata import describe_meta
from backend.models import DatasetMeta, Insight, InsightFact, QuerySpec, ReportSynthesis, ResultSet
from backend.prompt_loader import load_prompt
from backend.store import STORE
from backend.uploads import UPLOAD_ROOT, load_upload, register_local_uploads, save_upload
from backend.duck import DuckSession
from backend.validate import strip_ungrounded, strip_ungrounded_report, summary_candidates
from backend.value_link import build_value_clarification


def _single(client: TestClient, text: str, name: str = "data.csv") -> str:
    payload = text.encode()
    response = client.post("/api/uploads", files={"file": (name, io.BytesIO(payload), "text/csv")})
    assert response.status_code == 200, response.text
    return response.json()["upload_id"]


def _project(client: TestClient, files: list[tuple[str, bytes]]) -> str:
    created = client.post(
        "/api/upload-projects",
        json={
            "name": "更新项目",
            "files": [{"filename": name, "size": len(payload)} for name, payload in files],
        },
    ).json()
    project_id = created["project_id"]
    for target, (name, payload) in zip(created["files"], files):
        uploaded = client.post(
            target["upload_url"],
            files={"file": (name, io.BytesIO(payload), "text/csv")},
        )
        assert uploaded.status_code == 200, uploaded.text
    client.post(f"/api/upload-projects/{project_id}/complete")
    for _ in range(100):
        current = client.get(f"/api/upload-projects/{project_id}").json()
        if current["status"] in {"ok", "error"}:
            break
        time.sleep(0.03)
    assert current["status"] == "ok", current
    return project_id


def _update(
    client: TestClient,
    dataset_id: str,
    filename: str,
    payload: bytes,
    *,
    target: str,
    mode: str = "overwrite",
    keys: list[str] | None = None,
) -> dict:
    created = client.post(
        f"/api/datasets/{dataset_id}/updates",
        json={
            "files": [
                {
                    "filename": filename,
                    "size": len(payload),
                    "target_table": target,
                    "mode": mode,
                    "key_columns": keys or [],
                }
            ]
        },
    )
    assert created.status_code == 200, created.text
    update = created.json()
    target_file = update["files"][0]
    uploaded = client.post(
        target_file["upload_url"],
        files={"file": (filename, io.BytesIO(payload), "text/csv")},
    )
    assert uploaded.status_code == 200, uploaded.text
    completed = client.post(
        f"/api/datasets/{dataset_id}/updates/{update['update_id']}/complete"
    )
    assert completed.status_code == 202, completed.text
    for _ in range(120):
        current = client.get(
            f"/api/datasets/{dataset_id}/updates/{update['update_id']}"
        ).json()
        if current["status"] in {"ok", "error"}:
            return current
        time.sleep(0.03)
    raise AssertionError("update did not finish")


def _chat(client: TestClient, session_id: str, spec: dict, question: str = "分析") -> dict:
    events: dict[str, list] = {}
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={"session_id": session_id, "question": question, "spec": spec},
    ) as stream:
        name = None
        for line in stream.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                events.setdefault(name, []).append(json.loads(line[6:]))
    return events


def test_single_dataset_update_preserves_semantics_and_boards():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n2,20\n")
    custom = client.post(
        f"/api/datasets/{dataset_id}/custom-metrics",
        json={
            "name": "金额",
            "formula": {"agg": "sum", "field": "amount"},
            "format": "number",
        },
    )
    assert custom.status_code == 200, custom.text
    term = client.post(
        f"/api/datasets/{dataset_id}/terms",
        json={"term": "收入", "definition": "金额", "metric_id": "sum_amount"},
    )
    assert term.status_code == 200, term.text
    card_id = STORE.add_card(
        {
            "title": "收入卡",
            "dataset_id": dataset_id,
            "dataset_name": "data.csv",
            "spec": {"intent": "kpi", "source": "upload", "metrics": ["sum_amount"]},
            "sql": "SELECT 1",
            "chart": {"type": "kpi"},
            "insight": {},
            "result": {},
        },
        "local",
    )
    try:
        updated = _update(
            client,
            dataset_id,
            "data_w2.csv",
            b"id,amount\n1,15\n3,30\n",
            target="upload",
            mode="upsert",
            keys=["id"],
        )
        assert updated["status"] == "ok", updated
        assert updated["data_version"] == 2
        assert len(STORE.list_custom_metrics("local", dataset_id)) == 1
        assert len(STORE.list_terms("local", dataset_id)) == 1
        assert STORE.get_card(card_id, "local") is not None
        loaded = load_upload(dataset_id, "local")
        assert loaded is not None
        duck = DuckSession(loaded["duck_path"])
        try:
            rows = duck.query('SELECT "id", "amount" FROM upload ORDER BY "id"').rows
        finally:
            duck.close()
        assert rows == [[1.0, 15.0], [2.0, 20.0], [3.0, 30.0]]
    finally:
        STORE.delete_card(card_id, "local")


def test_update_clears_last_spec_and_analysis_context():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")
    session_id = STORE.add_session(dataset_id, "data.csv", "upload", "local")
    STORE.update_session_spec(
        session_id,
        json.dumps({"dataset_id": dataset_id, "source": "upload", "intent": "kpi", "metrics": ["sum_amount"]}),
    )
    STORE.update_session_context(session_id, json.dumps({"goal": "旧口径"}))
    try:
        updated = _update(client, dataset_id, "data_w2.csv", b"id,amount\n1,20\n", target="upload")
        assert updated["status"] == "ok", updated
        row = STORE.get_session(session_id, "local")
        assert row["last_spec"] is None
        assert row["analysis_context"] is None
    finally:
        STORE.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


def test_project_update_preserves_relationship_and_configuration():
    client = TestClient(app)
    project_id = _project(
        client,
        [
            ("orders.csv", b"order_id,customer_id,amount\n1,10,100\n2,20,200\n"),
            ("customers.csv", b"customer_id,name\n10,Alice\n20,Bob\n"),
        ],
    )
    relation = {
        "primary_table": "orders",
        "relations": [
            {
                "right_table": "customers",
                "left_column": "customer_id",
                "right_column": "customer_id",
                "join_type": "left",
            }
        ],
    }
    assert client.post(f"/api/upload-projects/{project_id}/relations", json=relation).status_code == 200
    updated = _update(
        client,
        project_id,
        "orders_w2.csv",
        b"order_id,customer_id,amount\n3,10,300\n4,20,400\n",
        target="orders",
        mode="overwrite",
    )
    assert updated["status"] == "ok", updated
    assert len(STORE.list_upload_relations(project_id, "local")) == 1
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    assert session["dataset"]["rows"] == 2
    words = client.get(f"/api/datasets/{project_id}/update-targets").json()
    assert {item["table"] for item in words["targets"]} == {"orders", "customers"}


def test_dataset_update_rejects_schema_mismatch():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")
    failed = _update(
        client,
        dataset_id,
        "bad.csv",
        b"id,other\n1,10\n",
        target="upload",
    )
    assert failed["status"] == "error"
    error_text = failed["error"] or ""
    assert "缺少列" in error_text and "other" in error_text
    assert "多出列" in error_text and "amount" in error_text
    assert "多表项目" in error_text
    loaded = load_upload(dataset_id, "local")
    duck = DuckSession(loaded["duck_path"])
    try:
        assert duck.query('SELECT count(*) AS n FROM upload').rows == [[1]]
    finally:
        duck.close()


def test_turn_export_returns_all_rows_csv_and_xlsx():
    client = TestClient(app)
    body = "id,amount\n" + "\n".join(f"{index},{index % 10}" for index in range(600)) + "\n"
    dataset_id = _single(client, body, "big.csv")
    session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
    spec = {
        "intent": "detail",
        "source": "upload",
        "metrics": ["rows"],
        "dimensions": ["id"],
        "limit": 500,
        "chart": "table",
    }
    events = _chat(client, session["session_id"], spec, "完整明细")
    turn_id = events["done"][0]["turn_id"]
    csv_response = client.get(f"/api/turns/{turn_id}/export?format=csv")
    assert csv_response.status_code == 200, csv_response.text
    parsed = list(csv.reader(io.StringIO(csv_response.content.decode("utf-8-sig"))))
    assert len(parsed) == 601
    assert parsed[-1][0] == "599.0"
    xlsx_response = client.get(f"/api/turns/{turn_id}/export?format=xlsx")
    assert xlsx_response.status_code == 200
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(xlsx_response.content))
    assert workbook.active.max_row == 601
    workbook.close()


def test_export_blocks_formula_injection_and_owner():
    client = TestClient(app)
    dataset_id = _single(client, "id,name\n1,=HYPERLINK(\"x\")\n")
    session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
    spec = {
        "intent": "detail",
        "source": "upload",
        "metrics": ["rows"],
        "dimensions": ["name"],
        "limit": 10,
        "chart": "table",
    }
    events = _chat(client, session["session_id"], spec, "名单")
    turn_id = events["done"][0]["turn_id"]
    response = client.get(f"/api/turns/{turn_id}/export?format=csv")
    assert response.status_code == 200
    parsed = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert parsed[1][0].startswith("'=")


def test_primitives_compile_and_summarize():
    client = TestClient(app)
    events = (
        "user_id,event_time,event,amount,channel\n"
        "1,2026-01-01,visit,0,a\n"
        "1,2026-01-02,cart,0,a\n"
        "1,2026-01-03,pay,10,a\n"
        "2,2026-01-01,visit,0,b\n"
        "2,2026-01-02,cart,0,b\n"
        "3,2026-01-01,visit,0,a\n"
        "1,2026-02-03,pay,20,a\n"
        "2,2026-02-04,pay,5,b\n"
    )
    dataset_id = _single(client, events, "events.csv")
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]

    funnel = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="funnel",
        metrics=[],
        analysis={
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["visit", "cart", "pay"],
        },
        limit=20,
    )
    compiled = compile_spec(funnel, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert result.columns[:3] == ["step_order", "step", "entities"]
    assert result.rows[-1][2] == 2

    cohort = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="cohort",
        metrics=[],
        analysis={
            "kind": "cohort",
            "entity_field": "user_id",
            "time_field": "event_time",
            "cohort_periods": 2,
        },
        limit=20,
    )
    compiled_cohort = compile_spec(cohort, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result_cohort = duck.query(compiled_cohort.sql)
    finally:
        duck.close()
    assert result_cohort.columns == ["cohort", "cohort_size", "retention_1", "retention_2"]
    assert result_cohort.rows[0][1] == 3
    assert result_cohort.rows[0][2] == 2 / 3

    pareto = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="pareto",
        metrics=["sum_amount"],
        dimensions=["channel"],
        limit=10,
    )
    compiled_pareto = compile_spec(pareto, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result_pareto = duck.query(compiled_pareto.sql)
    finally:
        duck.close()
    assert result_pareto.columns == ["dimension", "metric", "cumulative_share", "total_items"]

    period = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="period_compare",
        metrics=["sum_amount"],
        time={"range": {"start": "2026-01-01", "end": "2026-01-31"}},
        limit=10,
    )
    compiled_period = compile_spec(period, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result_period = duck.query(compiled_period.sql)
    finally:
        duck.close()
    assert result_period.columns == ["current", "previous", "qoq", "last_year", "yoy"]


def test_refresh_all_cards_uses_latest_dataset():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")
    card_id = STORE.add_card(
        {
            "title": "金额",
            "dataset_id": dataset_id,
            "dataset_name": "data.csv",
            "spec": {
                "dataset_id": dataset_id,
                "intent": "kpi",
                "source": "upload",
                "metrics": ["sum_amount"],
            },
            "sql": "SELECT 1",
            "chart": {"type": "kpi"},
            "insight": {},
            "result": {},
        },
        "local",
    )
    try:
        _update(client, dataset_id, "data_w2.csv", b"id,amount\n1,25\n", target="upload")
        response = client.post("/api/boards/refresh-all", json={"card_ids": [card_id]})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["failures"] == []
        assert payload["cards"][0]["card_id"] == card_id
        assert payload["cards"][0]["rows"][0][0] == 25.0
    finally:
        STORE.delete_card(card_id, "local")


def test_analysis_summary_and_report_grounding():
    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount,channel\n"
        "1,2026-01-01,visit,0,a\n1,2026-01-02,cart,0,a\n1,2026-01-03,pay,10,a\n"
        "2,2026-01-01,visit,0,b\n",
    )
    session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
    spec = {
        "intent": "funnel",
        "source": "upload",
        "metrics": [],
        "analysis": {
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["visit", "cart", "pay"],
        },
        "limit": 20,
        "title": "转化漏斗",
    }
    events = _chat(client, session["session_id"], spec, "漏斗")
    chart = events["chart"][0]
    assert chart["chart"]["type"] == "funnel"
    assert chart["chart"]["analysis_kind"] == "funnel"
    summary = chart["chart"]["model_summary"]
    assert summary["total_conversion"] == 0.5
    assert summary["biggest_drop_step"] == "visit→cart"
    card = {
        "card_id": "card_funnel",
        "title": "转化漏斗",
        "dataset_id": dataset_id,
        "dataset_name": "events.csv",
        "chart": chart["chart"],
        "result": {"columns": chart["columns"], "rows": chart["rows"]},
        "insight": {},
    }
    overview = report_module._extract_overview_metrics([card])
    assert overview
    assert "总转化" in overview[0][1]
    html = report_module.render_card_brief_html(card)
    assert "漏斗" in html or "转化" in html
    from backend.llm import report_payload
    from backend.models import ReportDiagnosis

    payload = report_payload([card], "周报", include_rows=True)
    assert payload["cards"][0]["analysis_kind"] == "funnel"
    assert payload["cards"][0]["model_summary"]["kind"] == "funnel"
    synthesis = ReportSynthesis(
        overview_lead="",
        overview_summary="",
        overall_judgement="",
        card_narratives=[],
        diagnoses=[ReportDiagnosis(title="转化瓶颈", detail="总转化 50.0%，最大流失为访问到加购。")],
        warnings=[],
        recommendations={"short_term": [], "mid_term": [], "long_term": []},
    )
    cleaned = strip_ungrounded_report(synthesis, [card])
    assert cleaned.diagnoses and "总转化 50.0%" in cleaned.diagnoses[0].detail
    fabricated = ReportSynthesis(
        overview_lead="",
        overview_summary="",
        overall_judgement="",
        card_narratives=[],
        diagnoses=[ReportDiagnosis(title="虚构", detail="总转化 987.6%。")],
        warnings=[],
        recommendations={"short_term": [], "mid_term": [], "long_term": []},
    )
    cleaned = strip_ungrounded_report(fabricated, [card])
    assert all("987.6" not in item.detail for item in cleaned.diagnoses)


def test_planner_prompt_and_mock_primitive_rules():
    prompt = load_prompt("planner")
    assert "period_compare" in prompt
    assert "funnel" in prompt
    assert "CR80" in prompt
    assert "retained_m1" not in prompt
    assert "context_policy" in prompt
    assert "model_summary" in load_prompt("insight")
    assert "top1_dimension" in load_prompt("insight")

    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount,channel\n"
        "1,2026-01-01,visit,0,a\n1,2026-01-02,cart,0,a\n1,2026-01-03,pay,10,a\n"
        "2,2026-01-01,visit,0,b\n2,2026-01-02,cart,0,b\n",
    )
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]
    llm = MockLLM()
    funnel = llm.plan_spec(meta, metrics, "看漏斗转化").data["spec"]
    assert funnel["intent"] == "funnel"
    assert len(funnel["analysis"]["steps"]) >= 2
    pareto = llm.plan_spec(meta, metrics, "按channel的amount帕累托").data["spec"]
    assert pareto["intent"] == "pareto"
    assert pareto["dimensions"] == ["channel"]
    period = llm.plan_spec(meta, metrics, "近1个月按channel的amount同环比").data["spec"]
    assert period["intent"] == "period_compare"
    cohort = llm.plan_spec(meta, metrics, "用户留存").data["spec"]
    assert cohort["intent"] == "cohort"
    assert cohort["analysis"]["entity_field"] == "user_id"

    trend = llm.plan_spec(meta, metrics, "近12个月amount趋势及环比下跌").data["spec"]
    assert trend["intent"] == "trend"
    absolute = llm.plan_spec(meta, metrics, "2011-04 amount环比怎么样").data["spec"]
    assert absolute["intent"] != "period_compare"
    dimensioned = llm.plan_spec(meta, metrics, "按channel的amount环比下降").data["spec"]
    assert dimensioned["intent"] == "breakdown"


def test_period_compare_includes_dropped_dimension_and_zero_current():
    client = TestClient(app)
    dataset_id = _single(
        client,
        "date,category,amount\n2026-01-10,A,10\n2026-02-05,B,20\n",
    )
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]

    dimensioned = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="period_compare",
        metrics=["sum_amount"],
        dimensions=["category"],
        time={"range": {"start": "2026-02-01", "end": "2026-02-28"}},
        limit=20,
    )
    compiled = compile_spec(dimensioned, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    by_dimension = {row[0]: row for row in result.rows}
    assert "A" in by_dimension
    assert by_dimension["A"][1] == 0
    assert by_dimension["A"][2] == 10
    assert by_dimension["A"][3] == -1
    summary = summarize("period_compare", result.columns, result.rows)
    assert summary["top1_dimension"] == result.rows[0][0]

    no_dimension = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="period_compare",
        metrics=["sum_amount"],
        dimensions=[],
        time={"range": {"start": "2026-03-01", "end": "2026-03-31"}},
        limit=20,
    )
    compiled = compile_spec(no_dimension, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert result.rows == [[0.0, 20.0, -1.0, 0.0, None]]


def test_describe_meta_selects_relevant_large_schema_fields_and_terms():
    columns = [
        {
            "name": "country",
            "label": "国家",
            "type": "VARCHAR",
            "synonyms": ["各国"],
            "distinct": 2,
            "samples": ["A", "B"],
        },
        {"name": "invoice_ts", "label": "下单时间", "type": "TIMESTAMP"},
        {
            "name": "event_name",
            "label": "事件",
            "type": "VARCHAR",
            "distinct": 5,
            "samples": ["visit", "cart", "pay", "cancel", "refund"],
        },
    ]
    columns.extend(
        {
            "name": f"extra_{index}",
            "label": f"附加字段{index}",
            "type": "VARCHAR",
        }
        for index in range(50)
    )
    glossary = [
        *(
            {"term": f"销售额口径{index}", "definition": "所有正向商品行金额"}
            for index in range(13)
        ),
        {"term": "无关术语", "definition": "不相关"},
    ]
    meta = DatasetMeta(
        id="wide_meta",
        name="wide.csv",
        table="upload",
        columns=columns,
        time_field="invoice_ts",
        glossary=glossary,
        ready=True,
    )
    text = describe_meta(
        meta,
        {},
        replace(SETTINGS, data_egress="relaxed"),
        question="各国销售额",
    )
    assert "country" in text
    assert "invoice_ts" in text
    assert "event_name" in text
    assert "extra_49" not in text
    assert "销售额" in text
    assert "无关术语" not in text


def test_upload_profile_keeps_ten_low_cardinality_samples():
    client = TestClient(app)
    rows = ["category,amount"] + [f"c{index},{index}" for index in range(12)]
    dataset_id = _single(client, "\n".join(rows) + "\n", "samples.csv")
    loaded = load_upload(dataset_id, "local")
    column = next(item for item in loaded["meta"].columns if item["name"] == "category")
    assert len(column["samples"]) == 10


def test_period_compare_resolves_relative_time():
    client = TestClient(app)
    dataset_id = _single(client, "date,category,amount\n2026-01-10,A,10\n2026-02-05,B,20\n")
    loaded = load_upload(dataset_id, "local")
    spec = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="period_compare",
        metrics=["sum_amount"],
        time={"relative": "近1个月", "grain": "month"},
        limit=20,
    )
    compiled = compile_spec(spec, loaded["meta"], loaded["metrics"])
    assert "current" in compiled.columns
    assert "BETWEEN DATE" in compiled.sql


def test_pareto_total_items_survives_limit_and_summary():
    client = TestClient(app)
    rows = ["category,amount"]
    for index in range(25):
        rows.append(f"c{index},{16 if index < 5 else 1}")
    dataset_id = _single(client, "\n".join(rows) + "\n", "pareto.csv")
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]
    spec = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="pareto",
        metrics=["sum_amount"],
        dimensions=["category"],
        limit=5,
    )
    compiled = compile_spec(spec, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert result.columns[-1] == "total_items"
    assert result.rows[0][-1] == 25
    summary = summarize("pareto", result.columns, result.rows)
    assert summary["item_count"] == 25
    assert summary["returned_items"] == 5
    assert summary["cr80_item_count"] == 5
    assert summary["cr80_item_share"] == 0.2
    assert summary["cr80_value_share"] == 0.8
    assert summary["top1_dimension"] == result.rows[0][0]
    card = {
        "card_id": "card_pareto",
        "title": "帕累托",
        "dataset_id": dataset_id,
        "dataset_name": "pareto.csv",
        "chart": {
            "type": "pareto",
            "x": "dimension",
            "y": ["metric"],
            "labels": {"dimension": "对象", "metric": "金额", "cumulative_share": "累计占比", "total_items": "全量对象数"},
            "number_format": {"metric": "number", "cumulative_share": "percent", "total_items": "integer"},
            "analysis_kind": "pareto",
            "model_summary": summary,
        },
        "result": {"columns": result.columns, "rows": result.rows},
    }
    overview = report_module._extract_overview_metrics([card])
    assert "前 20.0%" in overview[0][1]
    rendered = report_module._render_table(
        result.columns,
        result.rows,
        card["chart"]["labels"],
        card["chart"]["number_format"],
        analysis_kind="pareto",
        model_summary=summary,
    )
    assert "前 20.0%" in rendered


def test_pareto_null_metric_sorts_last():
    client = TestClient(app)
    dataset_id = _single(client, "category,amount\nA,10\nC,\nB,20\n")
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]
    spec = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="pareto",
        metrics=["sum_amount"],
        dimensions=["category"],
        limit=20,
    )
    compiled = compile_spec(spec, meta, metrics)
    duck = DuckSession(loaded["duck_path"])
    try:
        result = duck.query(compiled.sql)
    finally:
        duck.close()
    assert result.rows[-1][0] == "C"
    assert result.rows[-1][1] is None


def test_datasets_list_includes_ready_and_legacy_uploads():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")
    ids = {item["id"] for item in client.get("/api/datasets").json()["datasets"]}
    assert dataset_id in ids
    legacy = save_upload("legacy.csv", b"id,amount\n2,20\n", owner_id="local")
    legacy_id = str(legacy["upload_id"])
    # Listing is DB-indexed; legacy folders are backfilled by the explicit
    # reconciliation step, never by scanning the data directory per request.
    assert legacy_id not in {
        item["id"] for item in client.get("/api/datasets").json()["datasets"]
    }
    assert register_local_uploads("local") >= 1
    ids = {item["id"] for item in client.get("/api/datasets").json()["datasets"]}
    assert legacy_id in ids


def test_single_update_preserves_object_key_and_removes_raw():
    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")
    STORE.update_upload(dataset_id, object_key="original-key")
    raw_path = UPLOAD_ROOT / dataset_id / "raw.csv"
    assert raw_path.exists()
    result = _update(client, dataset_id, "data_w2.csv", b"id,amount\n1,20\n", target="upload")
    assert result["status"] == "ok"
    assert STORE.get_upload(dataset_id, "local")["object_key"] == "original-key"
    assert not raw_path.exists()


def test_dataset_list_does_not_restore_uncached_remote_upload(monkeypatch):
    client = TestClient(app)
    dataset_id = "up_" + uuid.uuid4().hex[:8]
    STORE.register_upload(
        dataset_id,
        "local",
        "remote.csv",
        "tos/remote.zip",
        status="ok",
        dataset_id=dataset_id,
        kind="single",
    )
    original = api_module.load_upload

    def guarded(upload_id: str, owner_id: str = "local"):
        if upload_id == dataset_id:
            raise AssertionError("dataset list must not restore a remote upload")
        return original(upload_id, owner_id)

    monkeypatch.setattr(api_module, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(api_module, "load_upload", guarded)
    response = client.get("/api/datasets")
    assert response.status_code == 200
    card = next(item for item in response.json()["datasets"] if item["id"] == dataset_id)
    assert "本地缓存已清理" in card["subtitle"]
    assert card["ready"] is True
    assert card["rows"] == 0
    STORE.execute("DELETE FROM uploads WHERE upload_id = ?", (dataset_id,))


def test_archive_can_exclude_raw_source(monkeypatch, tmp_path):
    class FakeStorage:
        def __init__(self) -> None:
            self.objects: dict[str, bytes] = {}

        def upload_file(self, local_path, key: str, *, content_type: str | None = None) -> None:
            self.objects[key] = local_path.read_bytes()

    folder = tmp_path / "up_deadbeef"
    folder.mkdir()
    (folder / "raw.csv").write_text("old raw", encoding="utf-8")
    (folder / "meta.json").write_text("{}", encoding="utf-8")
    staging = folder / "_updates" / "upd_test"
    staging.mkdir(parents=True)
    (staging / "stale.parquet").write_text("stale", encoding="utf-8")
    storage = FakeStorage()
    monkeypatch.setattr(uploads_module, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(uploads_module, "get_storage", lambda: storage)
    uploads_module._archive_upload("up_deadbeef", folder, "owner", exclude_raw=True)
    payload = storage.objects["uploads/owner/up_deadbeef.zip"]
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
    assert "meta.json" in names
    assert "raw.csv" not in names
    assert not any("_updates" in name for name in names)


def test_failed_update_removes_staging_and_keeps_old_data(monkeypatch):
    from backend import dataset_updates

    client = TestClient(app)
    dataset_id = _single(client, "id,amount\n1,10\n")

    def fail_recovery(*_args, **_kwargs):
        raise RuntimeError("simulated staging failure")

    monkeypatch.setattr(dataset_updates, "_prepare_update_recovery", fail_recovery)
    result = _update(client, dataset_id, "data_w2.csv", b"id,amount\n1,20\n", target="upload")
    assert result["status"] == "error"
    staging = UPLOAD_ROOT / dataset_id / "_updates" / result["update_id"]
    assert not staging.exists()
    loaded = load_upload(dataset_id, "local")
    assert loaded is not None
    duck = DuckSession(loaded["duck_path"])
    try:
        assert duck.query('SELECT SUM("amount") FROM upload').rows[0][0] == 10.0
    finally:
        duck.close()


def test_insight_payload_and_summary_grounding():
    meta = DatasetMeta(
        id="up_insight",
        name="insight.csv",
        table="upload",
        columns=[
            {"name": "dimension", "label": "对象", "type": "VARCHAR"},
            {"name": "metric", "label": "金额", "type": "DOUBLE"},
            {"name": "cumulative_share", "label": "累计占比", "type": "DOUBLE"},
        ],
        time_field="",
        ready=True,
    )
    spec = QuerySpec(
        dataset_id="up_insight",
        source="upload",
        intent="pareto",
        metrics=["sum_amount"],
        dimensions=["dimension"],
    )
    result = ResultSet(
        columns=["dimension", "metric", "cumulative_share", "total_items"],
        rows=[["A", 10, 0.5, 2]],
        row_count=1,
    )
    summary = {
        "kind": "pareto",
        "item_count": 2,
        "cr80_item_share": 0.5,
        "cr80_value_share": 0.8,
    }
    payload = insight_payload(
        meta,
        spec,
        [],
        result,
        [],
        include_rows=False,
        analysis_kind="pareto",
        model_summary=summary,
    )
    assert payload["analysis_kind"] == "pareto"
    assert payload["model_summary"]["cr80_item_share"] == 0.5
    assert payload["rows"] == []

    insight = Insight(
        headline="CR80 达到 80.0%",
        facts=[
            InsightFact(text="前 50.0% 对象贡献 80.0%", step_id="s1"),
            InsightFact(text="编造贡献 99.9%", step_id="s1"),
        ],
    )
    empty = ResultSet(columns=["dimension", "metric"], rows=[], row_count=0)
    stripped = strip_ungrounded(
        insight,
        empty,
        extra_candidates=summary_candidates(summary),
    )
    assert any("80.0%" in fact.text for fact in stripped.facts)
    assert all("99.9" not in fact.text for fact in stripped.facts)


def test_describe_meta_value_samples_are_gated():
    meta = DatasetMeta(
        id="up_samples",
        name="samples.csv",
        table="upload",
        columns=[
            {
                "name": "region",
                "label": "区域",
                "type": "VARCHAR",
                "distinct": 3,
                "samples": ["华东", "华北", "华南"],
            },
            {
                "name": "sku",
                "label": "SKU",
                "type": "VARCHAR",
                "distinct": 31,
                "samples": ["ZZZ"],
            },
            {
                "name": "safe_flag",
                "label": "安全枚举",
                "type": "VARCHAR",
                "distinct": 2,
                "samples": ["Y", "N"],
                "safe_for_prompt": True,
            },
        ],
        time_field="",
        ready=True,
    )
    relaxed = describe_meta(meta, {}, replace(SETTINGS, data_egress="relaxed"))
    assert "样本（实际值）：华东、华北、华南" in relaxed
    assert "样本（实际值）：ZZZ" not in relaxed
    strict = describe_meta(meta, {}, replace(SETTINGS, data_egress="strict"))
    assert "华东" not in strict
    assert "样本（实际值）：Y、N" in strict


def test_primitive_insight_uses_model_summary_and_grounds_numbers():
    class FakeDeepSeek:
        name = "deepseek"

        def __init__(self) -> None:
            self.calls: list[dict] = []

        def write_insight(self, meta, spec, metrics, result, issues, **kwargs):
            self.calls.append(kwargs)
            return LLMResult(
                {
                    "headline": "漏斗总转化率 33.3%",
                    "facts": [
                        {"text": "端到端总转化率 33.3%", "step_id": "s1"},
                        {"text": "编造数字 987.6%", "step_id": "s1"},
                    ],
                    "hypotheses": [],
                    "caveats": [],
                    "next_suggestions": ["看最大流失环节"],
                },
                model="fake",
            )

    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount\n"
        "1,2026-01-01,visit,0\n1,2026-01-02,cart,0\n1,2026-01-03,pay,10\n"
        "2,2026-01-01,visit,0\n",
    )
    loaded = load_upload(dataset_id, "local")
    meta, metrics = loaded["meta"], loaded["metrics"]
    spec = {
        "intent": "funnel",
        "source": "upload",
        "metrics": [],
        "analysis": {
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["visit", "cart", "pay"],
        },
        "limit": 20,
    }
    fake = FakeDeepSeek()
    original = SETTINGS.data_egress
    object.__setattr__(SETTINGS, "data_egress", "relaxed")
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(meta.id, meta.name, "upload"),
            meta=meta,
            metrics=metrics,
            duck=duck,
            store=STORE,
            llm=fake,
            mode="deepseek",
        )
        events = list(run_turn(context, "看漏斗转化", spec_override=spec))
    finally:
        duck.close()
        object.__setattr__(SETTINGS, "data_egress", original)
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert fake.calls
    assert fake.calls[0]["analysis_kind"] == "funnel"
    assert fake.calls[0]["model_summary"]["kind"] == "funnel"
    assert fake.calls[0]["include_rows"] is False
    assert insight["generated_by"] == "fake"
    assert any("33.3%" in fact["text"] for fact in insight["facts"])
    assert all("987.6" not in fact["text"] for fact in insight["facts"])


def test_empty_result_with_unknown_value_returns_local_clarification():
    client = TestClient(app)
    dataset_id = _single(client, "category,amount\nA,10\nB,20\n")
    loaded = load_upload(dataset_id, "local")
    spec = {
        "source": "upload",
        "intent": "kpi",
        "metrics": ["sum_amount"],
        "filters": [{"field": "category", "op": "eq", "value": "电子"}],
        "limit": 20,
    }
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=MockLLM(),
            mode="mock",
        )
        events = list(run_turn(context, "A 类别的金额", spec_override=spec))
    finally:
        duck.close()
    clarify = next(event["data"] for event in events if event["event"] == "clarify")
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["status"] == "needs_clarification"
    assert {option["label"] for option in clarify["options"]} == {"A", "B"}
    assert all(option["spec"]["filters"][0]["value"] in {"A", "B"} for option in clarify["options"])


def test_funnel_unknown_step_returns_local_clarification():
    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount\n"
        "1,2026-01-01,visit,0\n1,2026-01-02,cart,0\n1,2026-01-03,pay,10\n"
        "1,2026-01-04,cancel,0\n2,2026-01-01,visit,0\n2,2026-01-02,cart,0\n",
    )
    loaded = load_upload(dataset_id, "local")
    spec = {
        "source": "upload",
        "intent": "funnel",
        "metrics": [],
        "analysis": {
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["visit", "cart", "refund"],
        },
    }
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=MockLLM(),
            mode="mock",
        )
        events = list(run_turn(context, "看漏斗转化", spec_override=spec))
    finally:
        duck.close()
    clarify = next(event["data"] for event in events if event["event"] == "clarify")
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["status"] == "needs_clarification"
    assert {option["label"] for option in clarify["options"]} == {"pay", "cancel"}
    assert all(
        option["spec"]["analysis"]["steps"][-1] in {"pay", "cancel"}
        for option in clarify["options"]
    )


def test_deepseek_context_policy_passes_previous_even_without_followup_words():
    class FakePlanner:
        name = "deepseek"

        def __init__(self) -> None:
            self.calls: list[dict] = []

        def plan_spec(self, meta, metrics, question, previous=None, memory=None, examples=None):
            self.calls.append({"previous": previous, "memory": memory, "examples": examples})
            return LLMResult(
                {
                    "spec": {"source": "upload", "intent": "kpi", "metrics": ["sum_amount"]},
                    "context_policy": "inherit",
                    "assumptions": [],
                },
                model="fake",
            )

        def write_insight(self, *args, **kwargs):
            return LLMResult({"headline": "合计", "facts": []}, model="fake")

    client = TestClient(app)
    dataset_id = _single(client, "category,amount\nA,10\nB,20\n")
    loaded = load_upload(dataset_id, "local")
    previous = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="kpi",
        metrics=["sum_amount"],
    )
    fake = FakePlanner()
    original = SETTINGS.data_egress
    object.__setattr__(SETTINGS, "data_egress", "relaxed")
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=fake,
            mode="deepseek",
            analysis_context={
                "goal": "看 A 类别金额",
                "dataset_id": dataset_id,
                "confirmed": {"metrics": ["sum_amount"], "dimensions": [], "filters": []},
                "anchors": [],
                "findings": ["旧结论"],
            },
        )
        list(run_turn(context, "客单价呢", previous=previous))
    finally:
        duck.close()
        object.__setattr__(SETTINGS, "data_egress", original)
    assert fake.calls
    assert fake.calls[0]["previous"] == previous
    assert fake.calls[0]["memory"] is not None
    assert "confirmed" in fake.calls[0]["memory"]
    assert "findings" not in fake.calls[0]["memory"]


def test_value_link_checks_all_values_of_a_low_cardinality_column():
    client = TestClient(app)
    rows = ["category,amount"] + [f"c{index},{index}" for index in range(38)]
    rows.extend(f"c{index},1" for index in range(20))
    dataset_id = _single(client, "\n".join(rows) + "\n", "wide_categories.csv")
    loaded = load_upload(dataset_id, "local")
    spec = QuerySpec(
        dataset_id=dataset_id,
        source="upload",
        intent="kpi",
        metrics=["sum_amount"],
        filters=[{"field": "category", "op": "eq", "value": "c37"}],
    )
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        clarification = build_value_clarification(spec, loaded["meta"], duck, loaded["metrics"])
    finally:
        duck.close()
    assert clarification is None


def test_funnel_all_unknown_steps_is_intercepted_without_all_zero_chart():
    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount\n"
        "1,2026-01-01,visit,0\n1,2026-01-02,cart,0\n1,2026-01-03,pay,10\n"
        "2,2026-01-01,visit,0\n",
    )
    loaded = load_upload(dataset_id, "local")
    spec = {
        "source": "upload",
        "intent": "funnel",
        "metrics": [],
        "analysis": {
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["浏览", "加购", "支付"],
        },
    }
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=MockLLM(),
            mode="mock",
        )
        events = list(run_turn(context, "看漏斗转化", spec_override=spec))
    finally:
        duck.close()
    assert not any(event["event"] == "chart" for event in events)
    notice = next(event["data"] for event in events if event["event"] == "notice")
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["status"] == "empty"
    assert "漏斗步骤" in notice["text"]
    assert "visit" in notice["text"]


def test_repaired_turn_stages_pending_negative_memory():
    class RepairPlanner:
        name = "deepseek"

        def __init__(self) -> None:
            self.calls = 0

        def plan_spec(self, *args, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return LLMResult(
                    {
                        "spec": {"source": "upload", "intent": "kpi", "metrics": ["missing_metric"]},
                        "context_policy": "reset",
                    },
                    model="fake",
                )
            return LLMResult(
                {
                    "spec": {"source": "upload", "intent": "kpi", "metrics": ["sum_amount"]},
                    "context_policy": "reset",
                },
                model="fake",
            )

        def write_insight(self, *args, **kwargs):
            return LLMResult({"headline": "合计", "facts": []}, model="fake")

    client = TestClient(app)
    dataset_id = _single(client, "category,amount\nA,10\nB,20\n")
    loaded = load_upload(dataset_id, "local")
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=RepairPlanner(),
            mode="deepseek",
        )
        events = list(run_turn(context, "amount 合计"))
    finally:
        duck.close()
    done = next(event["data"] for event in events if event["event"] == "done")
    assert done["status"] == "ok"
    assert done["repairs"] == 1
    notes = STORE.list_planner_notes("local", dataset_id, "pending")
    repaired = next(
        note for note in notes if note["turn_id"] == done["turn_id"] and note["reason"] == "repaired"
    )
    assert repaired["spec_role"] == "repaired_spec"
    assert repaired["error_code"] == "METRIC_UNKNOWN"
    assert repaired["failed_spec"]["metrics"] == ["missing_metric"]
    assert repaired["spec"]["metrics"] == ["sum_amount"]


def test_primitive_insight_supports_legacy_write_insight_signature():
    class LegacyAdapter:
        name = "deepseek"

        def write_insight(self, meta, spec, metrics, result, issues):
            return LLMResult(
                {
                    "headline": "漏斗总转化率 33.3%",
                    "facts": [{"text": "端到端总转化率 33.3%", "step_id": "s1"}],
                    "hypotheses": [],
                    "caveats": [],
                    "next_suggestions": [],
                },
                model="legacy",
            )

    client = TestClient(app)
    dataset_id = _single(
        client,
        "user_id,event_time,event,amount\n"
        "1,2026-01-01,visit,0\n1,2026-01-02,cart,0\n1,2026-01-03,pay,10\n",
    )
    loaded = load_upload(dataset_id, "local")
    spec = {
        "source": "upload",
        "intent": "funnel",
        "metrics": [],
        "analysis": {
            "kind": "funnel",
            "entity_field": "user_id",
            "time_field": "event_time",
            "step_field": "event",
            "steps": ["visit", "cart", "pay"],
        },
    }
    original = SETTINGS.data_egress
    object.__setattr__(SETTINGS, "data_egress", "relaxed")
    duck = DuckSession(loaded["duck_path"], read_only=True)
    try:
        context = TurnContext(
            session_id=STORE.add_session(loaded["meta"].id, loaded["meta"].name, "upload"),
            meta=loaded["meta"],
            metrics=loaded["metrics"],
            duck=duck,
            store=STORE,
            llm=LegacyAdapter(),
            mode="deepseek",
        )
        events = list(run_turn(context, "看漏斗转化", spec_override=spec))
    finally:
        duck.close()
        object.__setattr__(SETTINGS, "data_egress", original)
    insight = next(event["data"] for event in events if event["event"] == "insight")
    assert insight["generated_by"] == "legacy"
    assert not any("AI 洞察生成失败" in caveat for caveat in insight["caveats"])
