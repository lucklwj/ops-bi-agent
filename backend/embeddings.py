"""Optional OpenAI-compatible embedding client for hybrid retrieval.

Embeddings are opt-in (``EMBEDDING_PROVIDER`` defaults to ``disabled``).  The
client is deliberately fail-open: any provider error or missing key makes the
caller fall back to the deterministic lexical scorer, so a retrieval experiment
can never block a query.  Strict data-egress mode never sends texts to a
provider.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from threading import RLock
from typing import Any

from .config import SETTINGS, Settings

LOG = logging.getLogger("bi.embeddings")

OPENAI_COMPATIBLE_PROVIDERS = {
    "openai",
    "openai-compatible",
    "openai_compatible",
    "auto",
}
MAX_EMBEDDING_CHARS = 4000


class EmbeddingClient:
    def __init__(self, settings: Settings = SETTINGS, *, client: Any | None = None) -> None:
        self.settings = settings
        self._client = client
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = RLock()
        self._failed_until = 0.0

    @property
    def available(self) -> bool:
        provider = (self.settings.embedding_provider or "").strip().lower()
        return (
            provider in OPENAI_COMPATIBLE_PROVIDERS
            and bool(self.settings.embedding_api_key)
            and self.settings.data_egress != "strict"
        )

    def _provider_client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self.settings.embedding_api_key,
                base_url=self.settings.embedding_base_url,
                timeout=self.settings.embedding_timeout_seconds,
                max_retries=0,
            )
        return self._client

    def _remember(self, text: str, vector: list[float]) -> None:
        self._cache[text] = vector
        self._cache.move_to_end(text)
        while len(self._cache) > max(1, self.settings.embedding_cache_size):
            self._cache.popitem(last=False)

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Return vectors in input order, or None when the provider is unavailable."""
        if not texts:
            return []
        if not self.available:
            return None
        with self._lock:
            now = time.monotonic()
            if now < self._failed_until:
                return None
            normalized = [str(text or "")[:MAX_EMBEDDING_CHARS] for text in texts]
            unique = list(dict.fromkeys(normalized))
            missing = [text for text in unique if text not in self._cache]
            batch_size = max(1, self.settings.embedding_batch_size)
            try:
                client = self._provider_client()
                for start in range(0, len(missing), batch_size):
                    batch = missing[start : start + batch_size]
                    response = client.embeddings.create(
                        model=self.settings.embedding_model,
                        input=batch,
                    )
                    items = sorted(
                        getattr(response, "data", []),
                        key=lambda item: getattr(item, "index", 0),
                    )
                    if len(items) != len(batch):
                        raise RuntimeError(
                            f"embedding count mismatch: {len(items)} != {len(batch)}"
                        )
                    for text, item in zip(batch, items):
                        vector = [float(value) for value in item.embedding]
                        if not vector:
                            raise RuntimeError("embedding provider returned an empty vector")
                        self._remember(text, vector)
                return [list(self._cache[text]) for text in normalized]
            except Exception:  # noqa: BLE001 - retrieval must fail open
                LOG.warning(
                    "embedding request failed; falling back to lexical retrieval",
                    exc_info=True,
                )
                # Avoid hammering a broken endpoint for every candidate in this turn.
                self._failed_until = time.monotonic() + 60.0
                return None
