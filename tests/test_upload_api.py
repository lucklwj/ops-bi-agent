"""Upload path and HTTP surface (mock model, no API key required)."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from backend import uploads as uploads_module
from backend.app import app
from backend.store import STORE
from backend.uploads import _read_table, _coerce_frame, save_upload


def test_upload_semicolon_and_gbk(tmp_path):
    utf8 = tmp_path / "a.csv"
    utf8.write_text("日期;渠道;订单数\n2026-01-01;抖音;10\n2026-01-02;搜索;8\n", encoding="utf-8")
    frame = _coerce_frame(_read_table(utf8))
    assert frame.height == 2
    assert frame.width == 3

    gbk = tmp_path / "b.csv"
    gbk.write_bytes("地区,金额\n北京,100\n上海,200\n".encode("gbk"))
    frame = _coerce_frame(_read_table(gbk))
    assert frame.height == 2
    assert "地区" in frame.columns


def test_upload_dedupes_column_names():
    import polars as pl

    frame = pl.DataFrame({"A": [1], "A_2": [2], "a b": [3]})
    coerced = _coerce_frame(frame)
    assert len(set(coerced.columns)) == coerced.width


def test_save_upload_builds_generic_metrics():
    csv = "日期,渠道,订单数,销售额\n2026-01-01,抖音,10,1200\n2026-01-02,搜索,8,900\n2026-02-01,抖音,15,1800\n"
    result = save_upload("mini.csv", csv.encode("utf-8"))
    assert result["rows"] == 3
    assert "rows" in result["metrics"]
    assert result["meta"].questions
    assert result["meta"].anchor is not None


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def test_health_and_datasets(client: TestClient):
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["llm"]["mode"] in {"mock", "deepseek"}
    datasets = client.get("/api/datasets").json()["datasets"]
    assert {"customer_personality", "online_retail_ii"} <= {item["id"] for item in datasets}


def test_dataset_list_paginates_without_scanning_legacy_directories(monkeypatch):
    upload_ids = [f"up_{0x7A000000 + index:08x}" for index in range(30)]
    for upload_id in upload_ids:
        STORE.register_upload(
            upload_id,
            "local",
            f"{upload_id}.csv",
            "",
            status="ok",
            dataset_id=upload_id,
        )

    def forbidden_scan(*_args, **_kwargs):
        raise AssertionError("dataset listing must not scan upload folders")

    monkeypatch.setattr(uploads_module, "local_upload_ids", forbidden_scan)
    try:
        client = TestClient(app)
        payload = client.get("/api/datasets?upload_limit=5&upload_offset=0").json()
        assert payload["uploads_total"] >= 30
        assert payload["uploads_limit"] == 5
        assert payload["uploads_offset"] == 0
        assert payload["uploads_has_more"] is True
        assert len(payload["datasets"]) <= 2 + 5
    finally:
        for upload_id in upload_ids:
            STORE.execute("DELETE FROM uploads WHERE upload_id = ?", (upload_id,))


def test_session_and_streamed_turn(client: TestClient):
    datasets = client.get("/api/datasets").json()["datasets"]
    dataset = next(item for item in datasets if item["id"] == "online_retail_ii")
    if not dataset["ready"]:
        pytest.skip("dataset not prepared")
    session = client.post("/api/sessions", json={"dataset_id": "online_retail_ii"}).json()
    assert session["session_id"]
    question = dataset["questions"][0]

    events: dict[str, list] = {}
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={"session_id": session["session_id"], "question": question["text"], "spec": question["spec"]},
    ) as response:
        name = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                import json

                events.setdefault(name, []).append(json.loads(line[6:]))

    assert "chart" in events and "insight" in events and "done" in events
    assert events["done"][0]["status"] == "ok"
    turn_id = events["done"][0]["turn_id"]

    detail = client.get(f"/api/turns/{turn_id}").json()
    assert "NOT is_cancelled" in detail["sql"]

    card = client.post("/api/boards", json={"turn_id": turn_id, "title": "GMV 趋势"}).json()
    cards = client.get("/api/boards").json()["cards"]
    assert any(item["card_id"] == card["card_id"] for item in cards)
    export = client.get(f"/api/boards/{card['card_id']}/export.md")
    assert export.status_code == 200 and "## SQL" in export.text

    monitor = client.get("/api/monitor/summary?days=7").json()
    assert monitor["total_turns"] >= 1
    assert "plan" in monitor["stage_latency"]
