"""P2 multi-file project, relationship and VIEW tests (offline/mock model)."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend import project_uploads
from backend import uploads as uploads_module
from backend.app import app
from backend.locks import dataset_lock
from backend.store import STORE, Store
from backend.uploads import UPLOAD_ROOT, load_upload


def _upload_project(
    client: TestClient,
    files: list[tuple[str, bytes]],
    *,
    name: str = "多表项目",
) -> dict:
    created = client.post(
        "/api/upload-projects",
        json={
            "name": name,
            "files": [{"filename": filename, "size": len(payload)} for filename, payload in files],
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()
    for target, (filename, payload) in zip(project["files"], files):
        assert target["upload_url"]
        response = client.post(
            target["upload_url"],
            files={"file": (filename, io.BytesIO(payload), "text/csv")},
        )
        assert response.status_code == 200, response.text
    completed = client.post(f"/api/upload-projects/{project['project_id']}/complete")
    assert completed.status_code == 202, completed.text
    for _ in range(100):
        current = client.get(f"/api/upload-projects/{project['project_id']}").json()
        if current["status"] in {"ok", "error"}:
            break
        time.sleep(0.05)
    assert current["status"] == "ok", current
    return current


def _wait_inspection_clear(client: TestClient, dataset_id: str) -> None:
    for _ in range(100):
        response = client.get(f"/api/datasets/{dataset_id}/inspection")
        if response.status_code == 200 and response.json().get("status") in {"ok", "error"}:
            return
        time.sleep(0.05)


def _default_files() -> list[tuple[str, bytes]]:
    return [
        (
            "orders.csv",
            "order_id,customer_id,amount\n1,10,100\n2,20,200\n3,30,300\n".encode(),
        ),
        (
            "customers.csv",
            "customer_id,name\n10,Alice\n20,Bob\n30,Carol\n".encode(),
        ),
    ]


def test_multi_file_project_builds_upload_view_and_queries_cross_table():
    client = TestClient(app)
    project = _upload_project(client, _default_files())
    project_id = project["project_id"]
    suggestions = client.get(f"/api/upload-projects/{project_id}/relations").json()
    assert any(item["eligible"] for item in suggestions["suggestions"])
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["relations_confirmed"] is True
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    assert session["dataset"]["table"] == "upload"
    labels = {column["name"]: column["label"] for column in session["dataset"]["columns"]}
    assert labels["customers_name"] == "customers · name"
    spec = {
        "intent": "breakdown",
        "source": "upload",
        "metrics": ["sum_amount"],
        "dimensions": ["customers_name"],
        "chart": "bar",
        "limit": 10,
    }
    events: dict[str, list] = {}
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={
            "session_id": session["session_id"],
            "question": "每个客户的金额",
            "spec": spec,
        },
    ) as stream:
        name = None
        for line in stream.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                events.setdefault(name, []).append(json.loads(line[6:]))
    chart = events["chart"][0]
    assert 'FROM "upload"' in chart["sql"]
    assert sorted(chart["rows"]) == sorted([["Alice", 100.0], ["Bob", 200.0], ["Carol", 300.0]])
    custom = client.post(
        f"/api/datasets/{project_id}/custom-metrics",
        json={
            "name": "金额加十",
            "formula": {
                "op": "add",
                "left": {"agg": "sum", "field": "amount"},
                "right": {"const": 10},
            },
            "format": "number",
        },
    )
    assert custom.status_code == 200, custom.text
    refreshed = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    assert custom.json()["metric_id"] in {item["id"] for item in refreshed["dataset"]["metrics"]}


def test_reserved_table_name_and_global_column_alias_dedupe():
    client = TestClient(app)
    reserved = _upload_project(
        client,
        [("upload.csv", "customer_id,name\n1,Alice\n".encode())],
    )
    assert reserved["files"][0]["table_name"] == "tbl_upload"

    files = [
        (
            "orders.csv",
            "order_id,customer_id,name,customers_name,amount\n1,1,existing,old,10\n".encode(),
        ),
        (
            "customers.csv",
            "customer_id,name\n1,Alice\n".encode(),
        ),
    ]
    project = _upload_project(client, files)
    confirm = client.post(
        f"/api/upload-projects/{project['project_id']}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text
    session = client.post(
        "/api/sessions", json={"dataset_id": project["project_id"]}
    ).json()
    columns = {column["name"]: column["label"] for column in session["dataset"]["columns"]}
    # joined customers.name -> customers_name already exists on the primary,
    # so the global inventory suffix must be _2.
    assert columns["customers_name"] == "customers_name"
    assert columns["customers_name_2"] == "customers · name"


def test_duplicate_right_key_is_rejected_with_diagnostic():
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,customer_id,amount\n1,10,100\n2,20,200\n".encode()),
        (
            "customers.csv",
            "customer_id,name\n10,Alice\n10,Alice2\n20,Bob\n".encode(),
        ),
    ]
    project = _upload_project(client, files)
    project_id = project["project_id"]
    suggestions = client.get(f"/api/upload-projects/{project_id}/relations").json()
    candidate = next(item for item in suggestions["suggestions"] if item["right_table"] == "customers")
    assert candidate["eligible"] is False
    assert candidate["duplicate_count"] == 1
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 409
    error = confirm.json()["error"]
    assert error["code"] == "RELATION_KEY_INVALID"
    assert error["details"]["right_table"] == "customers"
    assert error["details"]["duplicate_count"] == 1
    assert "重复" in error["message"]


def test_primary_time_field_and_unmatched_left_join_trap():
    client = TestClient(app)
    files = [
        (
            "orders.csv",
            "order_id,customer_id,order_date,amount\n1,10,2026-01-01,100\n2,99,2026-01-02,200\n3,,2026-01-03,300\n".encode(),
        ),
        (
            "customers.csv",
            "customer_id,signup_date,name\n10,2025-01-01,Alice\n".encode(),
        ),
    ]
    project = _upload_project(client, files)
    project_id = project["project_id"]
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    dataset = session["dataset"]
    assert dataset["time_field"] == "order_date"
    assert any("LEFT JOIN" in trap and "2/3" in trap for trap in dataset["traps"])


def test_relation_change_evicts_idle_session_and_locks_on_dependencies():
    client = TestClient(app)
    project = _upload_project(client, _default_files())
    project_id = project["project_id"]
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
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    assert session["session_id"]
    state = api_module.get_state()
    assert any(
        item.meta.id == project_id and item.owner_id == "local"
        for item in state.sessions.values()
    )
    _wait_inspection_clear(client, project_id)
    # No terms/examples/boards: an idle session may be evicted for a safe rebuild.
    assert client.post(f"/api/upload-projects/{project_id}/relations", json=relation).status_code == 200
    assert not any(
        item.meta.id == project_id and item.owner_id == "local"
        for item in state.sessions.values()
    )
    # A term now permanently blocks relation changes.
    term = client.post(
        f"/api/datasets/{project_id}/terms",
        json={"term": "净额", "definition": "业务口径", "metric_id": "sum_amount"},
    )
    assert term.status_code == 200, term.text
    locked = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
    assert locked.status_code == 409
    assert "术语" in locked.json()["error"]["message"]


def test_type_mismatch_and_session_gate_are_rejected():
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,customer_key,amount\n1,10,100\n".encode()),
        ("customers.csv", "customer_key,name\nA,Alice\n".encode()),
    ]
    project = _upload_project(client, files)
    project_id = project["project_id"]
    # Before confirmation, creating a session must not expose the base tables.
    gate = client.post("/api/sessions", json={"dataset_id": project_id})
    assert gate.status_code == 409
    assert gate.json()["error"]["code"] == "PROJECT_RELATIONS_UNCONFIRMED"
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_key",
                    "right_column": "customer_key",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 400
    assert confirm.json()["error"]["code"] == "RELATION_TYPE_MISMATCH"
    assert confirm.json()["error"]["details"]["right_family"] == "string"

    # Empty-string right keys must be caught before a view is built.
    project2 = _upload_project(
        client,
        [
            ("orders.csv", "order_id,customer_id,amount\n1,A,100\n".encode()),
            ("customers.csv", "customer_id,name\nA,Alice\n,Empty\n".encode()),
        ],
    )
    suggestions = client.get(f"/api/upload-projects/{project2['project_id']}/relations").json()
    candidate = next(item for item in suggestions["suggestions"] if item["right_table"] == "customers")
    assert candidate["null_count"] >= 1
    assert candidate["eligible"] is False
    blocked = client.post(
        f"/api/upload-projects/{project2['project_id']}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "RELATION_KEY_INVALID"


def test_relation_change_locks_on_boards_examples_and_active_turns():
    client = TestClient(app)
    project = _upload_project(client, _default_files())
    project_id = project["project_id"]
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
    card_id = STORE.add_card(
        {
            "title": "固定卡片",
            "dataset_id": project_id,
            "dataset_name": project["name"],
            "spec": {"intent": "kpi"},
            "sql": "select 1",
            "chart": {"type": "kpi"},
            "insight": {},
            "result": {},
        },
        owner_id="local",
    )
    try:
        locked = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
        assert locked.status_code == 409
        assert locked.json()["error"]["code"] == "PROJECT_RELATIONS_LOCKED"
        assert "boards" in locked.json()["error"]["details"]["blockers"]
        assert "看板" in locked.json()["error"]["message"]
    finally:
        STORE.delete_card(card_id, owner_id="local")

    example = STORE.add_example_candidate(
        "local", project_id, "turn_lock_example", "示例问题", {"intent": "kpi", "source": "upload"}
    )
    try:
        locked = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
        assert locked.status_code == 409
        assert locked.json()["error"]["code"] == "PROJECT_RELATIONS_LOCKED"
        assert "fewshot_examples" in locked.json()["error"]["details"]["blockers"]
        assert "示例" in locked.json()["error"]["message"]
    finally:
        STORE.execute("DELETE FROM fewshot_examples WHERE example_id = ?", (example["example_id"],))

    session_id = STORE.add_session(project_id, str(project["name"]), "upload", "local")
    turn_id = "turn_lock_active"
    STORE.save_turn(
        {
            "turn_id": turn_id,
            "session_id": session_id,
            "question": "运行中",
            "status": "running",
        }
    )
    try:
        locked = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
        assert locked.status_code == 409
        assert locked.json()["error"]["code"] == "PROJECT_BUSY"
        assert locked.json()["error"]["details"]["blocker"] == "turn"
        assert "正在执行" in locked.json()["error"]["message"]
    finally:
        STORE.execute("DELETE FROM turns WHERE turn_id = ?", (turn_id,))
        STORE.delete_session(session_id, "local")


def test_pending_planner_notes_do_not_lock_project_relations():
    client = TestClient(app)
    project = _upload_project(client, _default_files())
    project_id = project["project_id"]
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
    note = STORE.add_planner_note(
        "local",
        project_id,
        "turn-pending-note",
        "订单金额口径",
        reason="feedback_down",
        spec=None,
    )
    try:
        pending = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
        assert pending.status_code == 200, pending.text
        STORE.set_planner_note_status(note["note_id"], "local", "approved")
        approved = client.post(f"/api/upload-projects/{project_id}/relations", json=relation)
        assert approved.status_code == 409
        assert "planner_notes" in approved.json()["error"]["details"]["blockers"]
    finally:
        STORE.execute("DELETE FROM planner_notes WHERE note_id = ?", (note["note_id"],))


def test_restart_marks_upload_files_and_project_error():
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "restart.sqlite3")
        store.register_upload("up_33333333", "owner", "项目", None, status="processing", kind="project")
        store.register_upload_file("up_33333333", "owner", "fl_33333333", "t1", "a.csv", "k", status="processing")
        assert store.interrupt_stale_uploads() >= 1
        assert store.get_upload("up_33333333", "owner")["status"] == "error"
        assert store.list_upload_files("up_33333333", "owner")[0]["status"] == "error"
        store.close()


def test_two_hop_one_level_joins_and_query():
    client = TestClient(app)
    files = [
        (
            "orders.csv",
            "order_id,customer_id,stock_code,amount\n1,10,S1,100\n2,20,S2,200\n".encode(),
        ),
        ("customers.csv", "customer_id,name\n10,Alice\n20,Bob\n".encode()),
        ("products.csv", "stock_code,product_name\nS1,Pen\nS2,Paper\n".encode()),
    ]
    project = _upload_project(client, files)
    project_id = project["project_id"]
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                },
                {
                    "right_table": "products",
                    "left_column": "stock_code",
                    "right_column": "stock_code",
                    "join_type": "left",
                },
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    labels = {column["name"]: column["label"] for column in session["dataset"]["columns"]}
    assert labels["products_product_name"] == "products · product_name"
    spec = {
        "intent": "breakdown",
        "source": "upload",
        "metrics": ["sum_amount"],
        "dimensions": ["products_product_name"],
        "chart": "bar",
        "limit": 10,
    }
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={"session_id": session["session_id"], "question": "各商品金额", "spec": spec},
    ) as stream:
        events = {}
        name = None
        for line in stream.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: ") and name:
                events.setdefault(name, []).append(json.loads(line[6:]))
    chart = events["chart"][0]
    assert sorted(chart["rows"]) == sorted([["Pen", 100.0], ["Paper", 200.0]])


def test_project_tos_archive_restore_and_relation_roundtrip(monkeypatch):
    import shutil

    class FakeStorage:
        objects: dict[str, bytes] = {}

        def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str:
            return f"https://tos.fake/{key}?signature=1"

        def upload_file(self, local_path, key: str, *, content_type=None) -> None:
            self.objects[key] = Path(local_path).read_bytes()

        def download_file(self, key: str, local_path) -> None:
            Path(local_path).parent.mkdir(parents=True, exist_ok=True)
            Path(local_path).write_bytes(self.objects[key])

        def exists(self, key: str) -> bool:
            return key in self.objects

    storage = FakeStorage()
    monkeypatch.setattr(project_uploads, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(project_uploads, "get_storage", lambda: storage)
    monkeypatch.setattr(uploads_module, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(uploads_module, "get_storage", lambda: storage)
    owner = "owner_tos_project"
    orders = b"order_id,customer_id,amount\n1,10,100\n"
    customers = b"customer_id,name\n10,Alice\n"
    created = project_uploads.create_project(
        owner,
        "TOS 项目",
        [
            {"filename": "orders.csv", "size": len(orders)},
            {"filename": "customers.csv", "size": len(customers)},
        ],
    )
    project_id = created["project_id"]
    try:
        storage.objects[created["files"][0]["object_key"]] = orders
        storage.objects[created["files"][1]["object_key"]] = customers
        project_uploads.complete_project(owner, project_id)
        for _ in range(100):
            record = STORE.get_upload(project_id, owner)
            if record["status"] in {"ok", "error"}:
                break
            time.sleep(0.05)
        assert record["status"] == "ok", record
        project_uploads.confirm_project_relations(
            owner,
            project_id,
            "orders",
            [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        )
        assert load_upload(project_id, owner) is not None
        archive_key = f"uploads/{owner}/{project_id}.zip"
        with zipfile.ZipFile(io.BytesIO(storage.objects[archive_key])) as bundle:
            names = [name.replace("\\", "/") for name in bundle.namelist()]
        assert "meta.json" in names
        assert "session.duckdb" in names
        assert not any("source." in name for name in names)
        # Simulate a fresh container: the local folder disappears, TOS archive remains.
        shutil.rmtree(UPLOAD_ROOT / project_id, ignore_errors=True)
        restored = load_upload(project_id, owner)
        assert restored is not None
        assert restored["meta"].table == "upload"
        assert any(column["name"] == "customers_name" for column in restored["meta"].columns)
    finally:
        shutil.rmtree(UPLOAD_ROOT / project_id, ignore_errors=True)
        for table in ("upload_relations", "upload_files", "uploads"):
            column = "upload_id"
            STORE.execute(f"DELETE FROM {table} WHERE {column} = ?", (project_id,))
        storage.objects.clear()


def test_id_like_columns_keep_leading_zeros_as_text():
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,customer_id,amount\n1,00123,10\n".encode()),
        ("customers.csv", "customer_id,name\n00123,Alice\n".encode()),
    ]
    project = _upload_project(client, files)
    suggestions = client.get(f"/api/upload-projects/{project['project_id']}/relations").json()
    candidate = next(item for item in suggestions["suggestions"] if item["right_table"] == "customers")
    assert candidate["left_type"] == "VARCHAR"
    assert candidate["right_type"] == "VARCHAR"
    confirm = client.post(
        f"/api/upload-projects/{project['project_id']}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text


def test_project_file_count_and_total_size_limits():
    client = TestClient(app)
    too_many = client.post(
        "/api/upload-projects",
        json={
            "name": "too many",
            "files": [
                {"filename": f"f{index}.csv", "size": 10}
                for index in range(6)
            ],
        },
    )
    assert too_many.status_code == 400
    assert too_many.json()["error"]["code"] == "TOO_MANY_FILES"
    assert too_many.json()["error"]["details"]["max_files"] == 5
    too_large = client.post(
        "/api/upload-projects",
        json={
            "name": "too large",
            "files": [
                {"filename": f"f{index}.csv", "size": 40 * 1024 * 1024}
                for index in range(3)
            ],
        },
    )
    assert too_large.status_code == 413
    assert too_large.json()["error"]["code"] == "PROJECT_TOO_LARGE"
    assert too_large.json()["error"]["details"]["max_mb"] == 100


def test_project_failure_keeps_ready_files_and_reports_reason(monkeypatch):
    client = TestClient(app)
    files = _default_files()
    created = client.post(
        "/api/upload-projects",
        json={
            "name": "失败任务",
            "files": [{"filename": name, "size": len(payload)} for name, payload in files],
        },
    )
    project = created.json()
    project_id = project["project_id"]
    for target, (filename, payload) in zip(project["files"], files):
        response = client.post(
            target["upload_url"],
            files={"file": (filename, io.BytesIO(payload), "text/csv")},
        )
        assert response.status_code == 200, response.text
    STORE.update_upload(project_id, status="processing")
    for file in STORE.list_upload_files(project_id, "local"):
        STORE.update_upload_file(file["file_id"], status="processing")

    real_parse = project_uploads.parse_upload_frame_with_labels
    calls = 0

    def fail_second(path, suffix):
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise RuntimeError("模拟解析失败")
        return real_parse(path, suffix)

    monkeypatch.setattr(project_uploads, "parse_upload_frame_with_labels", fail_second)
    project_uploads.process_project_job(project_id, "local")
    current = STORE.list_upload_files(project_id, "local")
    assert current[0]["status"] == "ready"
    assert current[1]["status"] == "error"
    assert "模拟解析失败" in (current[1]["error"] or "")
    record = STORE.get_upload(project_id, "local")
    assert record["status"] == "error"
    assert "模拟解析失败" in (record["error"] or "")


def test_project_direct_upload_stream_limit(monkeypatch):
    client = TestClient(app)
    created = client.post(
        "/api/upload-projects",
        json={
            "name": "大文件",
            "files": [{"filename": "orders.csv", "size": 10}],
        },
    ).json()
    target = created["files"][0]
    monkeypatch.setattr(
        api_module,
        "SETTINGS",
        replace(api_module.SETTINGS, max_upload_mb=1),
    )
    oversized = b"x" * (1024 * 1024 + 1)
    response = client.post(
        target["upload_url"],
        files={"file": ("orders.csv", io.BytesIO(oversized), "text/csv")},
    )
    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "FILE_TOO_LARGE"
    assert error["details"]["max_mb"] == 1


def test_single_column_csv_id_text_is_preserved():
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,customer_id,amount\n1,00123,10\n".encode()),
        ("customers.csv", "customer_id\n00123\n".encode()),
    ]
    project = _upload_project(client, files)
    suggestions = client.get(f"/api/upload-projects/{project['project_id']}/relations").json()
    candidate = next(item for item in suggestions["suggestions"] if item["right_table"] == "customers")
    assert candidate["left_type"] == "VARCHAR"
    assert candidate["right_type"] == "VARCHAR"
    confirm = client.post(
        f"/api/upload-projects/{project['project_id']}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "customer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text


def test_excel_numeric_id_joins_csv_text_id():
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["customer_id", "name"])
    sheet.append([123, "Alice"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,customer_id,amount\n1,123,10\n".encode()),
        ("customers.xlsx", buffer.getvalue()),
    ]
    project = _upload_project(client, files)
    suggestions = client.get(f"/api/upload-projects/{project['project_id']}/relations").json()
    candidate = next(item for item in suggestions["suggestions"] if item["right_table"] == "customers")
    assert candidate["left_type"] == "VARCHAR"
    assert candidate["right_type"] == "VARCHAR"
    assert candidate["eligible"] is True


def test_relation_preview_supports_different_column_names():
    client = TestClient(app)
    files = [
        ("orders.csv", "order_id,buyer_id,amount\n1,C10,10\n2,C20,20\n".encode()),
        ("customers.csv", "customer_id,name\nC10,Alice\nC20,Bob\n".encode()),
    ]
    project = _upload_project(client, files)
    project_id = project["project_id"]
    metadata = client.get(f"/api/upload-projects/{project_id}/relations").json()
    assert "buyer_id" in {column["name"] for column in metadata["columns"]["orders"]}
    preview = client.post(
        f"/api/upload-projects/{project_id}/relations/preview",
        json={
            "primary_table": "orders",
            "left_column": "buyer_id",
            "right_table": "customers",
            "right_column": "customer_id",
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["eligible"] is True
    assert preview.json()["unique"] == 2
    confirm = client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={
            "primary_table": "orders",
            "relations": [
                {
                    "right_table": "customers",
                    "left_column": "buyer_id",
                    "right_column": "customer_id",
                    "join_type": "left",
                }
            ],
        },
    )
    assert confirm.status_code == 200, confirm.text


def test_unconfirmed_project_list_and_discard():
    client = TestClient(app)
    project = _upload_project(client, _default_files(), name="待清理项目")
    project_id = project["project_id"]
    listed = client.get("/api/upload-projects?scope=unconfirmed").json()["projects"]
    assert any(item["project_id"] == project_id for item in listed)
    deleted = client.delete(f"/api/upload-projects/{project_id}")
    assert deleted.status_code == 200, deleted.text
    listed = client.get("/api/upload-projects?scope=unconfirmed").json()["projects"]
    assert all(item["project_id"] != project_id for item in listed)
    assert client.get(f"/api/upload-projects/{project_id}").status_code == 404

    confirmed = _upload_project(client, _default_files(), name="已确认项目")
    confirm = client.post(
        f"/api/upload-projects/{confirmed['project_id']}/relations",
        json={"primary_table": "orders", "relations": []},
    )
    assert confirm.status_code == 200
    blocked = client.delete(f"/api/upload-projects/{confirmed['project_id']}")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PROJECT_ALREADY_CONFIRMED"


def test_dataset_lock_blocks_session_load_during_rebuild_window():
    client = TestClient(app)
    project = _upload_project(client, _default_files())
    project_id = project["project_id"]
    assert client.post(
        f"/api/upload-projects/{project_id}/relations",
        json={"primary_table": "orders", "relations": []},
    ).status_code == 200
    session = client.post("/api/sessions", json={"dataset_id": project_id}).json()
    _wait_inspection_clear(client, project_id)
    result: dict[str, str] = {}
    lock = dataset_lock(project_id)
    with lock:
        worker = threading.Thread(
            target=lambda: result.setdefault(
                "session",
                str(api_module._load_session(session["session_id"], "local") is not None),
            ),
            daemon=True,
        )
        worker.start()
        time.sleep(0.1)
        assert worker.is_alive()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert result["session"] == "True"


def test_project_files_and_uploads_are_owner_isolated(tmp_path):
    store = Store(tmp_path / "owners.sqlite3")
    store.register_upload("up_11111111", "owner-a", "项目", None, status="ok", kind="project")
    store.register_upload_file("up_11111111", "owner-a", "fl_11111111", "t1", "a.csv", "k")
    store.register_upload("up_22222222", "owner-b", "其他", None, status="ok", kind="project")
    store.register_upload_file("up_22222222", "owner-b", "fl_22222222", "t2", "b.csv", "k")
    assert store.list_upload_files("up_11111111", "owner-a")
    assert store.list_upload_files("up_22222222", "owner-a") == []
    assert store.get_upload("up_11111111", "owner-b") is None
    store.close()
