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
