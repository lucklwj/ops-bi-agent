"""Runtime resolution for optional retrieval scorers.

The default is the deterministic character-bigram implementation in
``examples.py``.  Operators can plug a hybrid/vector scorer without editing
the agent by setting ``RETRIEVAL_SCORER=module:function``.  The function must
accept ``(question, candidate, terms)`` and return a numeric score.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any, Callable

from .config import SETTINGS

LOG = logging.getLogger("bi.retrieval")

RetrievalScorer = Callable[[str, str, list[dict[str, Any]] | None], float]


def resolve_retrieval_scorer(name: str | None = None) -> RetrievalScorer | None:
    spec = (name if name is not None else SETTINGS.retrieval_scorer or "lexical").strip()
    if not spec or spec.lower() in {"lexical", "default", "bigram"}:
        return None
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
