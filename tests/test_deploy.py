"""Deployment primitives: auth, owner isolation, TOS abstraction and backups."""

from __future__ import annotations

import sqlite3
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend.auth import issue_token, owner_for_code, verify_token
from backend.bootstrap import restore_database, restore_prepared_data
from backend.config import SETTINGS, Settings
from backend.persistence import BackupService
from backend.storage import LocalStorage, S3Storage, StorageError
from backend.store import STORE
from backend import upload_service
from backend.uploads import load_upload, save_upload, save_upload_file


def _prod_settings(**overrides) -> Settings:
    base = Settings(
        env="prod",
        auth_secret="x" * 32,
        invite_codes="CODE-A,CODE-B",
        storage_provider="local",
        allow_local_storage=True,
    )
    return replace(base, **overrides)


def test_invite_code_tokens_and_expiry() -> None:
    settings = _prod_settings()
    owner = owner_for_code("CODE-A", settings)
    assert owner and owner.startswith("u_")
    assert owner_for_code("CODE-B", settings) != owner
    assert owner_for_code("wrong", settings) is None

    token, expires = issue_token(owner, settings, now=1_700_000_000)
    assert verify_token(token, settings, now=1_700_000_001) == owner
    assert verify_token(token, settings, now=expires + 1) is None
    assert verify_token(token + "x", settings) is None


def test_owner_isolation_across_store_tables() -> None:
    owner_a = "u_test_owner_a"
    owner_b = "u_test_owner_b"
    session_a = STORE.add_session("ds", "dataset", "builtin", owner_a)
    session_b = STORE.add_session("ds", "dataset", "builtin", owner_b)
    card_a = STORE.add_card({"title": "a"}, owner_a)
    card_b = STORE.add_card({"title": "b"}, owner_b)
    report_a = STORE.create_report(
        {
            "report_id": "test-owner-report-a",
            "owner_id": owner_a,
            "client_request_id": "test-owner-request-a",
            "status": "queued",
            "card_ids": [card_a],
        }
    )
    upload_a = "up_0000aaaa"
    upload_b = "up_0000bbbb"
    STORE.register_upload(upload_a, owner_a, "a.csv", "uploads/a.zip")
    STORE.register_upload(upload_b, owner_b, "b.csv", "uploads/b.zip")
    try:
        assert STORE.get_session(session_a, owner_b) is None
        assert STORE.get_session(session_b, owner_a) is None
        assert STORE.get_card(card_a, owner_b) is None
        assert STORE.get_card(card_b, owner_a) is None
        assert [card["card_id"] for card in STORE.list_cards(owner_a)] == [card_a]
        assert STORE.get_report(report_a, owner_b) is None
        assert STORE.get_report_by_request_id("test-owner-request-a", owner_b) is None
        assert STORE.get_upload(upload_a, owner_b) is None
        assert STORE.get_upload(upload_a, owner_a)["filename"] == "a.csv"
    finally:
        STORE.delete_session(session_a)
        STORE.delete_session(session_b)
        STORE.delete_card(card_a, owner_a)
        STORE.delete_card(card_b, owner_b)
        STORE.delete_report(report_a)
        STORE.execute("DELETE FROM uploads WHERE upload_id IN (?, ?)", (upload_a, upload_b))


def test_upload_meta_owner_is_enforced() -> None:
    result = save_upload("owner.csv", b"a,b\n1,2\n", owner_id="u_upload_owner")
    try:
        assert load_upload(result["upload_id"], "u_upload_owner") is not None
        assert load_upload(result["upload_id"], "u_other_owner") is None
    finally:
        import shutil

        from backend.uploads import UPLOAD_ROOT

        shutil.rmtree(UPLOAD_ROOT / result["upload_id"], ignore_errors=True)


def test_local_storage_and_database_backup_restore(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "objects")
    source = tmp_path / "app.sqlite3"
    connection = sqlite3.connect(source)
    try:
        connection.execute("CREATE TABLE demo (value TEXT)")
        connection.execute("INSERT INTO demo VALUES ('kept')")
        connection.commit()
    finally:
        connection.close()
    settings = replace(
        _prod_settings(),
        data_dir=tmp_path,
        db_path=source,
        backup_interval_seconds=300,
        db_backup_key="db/latest.sqlite3",
    )
    service = BackupService(
        source,
        storage,
        interval_seconds=300,
        latest_key=settings.db_backup_key,
        work_dir=tmp_path,
    )
    assert service.backup_once() is True
    source.unlink()
    assert restore_database(storage, settings) is True
    with sqlite3.connect(source) as connection:
        assert connection.execute("SELECT value FROM demo").fetchone()[0] == "kept"
    assert storage.exists("db/latest.sqlite3")
    with pytest.raises(StorageError):
        storage.presign_put("key", content_type="text/plain")


def test_tos_presigned_url_uses_s3v4_and_prefix() -> None:
    settings = replace(
        _prod_settings(),
        storage_provider="s3",
        s3_endpoint="https://tos-s3-cn-beijing.volces.com",
        s3_bucket="bucket-test",
        s3_region="cn-beijing",
        s3_access_key="AK",
        s3_secret_key="SK",
        s3_prefix="ops-bi",
    )
    storage = S3Storage(settings)
    url = storage.presign_put("uploads/u_1/up_1/source.csv", content_type="text/csv")
    assert "bucket-test" in url
    assert "X-Amz-Signature" in url
    assert "uploads/u_1/up_1/source.csv" in url


def test_prepared_bundle_restore(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "objects")
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text('{"datasets": {}}', encoding="utf-8")
    (source / "online_retail_ii.duckdb").write_bytes(b"duckdb")
    bundle = tmp_path / "prepared.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        archive.add(source / "manifest.json", arcname="manifest.json")
        archive.add(source / "online_retail_ii.duckdb", arcname="online_retail_ii.duckdb")
    storage.upload_file(bundle, "bootstrap/prepared-data-v1.tar.gz")
    prepared = tmp_path / "prepared"
    settings = replace(
        _prod_settings(),
        prepared_dir=prepared,
        data_bundle_key="bootstrap/prepared-data-v1.tar.gz",
        data_bundle_sha256="",
    )
    assert restore_prepared_data(storage, settings) is True
    assert (prepared / "manifest.json").is_file()
    assert (prepared / "online_retail_ii.duckdb").read_bytes() == b"duckdb"


def test_presign_upload_registers_owner_and_key(monkeypatch) -> None:
    class FakeStorage:
        def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str:
            return f"https://tos.example/{key}?signature=1"

    monkeypatch.setattr(upload_service, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(upload_service, "get_storage", lambda: FakeStorage())
    result = upload_service.presign_upload("u_presign", "sample.csv", 1024)
    try:
        assert result["upload_id"].startswith("up_")
        assert result["key"].startswith("uploads/u_presign/")
        assert "signature=1" in result["url"]
        record = STORE.get_upload(result["upload_id"], "u_presign")
        assert record is not None
        assert record["object_key"] == result["key"]
    finally:
        STORE.execute("DELETE FROM uploads WHERE upload_id = ?", (result["upload_id"],))


def test_upload_worker_keeps_presigned_id() -> None:
    upload_id = "up_deadbeef"
    result = save_upload(
        "same-id.csv",
        b"a,b\n1,2\n",
        owner_id="u_same_id",
        upload_id=upload_id,
    )
    try:
        assert result["upload_id"] == upload_id
        assert load_upload(upload_id, "u_same_id") is not None
    finally:
        import shutil

        from backend.uploads import UPLOAD_ROOT

        shutil.rmtree(UPLOAD_ROOT / upload_id, ignore_errors=True)


def test_upload_worker_uses_presigned_id(monkeypatch) -> None:
    upload_id = "up_cafe1234"
    owner = "u_worker_owner"

    class FakeStorage:
        def download_file(self, key: str, local_path: Path) -> None:
            local_path.write_bytes(b"a,b\n1,2\n")

    monkeypatch.setattr(upload_service, "get_storage", lambda: FakeStorage())
    STORE.register_upload(
        upload_id,
        owner,
        "worker.csv",
        f"uploads/{owner}/{upload_id}/source.csv",
        status="processing",
    )
    try:
        upload_service.process_upload_job(upload_id, owner)
        record = STORE.get_upload(upload_id, owner)
        assert record["status"] == "ok"
        assert record["dataset_id"] == upload_id
        assert load_upload(upload_id, owner) is not None
        out = api_module._upload_out(record, owner)
        assert out["dataset"] is not None
        assert out["dataset"]["id"] == upload_id
    finally:
        import shutil

        from backend.uploads import UPLOAD_ROOT

        shutil.rmtree(UPLOAD_ROOT / upload_id, ignore_errors=True)
        STORE.execute("DELETE FROM uploads WHERE upload_id = ?", (upload_id,))


def test_upload_restart_marks_processing_error() -> None:
    upload_id = "up_0000abcd"
    STORE.register_upload(upload_id, "u_stale", "stale.csv", "uploads/u_stale/x.zip", status="processing")
    try:
        assert STORE.interrupt_stale_uploads() >= 1
        record = STORE.get_upload(upload_id, "u_stale")
        assert record["status"] == "error"
        assert "服务重启" in record["error"]
    finally:
        STORE.execute("DELETE FROM uploads WHERE upload_id = ?", (upload_id,))


def test_login_failure_rate_limit() -> None:
    from fastapi.testclient import TestClient
    from backend.app import app

    api_module._LOGIN_ATTEMPTS.clear()
    client = TestClient(app)
    for _ in range(5):
        response = client.post("/api/auth/login", json={"code": "wrong-code"})
        assert response.status_code == 401
    blocked = client.post("/api/auth/login", json={"code": "wrong-code"})
    assert blocked.status_code == 429
    api_module._LOGIN_ATTEMPTS.clear()


def test_audit_owner_and_canonical_report_path(tmp_path: Path) -> None:
    owner = "u_audit_owner"
    session_id = STORE.add_session("ds", "dataset", "builtin", owner)
    report_id = "test-canonical-report"
    try:
        STORE.audit(session_id, "test_audit", "detail")
        rows = STORE.execute(
            "SELECT owner_id FROM audit WHERE session_id = ? AND action = 'test_audit'",
            (session_id,),
        )
        assert rows[0]["owner_id"] == owner

        canonical = SETTINGS.reports_dir / report_id / "report.html"
        canonical.parent.mkdir(parents=True, exist_ok=True)
        canonical.write_text("<html>report</html>", encoding="utf-8")
        STORE.create_report(
            {
                "report_id": report_id,
                "owner_id": "local",
                "client_request_id": "test-canonical-request",
                "status": "ok",
                "card_ids": [],
                "result_path": str(tmp_path / "old" / "report.html"),
            }
        )
        client = TestClient(__import__("backend.app", fromlist=["app"]).app)
        response = client.get(f"/api/boards/reports/{report_id}/download")
        assert response.status_code == 200
        assert "report" in response.text
    finally:
        STORE.delete_session(session_id)
        STORE.delete_report(report_id)
        import shutil

        shutil.rmtree(SETTINGS.reports_dir / report_id, ignore_errors=True)


def test_report_rate_is_isolated_by_owner() -> None:
    from fastapi import HTTPException

    api_module._REPORT_RATE.clear()
    try:
        for _ in range(api_module._REPORT_RATE_LIMIT):
            api_module._check_report_rate("u_rate_a")
        with pytest.raises(HTTPException) as blocked:
            api_module._check_report_rate("u_rate_a")
        assert blocked.value.status_code == 429
        api_module._check_report_rate("u_rate_b")
    finally:
        api_module._REPORT_RATE.clear()


def test_boto3_is_pinned_below_checksum_change() -> None:
    from pathlib import Path

    requirements = Path("requirements.txt").read_text(encoding="utf-8")
    assert "boto3==1.35.0" in requirements
    assert "boto3>=1.35,<2.0" not in requirements
