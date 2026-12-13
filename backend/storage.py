"""Object-storage abstraction for TOS and local development.

TOS exposes an S3-compatible endpoint. Production uses ``S3Storage``; tests and
local development use ``LocalStorage`` or a fake implementing the same methods.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Protocol

from .config import SETTINGS, Settings


class StorageError(RuntimeError):
    pass


class Storage(Protocol):
    def upload_file(self, local_path: Path, key: str, *, content_type: str | None = None) -> None: ...
    def download_file(self, key: str, local_path: Path) -> None: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str: ...


class LocalStorage:
    """Dev-only storage rooted under DATA_DIR/object-store."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        relative = Path(key.replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise StorageError("invalid storage key")
        return self.root / relative

    def upload_file(self, local_path: Path, key: str, *, content_type: str | None = None) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path, target)

    def download_file(self, key: str, local_path: Path) -> None:
        source = self._path(key)
        if not source.is_file():
            raise FileNotFoundError(key)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, local_path)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str:
        raise StorageError("local storage does not support presigned uploads")


class S3Storage:
    """S3-compatible TOS client (signature v4, virtual-host addressing)."""

    def __init__(self, settings: Settings) -> None:
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - deployment dependency
            raise StorageError("boto3 is required for STORAGE_PROVIDER=s3") from exc
        self.bucket = settings.s3_bucket
        self.prefix = settings.s3_prefix.strip("/")
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "virtual"},
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )

    def _key(self, key: str) -> str:
        clean = key.strip("/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def upload_file(self, local_path: Path, key: str, *, content_type: str | None = None) -> None:
        extra: dict[str, Any] = {}
        if content_type:
            extra["ContentType"] = content_type
        self.client.upload_file(str(local_path), self.bucket, self._key(key), ExtraArgs=extra)

    def download_file(self, key: str, local_path: Path) -> None:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, self._key(key), str(local_path))

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._key(key))

    def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str:
        return self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": self._key(key), "ContentType": content_type},
            ExpiresIn=max(60, min(expires_in, 3600)),
        )


_STORAGE: Storage | None = None


def get_storage(settings: Settings = SETTINGS) -> Storage:
    global _STORAGE
    if _STORAGE is None:
        if settings.storage_provider == "local":
            _STORAGE = LocalStorage(settings.data_dir / "object-store")
        else:
            _STORAGE = S3Storage(settings)
    return _STORAGE


def reset_storage() -> None:
    """Test hook: clear the cached client after monkeypatching settings/storage."""
    global _STORAGE
    _STORAGE = None


def storage_enabled(settings: Settings = SETTINGS) -> bool:
    return settings.storage_provider != "local"
