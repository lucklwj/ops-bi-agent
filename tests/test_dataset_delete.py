"""Deleting uploaded datasets (single-table uploads and confirmed projects)."""

from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient

from backend import uploads as uploads_module
from backend.app import app
from backend.store import STORE
from backend.uploads import UPLOAD_ROOT

CSV = "日期,渠道,金额\n2026-01-01,抖音,10\n2026-01-02,搜索,8\n".encode("utf-8")


def _upload_single(client: TestClient, name: str = "wrong.csv") -> str:
    response = client.post(
        "/api/uploads",
        files={"file": (name, io.BytesIO(CSV), "text/csv")},
    )
    assert response.status_code == 200, response.text
    return response.json()["upload_id"]


def _upload_project(client: TestClient) -> str:
    files = [
        ("orders.csv", b"order_id,customer_id,amount\n1,c1,100\n2,c2,200\n"),
        ("customers.csv", b"customer_id,name\nc1,Alice\nc2,Bob\n"),
    ]
    created = client.post(
        "/api/upload-projects",
        json={
            "name": "多表项目",
            "files": [{"filename": name, "size": len(payload)} for name, payload in files],
        },
    )
    assert created.status_code == 200, created.text
    project = created.json()
    for target, (name, payload) in zip(project["files"], files):
        response = client.post(
            target["upload_url"],
            files={"file": (name, io.BytesIO(payload), "text/csv")},
        )
        assert response.status_code == 200, response.text
    completed = client.post(f"/api/upload-projects/{project['project_id']}/complete")
    assert completed.status_code == 202, completed.text
    project_id = project["project_id"]
    for _ in range(100):
        current = client.get(f"/api/upload-projects/{project_id}").json()
        if current["status"] in {"ok", "error"}:
            break
        time.sleep(0.05)
    assert current["status"] == "ok", current
    confirmed = client.post(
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
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["relations_confirmed"] is True
    return project_id


def test_delete_upload_dataset_removes_files_sessions_cards_and_semantics():
    client = TestClient(app)
    dataset_id = _upload_single(client)
    assert (UPLOAD_ROOT / dataset_id).is_dir()

    session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
    session_id = session["session_id"]
    STORE.add_card(
        {
            "title": "金额",
            "dataset_id": dataset_id,
            "dataset_name": "wrong.csv",
            "spec": {},
            "chart": {},
            "insight": {},
            "result": {},
        }
    )
    STORE.add_term("local", dataset_id, "金额", "金额列", None)

    deleted = client.delete(f"/api/datasets/{dataset_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"status": "deleted"}

    assert not (UPLOAD_ROOT / dataset_id).exists()
    listed = client.get("/api/datasets").json()["datasets"]
    assert dataset_id not in {item["id"] for item in listed}
    assert client.get(f"/api/sessions/{session_id}").status_code == 404
    assert STORE.list_terms("local", dataset_id) == []
    assert all(card.get("dataset_id") != dataset_id for card in STORE.list_cards("local"))
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 404


def test_delete_builtin_dataset_is_rejected():
    client = TestClient(app)
    response = client.delete("/api/datasets/online_retail_ii")
    assert response.status_code == 403
    assert client.get("/api/datasets").json()["datasets"]


def test_delete_dataset_blocked_by_running_turn():
    client = TestClient(app)
    dataset_id = _upload_single(client)
    session = client.post("/api/sessions", json={"dataset_id": dataset_id}).json()
    STORE.execute(
        "INSERT INTO turns (turn_id, session_id, status, created_at) VALUES (?, ?, ?, ?)",
        ("t_running", session["session_id"], "running", "2026-01-01T00:00:00Z"),
    )
    blocked = client.delete(f"/api/datasets/{dataset_id}")
    assert blocked.status_code == 409
    assert "DATASET_BUSY" in blocked.text
    assert (UPLOAD_ROOT / dataset_id).is_dir()
    STORE.execute("UPDATE turns SET status = 'ok' WHERE turn_id = 't_running'")
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 200


def test_delete_confirmed_project_removes_storage_objects(monkeypatch):
    client = TestClient(app)
    project_id = _upload_project(client)
    files = STORE.list_upload_files(project_id, "local")
    expected_keys = {f"uploads/local/{project_id}.zip"}
    expected_keys.update(str(item["object_key"]) for item in files if item.get("object_key"))

    class FakeStorage:
        def __init__(self) -> None:
            self.deleted: list[str] = []

        def delete(self, key: str) -> None:
            self.deleted.append(key)

    fake = FakeStorage()
    monkeypatch.setattr(uploads_module, "storage_enabled", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(uploads_module, "get_storage", lambda: fake)

    response = client.delete(f"/api/datasets/{project_id}")
    assert response.status_code == 200, response.text
    assert expected_keys <= set(fake.deleted)
    assert not (UPLOAD_ROOT / project_id).exists()
    assert client.get(f"/api/upload-projects/{project_id}").status_code == 404
    assert STORE.list_upload_files(project_id, "local") == []
    assert STORE.list_upload_relations(project_id, "local") == []
