"""HTTP contract, recovery and upload-safety tests added for the handbook audit."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend.app import app
from backend.llm import MockLLM
from backend.store import STORE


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


def _dataset(client: TestClient, dataset_id: str = "online_retail_ii") -> dict:
    datasets = client.get("/api/datasets").json()["datasets"]
    return next(item for item in datasets if item["id"] == dataset_id)


# ---------------------------------------------------------------------------
# error envelope
# ---------------------------------------------------------------------------


def test_session_turns_endpoint_rebuilds_conversation(client: TestClient):
    dataset = _dataset(client)
    if not dataset["ready"]:
        pytest.skip("dataset not prepared")
    session = client.post("/api/sessions", json={"dataset_id": dataset["id"]}).json()
    sid = session["session_id"]
    spec = dataset["questions"][0]["spec"]
    events = _stream(client, sid, dataset["questions"][0]["text"], spec)
    assert "chart" in events

    listed = client.get(f"/api/sessions/{sid}/turns")
    assert listed.status_code == 200
    payload = listed.json()
    assert payload["session_id"] == sid
    assert len(payload["turns"]) == 1
    summary = payload["turns"][0]
    assert summary["question"] == dataset["questions"][0]["text"]
    assert summary["status"] == "ok"
    assert summary["has_chart"] is True
    assert summary["turn_id"]

    missing = client.get("/api/sessions/does-not-exist/turns")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"


def test_http_errors_use_the_shared_envelope(client: TestClient):
    missing_dataset = client.post("/api/sessions", json={"dataset_id": "nope"})
    assert missing_dataset.status_code == 404
    body = missing_dataset.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"]

    missing_turn = client.get("/api/turns/does-not-exist")
    assert missing_turn.status_code == 404
    assert missing_turn.json()["error"]["code"] == "NOT_FOUND"

    missing_card = client.delete("/api/boards/does-not-exist")
    assert missing_card.status_code == 404
    assert missing_card.json()["error"]["code"] == "NOT_FOUND"

    invalid_body = client.post("/api/sessions", json={})
    assert invalid_body.status_code == 422
    assert invalid_body.json()["error"]["code"] == "VALIDATION_ERROR"


def test_sse_error_event_uses_the_shared_envelope(client: TestClient):
    dataset = _dataset(client)
    if not dataset["ready"]:
        pytest.skip("dataset not prepared")
    session = client.post("/api/sessions", json={"dataset_id": dataset["id"]}).json()
    events = _stream(client, session["session_id"], "对比各渠道下单用户的转化率")
    assert "error" in events
    error = events["error"][0]
    assert error["error"]["code"] == "UNSUPPORTED_QUESTION"
    assert "suggestions" in error
    assert "done" not in events


def test_openapi_declares_response_models(client: TestClient):
    schema = client.get("/openapi.json").json()
    components = schema["components"]["schemas"]
    for name in ("ErrorEnvelope", "DatasetCardOut", "TurnOut", "MonitorOut", "SessionOut"):
        assert name in components
    responses = schema["paths"]["/api/turns/{turn_id}"]["get"]["responses"]
    assert "404" in responses
    assert responses["404"]["content"]["application/json"]["schema"]["$ref"].endswith("ErrorEnvelope")


# ---------------------------------------------------------------------------
# recovery
# ---------------------------------------------------------------------------


def test_session_survives_process_restart(client: TestClient):
    dataset = _dataset(client)
    if not dataset["ready"]:
        pytest.skip("dataset not prepared")
    session = client.post("/api/sessions", json={"dataset_id": dataset["id"]}).json()
    session_id = session["session_id"]
    spec = dataset["questions"][0]["spec"]
    first = _stream(client, session_id, dataset["questions"][0]["text"], spec)
    assert "chart" in first

    # Persisted last_spec is what lets a restarted process rehydrate the conversation.
    stored = STORE.get_session(session_id)
    assert stored is not None and stored["last_spec"]

    state = api_module.get_state()
    with state.lock:
        state.sessions.clear()

    restored = client.get(f"/api/sessions/{session_id}")
    assert restored.status_code == 200
    assert restored.json()["session_id"] == session_id

    second = _stream(client, session_id, dataset["questions"][0]["text"], spec)
    assert "chart" in second and "done" in second


def test_stale_running_turn_is_marked_interrupted():
    STORE.save_turn(
        {
            "turn_id": "stale-running-test",
            "session_id": "recovery-test",
            "question": "会被重启打断的查询",
            "status": "running",
        }
    )
    marked = STORE.mark_stale_running()
    assert marked >= 1
    record = STORE.get_turn("stale-running-test")
    assert record is not None
    assert record["status"] == "interrupted"
    assert "中断" in (record["error"] or "")


def test_turn_rejects_unknown_status():
    with pytest.raises(ValueError):
        STORE.save_turn({"turn_id": "bad-status", "session_id": "x", "question": "q", "status": "weird"})


# ---------------------------------------------------------------------------
# uploads
# ---------------------------------------------------------------------------


def test_upload_rejects_binary_masquerading_as_csv(client: TestClient):
    response = client.post(
        "/api/uploads",
        files={"file": ("evil.csv", b"PK\x03\x04\x00\x00binary", "text/csv")},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "BAD_REQUEST"
    assert "二进制" in response.json()["error"]["message"]


def test_upload_rejects_fake_excel(client: TestClient):
    response = client.post(
        "/api/uploads",
        files={"file": ("fake.xlsx", b"not really a zip", "application/vnd.ms-excel")},
    )
    assert response.status_code == 400
    assert "Excel" in response.json()["error"]["message"]


# ---------------------------------------------------------------------------
# model client fallback
# ---------------------------------------------------------------------------


def test_build_llm_failure_falls_back_to_mock(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("bad credential")

    monkeypatch.setattr("backend.api.build_llm", boom)
    monkeypatch.setattr(api_module, "_STATE", None)
    try:
        state = api_module.get_state()
        assert isinstance(state.llm, MockLLM)
        assert state.llm_fallback_reason and "回退" in state.llm_fallback_reason
    finally:
        api_module._STATE = None
