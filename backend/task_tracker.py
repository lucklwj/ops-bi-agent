"""Small in-flight task tracker used by background workers and tests."""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager


class TaskTracker:
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._active: dict[str, int] = {}
        self._total = 0

    @contextmanager
    def track(self, name: str = "task"):
        with self._condition:
            self._active[name] = self._active.get(name, 0) + 1
            self._total += 1
        try:
            yield
        finally:
            with self._condition:
                self._total -= 1
                remaining = self._active.get(name, 0) - 1
                if remaining > 0:
                    self._active[name] = remaining
                else:
                    self._active.pop(name, None)
                if self._total <= 0:
                    self._condition.notify_all()

    @property
    def total(self) -> int:
        with self._condition:
            return self._total

    def snapshot(self) -> dict[str, int]:
        with self._condition:
            return dict(self._active)

    def wait(self, timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._total > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


def wait_for_background_tasks(timeout: float = 30.0) -> tuple[bool, dict[str, int]]:
    """Wait for upload/project/update, report and inspection lanes to drain."""
    from .inspection_service import INSPECTION_TASKS
    from .report_service import REPORT_TASKS
    from .upload_service import UPLOAD_TASKS

    deadline = time.monotonic() + timeout
    snapshots: dict[str, int] = {}
    for label, tracker in (
        ("upload", UPLOAD_TASKS),
        ("report", REPORT_TASKS),
        ("inspection", INSPECTION_TASKS),
    ):
        remaining = max(0.0, deadline - time.monotonic())
        if not tracker.wait(remaining):
            snapshots[label] = tracker.total
    total = sum(snapshots.values())
    return total == 0, snapshots
