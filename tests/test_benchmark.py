"""Golden benchmark harness tests (offline, no model calls)."""

from __future__ import annotations

import pytest

from backend.metadata import DatasetRegistry
from backend.models import ResultSet
from scripts import benchmark


def test_golden_corpus_shape_and_validate():
    cases = benchmark._load_cases()
    assert 30 <= len(cases) <= 60
    assert {case["expected"] for case in cases} >= {"answer", "capability", "clarify"}
    assert {case["category"] for case in cases} >= {"trend", "filter", "rfm", "cohort", "trap"}
    registry = DatasetRegistry()
    builtin_cases = [case for case in cases if not case.get("fixture")]
    if not all(registry.get(case["dataset"]).ready for case in builtin_cases):
        pytest.skip("prepared datasets not present")
    report = benchmark.validate(cases, registry)
    assert report["ok"], report["failures"]


def test_result_equivalence_handles_order_tolerance_and_nulls():
    reference = ResultSet(columns=["country", "gmv"], rows=[["UK", 1.0], ["FR", 2.0]], row_count=2)
    assert benchmark._same_result(["gmv", "country"], [[1.0000001, "UK"], [2.0, "FR"]], reference)
    assert benchmark._same_result(["country", "gmv"], [["FR", 2.0], ["UK", 1.0]], reference)
    assert benchmark._same_result(
        ["country", "gmv"], [["UK", 1.0], ["FR", 2.0]], reference, ordered=True
    )
    assert not benchmark._same_result(
        ["country", "gmv"], [["FR", 2.0], ["UK", 1.0]], reference, ordered=True
    )
    assert not benchmark._same_result(["country", "gmv"], [["UK", 1.0]], reference)
    null_ref = ResultSet(columns=["a"], rows=[[None]], row_count=1)
    assert benchmark._same_result(["a"], [[None]], null_ref)
