"""Deterministic retrieval for owner-approved planner examples.

P1 deliberately avoids an embedding service: with tens of reviewed examples,
character bigram overlap over the owner's own questions is explainable, cheap
and has no data-egress dependency. The interface is isolated so a vector
retriever can replace it later.
"""

from __future__ import annotations

import re
from typing import Any

from .models import MetricRef
from .store import Store

MIN_SCORE = 0.16
DEFAULT_LIMIT = 2


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _bigrams(text: str) -> set[str]:
    value = _norm(text)
    if len(value) < 2:
        return {value} if value else set()
    return {value[index : index + 2] for index in range(len(value) - 1)}


def score(question: str, candidate: str, terms: list[dict[str, Any]] | None = None) -> float:
    left = _bigrams(question)
    right = _bigrams(candidate)
    if not left or not right:
        base = 0.0
    else:
        base = 2 * len(left & right) / (len(left) + len(right))
    if terms:
        normalized = _norm(question)
        hits = sum(1 for term in terms if term.get("term") and _norm(term["term"]) in normalized)
        base += min(0.2, 0.05 * hits)
    return base


def retrieve_examples(
    store: Store,
    owner_id: str,
    dataset_id: str,
    question: str,
    *,
    metrics: dict[str, MetricRef] | None = None,
    terms: list[dict[str, Any]] | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[dict[str, Any]]:
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for item in store.list_examples(owner_id, dataset_id, "approved"):
        spec = item.get("spec")
        if not isinstance(spec, dict):
            continue
        if metrics is not None:
            ids = spec.get("metrics") or []
            if not isinstance(ids, list) or any(metric_id not in metrics for metric_id in ids):
                continue
        value = score(question, str(item.get("question") or ""), terms)
        if value < MIN_SCORE:
            continue
        scored.append((value, str(item.get("example_id") or ""), item))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        {
            "question": item["question"],
            "spec": item["spec"],
            "assumptions": (item["spec"] or {}).get("assumptions", []),
        }
        for _, _, item in scored[: max(1, min(limit, 3))]
    ]
