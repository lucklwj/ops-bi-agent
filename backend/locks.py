"""Per-dataset re-entrant locks for session handles and project view rebuilds."""

from __future__ import annotations

import threading

_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


def dataset_lock(dataset_id: str) -> threading.RLock:
    """Return the process-wide lock for one dataset/project.

    RLock is intentional: chat acquires it around session loading, and
    ``_load_session`` may acquire it again. Project relation rebuilds hold the
    same lock through the DuckDB file swap so no new read-only handle can race
    in between eviction and ``os.replace``.
    """
    with _GUARD:
        return _LOCKS.setdefault(dataset_id, threading.RLock())
