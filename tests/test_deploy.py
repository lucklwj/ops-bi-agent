"""Deployment primitives: auth, owner isolation, TOS abstraction and backups."""

from __future__ import annotations

import sqlite3
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

from backend.auth import issue_token, owner_for_code, verify_token
from backend.bootstrap import restore_database, restore_prepared_data
from backend.config import SETTINGS, Settings
from backend.persistence import BackupService
from backend.storage import LocalStorage, S3Storage, StorageError
from backend.store import STORE
from backend import upload_service
from backend.uploads import load_upload, save_upload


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
