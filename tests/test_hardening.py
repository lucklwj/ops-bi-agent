"""Regression tests for concurrency, safety and contract hardening."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.config import Settings
from backend import upload_service
from backend.compile import compile_spec, resolve_spec
from backend.dataset_updates import _prepare_update_recovery, _restore_update_recovery
from backend.metadata import DatasetRegistry
from backend.llm import DeepSeekLLM, ModelError, ResilientLLM
from backend.models import QuerySpec
from backend.schemas import BoardReportRequest
from backend.sqlguard import guard_sql
from backend.store import Store


class _AuthFailingPrimary:
    name = "deepseek"

    def ping(self) -> str:
        raise ModelError("bad key", "MODEL_AUTH_FAILED")


class _Fallback:
    name = "mock"

    def ping(self) -> str:
        return "offline"


def test_store_transaction_rolls_back_and_matches_nested_writes(tmp_path):
    store = Store(tmp_path / "transaction.sqlite3")
    try:
        with pytest.raises(RuntimeError):
            with store.transaction():
                session_id = store.add_session("ds", "Dataset", "builtin")
                raise RuntimeError("rollback")
        assert store.get_session(session_id) is None

        with store.transaction():
            kept_id = store.add_session("ds", "Dataset", "builtin")
            with store.transaction():
                store.update_session_context(kept_id, '{"goal": "kept"}')
        assert store.get_session(kept_id)["analysis_context"] == '{"goal": "kept"}'
    finally:
        store.close()


def test_session_history_uses_first_question_and_owner_scope(tmp_path):
    store = Store(tmp_path / "sessions.sqlite3")
    try:
        first = store.add_session("ds-1", "Dataset 1", "builtin", "owner-a")
        second = store.add_session("ds-2", "Dataset 2", "builtin", "owner-a")
        other = store.add_session("ds-3", "Dataset 3", "builtin", "owner-b")
        store.save_turn(
            {
                "turn_id": "turn-a1",
                "session_id": first,
                "question": "第一个问题",
                "status": "ok",
                "created_at": "2026-12-16T00:00:00+00:00",
            }
        )
        store.save_turn(
            {
                "turn_id": "turn-a2",
                "session_id": first,
                "question": "追问",
                "status": "ok",
                "created_at": "2026-12-16T01:00:00+00:00",
            }
        )
        store.save_turn(
            {
                "turn_id": "turn-b1",
                "session_id": second,
                "question": "第二个会话",
                "status": "ok",
                "created_at": "2026-12-16T02:00:00+00:00",
            }
        )
        store.save_turn(
            {
                "turn_id": "turn-c1",
                "session_id": other,
                "question": "别人的会话",
                "status": "ok",
                "created_at": "2026-12-16T03:00:00+00:00",
            }
        )
        history = store.list_sessions("owner-a", limit=10)
        assert [row["session_id"] for row in history] == [second, first]
        assert history[0]["title"] == "第二个会话"
        assert history[1]["title"] == "第一个问题"
        assert history[1]["turn_count"] == 2
        assert all(row["session_id"] != other for row in history)
    finally:
        store.close()


def test_session_pin_orders_first_and_is_owner_scoped(tmp_path):
    store = Store(tmp_path / "pins.sqlite3")
    try:
        first = store.add_session("ds-1", "Dataset 1", "builtin", "owner-a")
        second = store.add_session("ds-2", "Dataset 2", "builtin", "owner-a")
        store.save_turn(
            {
                "turn_id": "pin-a1",
                "session_id": first,
                "question": "较早的问题",
                "status": "ok",
                "created_at": "2026-12-16T00:00:00+00:00",
            }
        )
        store.save_turn(
            {
                "turn_id": "pin-a2",
                "session_id": second,
                "question": "较新的问题",
                "status": "ok",
                "created_at": "2026-12-16T01:00:00+00:00",
            }
        )
        assert [row["session_id"] for row in store.list_sessions("owner-a")] == [second, first]
        pinned = store.set_session_pinned(first, True, "owner-a")
        assert pinned is not None and pinned["pinned_at"]
        assert store.set_session_pinned(first, True, "owner-b") is None
        history = store.list_sessions("owner-a")
        assert [row["session_id"] for row in history] == [first, second]
        assert history[0]["pinned_at"] == pinned["pinned_at"]
        unpinned = store.set_session_pinned(first, False, "owner-a")
        assert unpinned is not None and unpinned["pinned_at"] is None
        assert [row["session_id"] for row in store.list_sessions("owner-a")] == [second, first]
    finally:
        store.close()


def test_delete_session_cascades_turns_and_stage_but_keeps_board(tmp_path):
    store = Store(tmp_path / "delete.sqlite3")
    try:
        session = store.add_session("ds-1", "Dataset 1", "builtin", "owner-a")
        store.save_turn(
            {
                "turn_id": "del-turn",
                "session_id": session,
                "question": "要删除的问题",
                "status": "ok",
                "created_at": "2026-12-16T00:00:00+00:00",
            }
        )
        store.record_stage(
            session_id=session,
            turn_id="del-turn",
            stage="plan",
            label="拆解口径",
            outcome="done",
        )
        card = store.add_card(
            {
                "title": "保留的看板卡片",
                "dataset_id": "ds-1",
                "dataset_name": "Dataset 1",
                "spec": {"metrics": ["gmv"]},
                "chart": {"type": "kpi"},
                "insight": {"headline": "保留"},
                "result": {"rows": []},
            },
            "owner-a",
        )
        assert store.delete_session(session, "owner-b") is False
        assert store.get_session(session, "owner-a") is not None
        assert store.delete_session(session, "owner-a") is True
        assert store.get_session(session, "owner-a") is None
        assert store.execute("SELECT COUNT(*) AS n FROM turns WHERE session_id = ?", (session,))[0]["n"] == 0
        assert store.execute("SELECT COUNT(*) AS n FROM turn_stage WHERE session_id = ?", (session,))[0]["n"] == 0
        assert store.get_card(card, "owner-a") is not None
        assert store.delete_session(session, "owner-a") is False
    finally:
        store.close()


def test_session_running_turn_detection(tmp_path):
    store = Store(tmp_path / "running.sqlite3")
    try:
        session = store.add_session("ds", "Dataset", "builtin", "owner")
        store.save_turn(
            {
                "turn_id": "running-turn",
                "session_id": session,
                "question": "正在分析",
                "status": "running",
                "created_at": "2026-12-16T00:00:00+00:00",
            }
        )
        assert store.session_has_running_turn(session, "owner") is True
        assert store.session_has_running_turn(session, "other") is False
        store.update_turn("running-turn", status="ok")
        assert store.session_has_running_turn(session, "owner") is False
    finally:
        store.close()


def test_session_pin_and_delete_api_contract():
    from fastapi.testclient import TestClient

    from backend.api import STORE, get_state
    from backend.app import app

    get_state()
    client = TestClient(app)
    session = STORE.add_session("online_retail_ii", "Online Retail II", "builtin", "local")
    STORE.save_turn(
        {
            "turn_id": "api-session-turn",
            "session_id": session,
            "question": "API 会话问题",
            "status": "running",
            "created_at": "2026-12-16T00:00:00+00:00",
        }
    )
    try:
        pinned = client.patch(f"/api/sessions/{session}", json={"pinned": True})
        assert pinned.status_code == 200
        assert pinned.json()["pinned_at"]
        listed = client.get("/api/sessions?limit=100").json()["sessions"]
        match = next(item for item in listed if item["session_id"] == session)
        assert match["pinned_at"] == pinned.json()["pinned_at"]

        blocked = client.delete(f"/api/sessions/{session}")
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "SESSION_BUSY"
        assert STORE.get_session(session, "local") is not None

        STORE.update_turn("api-session-turn", status="ok")
        deleted = client.delete(f"/api/sessions/{session}")
        assert deleted.status_code == 200
        assert deleted.json() == {"status": "deleted"}
        assert STORE.get_session(session, "local") is None
    finally:
        STORE.delete_session(session, "local")


def test_upload_transition_is_compare_and_set(tmp_path):
    store = Store(tmp_path / "cas.sqlite3")
    try:
        store.register_upload("up_12345678", "owner", "a.csv", "k", status="pending")
        assert store.transition_upload("up_12345678", "owner", "pending", "processing")
        assert not store.transition_upload(
            "up_12345678", "owner", "pending", "processing"
        )
        assert store.get_upload("up_12345678", "owner")["status"] == "processing"
    finally:
        store.close()


def test_submit_upload_only_submits_one_job(monkeypatch):
    class Storage:
        def exists(self, _key: str) -> bool:
            return True

    upload_id = "up_22345678"
    store = upload_service.STORE
    store.register_upload(upload_id, "owner", "a.csv", "key", status="pending")
    submitted = []
    monkeypatch.setattr(upload_service, "get_storage", lambda: Storage())
    monkeypatch.setattr(
        upload_service, "submit_upload_job", lambda *args: submitted.append(args)
    )
    try:
        assert upload_service.submit_upload(upload_id, "owner") is True
        assert upload_service.submit_upload(upload_id, "owner") is False
        assert len(submitted) == 1
    finally:
        store.execute("DELETE FROM uploads WHERE upload_id = ?", (upload_id,))


def test_resilient_llm_falls_back_on_auth_failure():
    llm = ResilientLLM(_AuthFailingPrimary(), _Fallback())
    assert llm.ping() == "offline"
    assert llm.name == "mock"
    assert llm.fallback_reason and "鉴权" in llm.fallback_reason


def test_deepseek_probe_marks_only_auth_failures():
    class AuthError(Exception):
        status_code = 401

    class Models:
        def list(self, **_kwargs):
            raise AuthError("bad key")

    llm = DeepSeekLLM.__new__(DeepSeekLLM)
    llm.settings = Settings(llm_api_key="test-key")
    llm.client = SimpleNamespace(models=Models())
    with pytest.raises(ModelError) as error:
        llm.probe_auth()
    assert error.value.code == "MODEL_AUTH_FAILED"


def test_auth_required_can_be_enabled_outside_prod(monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "false")
    assert Settings(env="dev").auth_required is False
    assert Settings(env="prod").auth_required is True
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    assert Settings(env="dev").auth_required is True


def test_unknown_model_enums_raise_instead_of_silently_rewriting():
    for field, value in (
        ("intent", "mystery"),
        ("sort", "random"),
        ("chart", "sparkline"),
    ):
        payload = {"dataset_id": "ds", "source": "table", "intent": "kpi"}
        payload[field] = value
        with pytest.raises(ValueError, match="未知"):
            QuerySpec(**payload)
    with pytest.raises(ValueError, match="未知"):
        QuerySpec(
            dataset_id="ds",
            source="table",
            intent="kpi",
            metrics=["m"],
            filters=[{"field": "c", "op": "almost_equal", "value": 1}],
        )


def test_dataset_update_recovery_restores_replaced_files(tmp_path):
    folder = tmp_path / "dataset"
    folder.mkdir()
    target = folder / "data.parquet"
    target.write_text("old", encoding="utf-8")
    staging = folder / "_updates" / "upd_recover"
    staging.mkdir(parents=True)
    _prepare_update_recovery(staging, folder, [target])
    target.write_text("new", encoding="utf-8")
    assert _restore_update_recovery(staging, folder) is True
    assert target.read_text(encoding="utf-8") == "old"


def test_report_image_keys_require_an_image_draft():
    with pytest.raises(ValueError, match="image_draft_id"):
        BoardReportRequest(
            card_ids=["card"],
            image_keys={"card": "report-images/local/draft/card.png"},
        )


def test_compile_uses_metadata_source_aliases():
    registry = DatasetRegistry()
    meta = registry.get("online_retail_ii")
    if not meta.ready:
        pytest.skip("dataset not prepared")
    meta = meta.model_copy(deep=True)
    meta.source_aliases = {"ledger": "order_items"}
    metrics = registry.metrics(meta.id)
    spec = QuerySpec(
        dataset_id=meta.id,
        source="ledger",
        intent="kpi",
        metrics=["gmv"],
    )
    resolved = resolve_spec(spec, meta, metrics)
    assert resolved.source == "order_items"
    compiled = compile_spec(resolved, meta, metrics)
    assert 'FROM "order_items"' in compiled.sql


def test_run_script_defaults_to_loopback_and_trusted_proxy():
    script = (Path(__file__).resolve().parent.parent / "run.sh").read_text(encoding="utf-8")
    assert 'HOST="${HOST:-127.0.0.1}"' in script
    assert 'FORWARDED_ALLOW_IPS:-127.0.0.1' in script
    assert 'forwarded-allow-ips="*"' not in script
    assert "AUTH_REQUIRED" in script


def test_sqlguard_requires_limits_on_result_branches_and_blocks_pragma():
    allowed = {"order_items"}
    assert guard_sql(
        "WITH cte AS (SELECT * FROM order_items) SELECT * FROM cte LIMIT 1",
        allowed,
    ).ok
    assert not guard_sql(
        "SELECT * FROM order_items UNION ALL SELECT * FROM order_items LIMIT 1",
        allowed,
    ).ok
    assert guard_sql(
        "(SELECT * FROM order_items LIMIT 1) UNION ALL "
        "(SELECT * FROM order_items LIMIT 1) LIMIT 2",
        allowed,
    ).ok
    assert not guard_sql("PRAGMA database_list", allowed).ok
