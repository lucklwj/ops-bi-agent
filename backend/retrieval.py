"""Runtime resolution for optional retrieval scorers.

The default is the deterministic character-bigram implementation in
``examples.py``.  ``RETRIEVAL_SCORER=hybrid`` enables the built-in lexical +
OpenAI-compatible embedding scorer when ``EMBEDDING_PROVIDER`` and its key are
configured; any provider failure falls back to lexical.  Operators can also
plug a custom scorer with ``RETRIEVAL_SCORER=module:function``.  The function
must accept ``(question, candidate, terms)`` and return a numeric score.
"""

from __future__ import annotations

import importlib
import logging
import math
from threading import RLock
from typing import Any, Callable

from .config import SETTINGS, Settings
from .embeddings import EmbeddingClient
from .examples import score as lexical_score

LOG = logging.getLogger("bi.retrieval")

RetrievalScorer = Callable[[str, str, list[dict[str, Any]] | None], float]
_EMBEDDING_CLIENTS: dict[tuple[Any, ...], EmbeddingClient] = {}
_EMBEDDING_CLIENT_LOCK = RLock()


def _embedding_client(settings: Settings) -> EmbeddingClient:
    """Share one process-local vector cache across examples, notes and schema."""
    key = (
        settings.data_egress,
        settings.embedding_provider,
        settings.embedding_api_key,
        settings.embedding_base_url,
        settings.embedding_model,
        settings.embedding_timeout_seconds,
        settings.embedding_cache_size,
        settings.embedding_batch_size,
    )
    with _EMBEDDING_CLIENT_LOCK:
        client = _EMBEDDING_CLIENTS.get(key)
        if client is None:
            client = EmbeddingClient(settings)
            _EMBEDDING_CLIENTS[key] = client
        return client


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left or not right:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return max(0.0, min(1.0, dot / (left_norm * right_norm)))


class HybridScorer:
    """Combine character-bigram relevance with optional embedding similarity."""

    def __init__(
        self,
        embedder: EmbeddingClient,
        *,
        lexical: Callable[[str, str, list[dict[str, Any]] | None], float] = lexical_score,
        vector_weight: float = 0.5,
    ) -> None:
        self.embedder = embedder
        self.lexical = lexical
        self.vector_weight = max(0.0, min(1.0, float(vector_weight)))

    def score_many(
        self,
        question: str,
        candidates: list[str],
        terms: list[dict[str, Any]] | None = None,
    ) -> list[float]:
        if not candidates:
            return []
        lexical_scores = [self.lexical(question, candidate, terms) for candidate in candidates]
        vectors = self.embedder.embed([question, *candidates])
        if vectors is None or len(vectors) != len(candidates) + 1:
            return lexical_scores
        query_vector, candidate_vectors = vectors[0], vectors[1:]
        weight = self.vector_weight
        return [
            (1.0 - weight) * max(0.0, min(1.0, lexical))
            + weight * _cosine(query_vector, candidate_vector)
            for lexical, candidate_vector in zip(lexical_scores, candidate_vectors)
        ]

    def __call__(
        self,
        question: str,
        candidate: str,
        terms: list[dict[str, Any]] | None = None,
    ) -> float:
        return self.score_many(question, [candidate], terms)[0]


def resolve_retrieval_scorer(
    name: str | None = None,
    settings: Settings | None = None,
) -> RetrievalScorer | None:
    settings = settings or SETTINGS
    spec = (name if name is not None else settings.retrieval_scorer or "lexical").strip()
    normalized = spec.lower()
    if not spec or normalized in {"lexical", "default", "bigram"}:
        return None
    if normalized in {"hybrid", "embedding", "vector"}:
        if settings.data_egress == "strict":
            LOG.warning("embedding retrieval disabled in strict egress mode")
            return None
        embedder = _embedding_client(settings)
        if not embedder.available:
            LOG.warning(
                "RETRIEVAL_SCORER=%s but embedding provider is not configured; using lexical",
                spec,
            )
            return None
        return HybridScorer(
            embedder,
            vector_weight=1.0 if normalized in {"embedding", "vector"} else settings.hybrid_vector_weight,
        )
    if ":" not in spec:
        LOG.warning("invalid RETRIEVAL_SCORER %r; expected module:function", spec)
        return None
    module_name, _, attribute = spec.partition(":")
    module_name = module_name.strip()
    attribute = attribute.strip()
    if not module_name or not attribute:
        LOG.warning("invalid RETRIEVAL_SCORER %r; expected module:function", spec)
        return None
    try:
        module = importlib.import_module(module_name)
        scorer = getattr(module, attribute)
    except Exception:  # noqa: BLE001 - a broken plugin should not break every turn
        LOG.exception("could not load RETRIEVAL_SCORER %r", spec)
        return None
    if not callable(scorer):
        LOG.warning("RETRIEVAL_SCORER %r is not callable", spec)
        return None
    return scorer
