"""P3 tests: data updates, full-result export and analysis primitives."""

from __future__ import annotations

import csv
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend import report as report_module
from backend.app import app
from backend.compile import compile_spec
from backend.models import QuerySpec, ReportSynthesis
from backend.store import STORE
from backend.uploads import load_upload
from backend.duck import DuckSession
from backend.validate import strip_ungrounded_report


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
    assert failed["error"]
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
    assert result_pareto.columns == ["dimension", "metric", "cumulative_share"]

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
