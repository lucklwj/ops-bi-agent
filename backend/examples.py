"""Deterministic retrieval for owner-approved planner examples.

With tens of reviewed examples, character bigram overlap over the owner's own
questions is explainable and cheap.  The scorer seam also accepts the optional
hybrid lexical + embedding scorer from ``retrieval.py``; strict egress mode
forces the local lexical path.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .models import MetricRef
from .store import Store

MIN_SCORE = 0.16
DEFAULT_LIMIT = 2
DEFAULT_NOTE_LIMIT = 1
RetrievalScorer = Callable[[str, str, list[dict[str, Any]] | None], float]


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


def _score_many(
    scorer: RetrievalScorer,
    question: str,
    candidates: list[str],
    terms: list[dict[str, Any]] | None,
) -> list[float]:
    batched = getattr(scorer, "score_many", None)
    if callable(batched):
        values = batched(question, candidates, terms)
        if len(values) != len(candidates):
            raise ValueError("retrieval scorer returned the wrong number of scores")
        return [float(value) for value in values]
    return [float(scorer(question, candidate, terms)) for candidate in candidates]


def retrieve_examples(
    store: Store,
    owner_id: str,
    dataset_id: str,
    question: str,
    *,
    metrics: dict[str, MetricRef] | None = None,
    terms: list[dict[str, Any]] | None = None,
    limit: int = DEFAULT_LIMIT,
    scorer: RetrievalScorer | None = None,
) -> list[dict[str, Any]]:
    # ``scorer`` is the pluggable seam for a future lexical+vector hybrid; the
    # default remains deterministic character-bigram scoring.
    scorer = scorer or score
    candidates: list[tuple[str, dict[str, Any]]] = []
    for item in store.list_examples(owner_id, dataset_id, "approved"):
        spec = item.get("spec")
        if not isinstance(spec, dict):
            continue
        if metrics is not None:
            ids = spec.get("metrics") or []
            if not isinstance(ids, list) or any(metric_id not in metrics for metric_id in ids):
                continue
        candidates.append((str(item.get("question") or ""), item))
    if not candidates:
        return []
    values = _score_many(scorer, question, [text for text, _ in candidates], terms)
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for value, (_, item) in zip(values, candidates):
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


def retrieve_planner_notes(
    store: Store,
    owner_id: str,
    dataset_id: str,
    question: str,
    *,
    terms: list[dict[str, Any]] | None = None,
    limit: int = DEFAULT_NOTE_LIMIT,
    scorer: RetrievalScorer | None = None,
) -> list[dict[str, Any]]:
    """Return only owner-approved negative-memory reminders for this dataset."""
    scorer = scorer or score
    items = store.list_planner_notes(owner_id, dataset_id, "approved")
    if not items:
        return []
    values = _score_many(
        scorer,
        question,
        [str(item.get("question") or "") for item in items],
        terms,
    )
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for value, item in zip(values, items):
        if value < MIN_SCORE:
            continue
        scored.append((value, str(item.get("note_id") or ""), item))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        {
            "question": item["question"],
            "reason": item.get("reason"),
            "error_code": item.get("error_code"),
            "error_message": item.get("error_message"),
            # A down-vote note contains the *bad* plan.  Keep it as an anti-
            # example, never as a corrected spec for the model to copy.
            "spec_role": item.get("spec_role"),
            "spec": None if item.get("spec_role") == "bad_example" else item.get("spec"),
            "note": item.get("note"),
        }
        for _, _, item in scored[: max(1, min(limit, 3))]
    ]
