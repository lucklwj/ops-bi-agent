"""Offline tests for the optional embedding/hybrid retrieval path."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from backend.config import SETTINGS
from backend.embeddings import EmbeddingClient
from backend.examples import _score_many as example_score_many
from backend.examples import retrieve_examples
from backend.metadata import describe_meta
from backend.models import DatasetMeta
from backend.retrieval import HybridScorer, resolve_retrieval_scorer
from backend.store import Store


class _FakeEmbeddings:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail

    def create(self, *, model, input):  # noqa: A002 - mimics OpenAI SDK
        self.calls.append(list(input))
        if self.fail:
            raise RuntimeError("embedding endpoint down")
        data = []
        for index, text in enumerate(input):
            if text == "query":
                vector = [1.0, 0.0]
            elif "similar" in text:
                vector = [1.0, 0.0]
            else:
                vector = [0.0, 1.0]
            data.append(SimpleNamespace(index=index, embedding=vector))
        return SimpleNamespace(data=data)


def _fake_client(embeddings: _FakeEmbeddings) -> SimpleNamespace:
    return SimpleNamespace(embeddings=embeddings)


def test_embedding_client_batches_caches_and_falls_back():
    settings = replace(
        SETTINGS,
        data_egress="relaxed",
        embedding_provider="openai",
        embedding_api_key="test-key",
        embedding_batch_size=2,
        embedding_cache_size=8,
    )
    fake = _FakeEmbeddings()
    client = EmbeddingClient(settings, client=_fake_client(fake))
    first = client.embed(["query", "similar", "query"])
    assert first is not None
    assert len(first) == 3
    assert fake.calls == [["query", "similar"]]
    assert client.embed(["similar", "query"]) == [first[1], first[0]]
    assert len(fake.calls) == 1

    broken = EmbeddingClient(settings, client=_fake_client(_FakeEmbeddings(fail=True)))
    assert broken.embed(["query"]) is None
    assert broken.embed(["query"]) is None
    assert client.embed([]) == []

    strict = replace(settings, data_egress="strict")
    strict_client = EmbeddingClient(strict, client=_fake_client(_FakeEmbeddings()))
    assert strict_client.available is False
    assert strict_client.embed(["query"]) is None


def test_hybrid_scorer_uses_batch_vectors_and_falls_back_to_lexical():
    embedder = EmbeddingClient(
        replace(
            SETTINGS,
            data_egress="relaxed",
            embedding_provider="openai",
            embedding_api_key="test-key",
        ),
        client=_fake_client(_FakeEmbeddings()),
    )
    scorer = HybridScorer(embedder, vector_weight=0.5)
    scores = scorer.score_many("query", ["similar", "different"])
    assert scores[0] > scores[1]
    assert scorer("query", "similar") == scores[0]

    class Broken:
        def embed(self, _texts):
            return None

    fallback = HybridScorer(Broken(), vector_weight=0.5)
    assert fallback.score_many("query", ["similar", "different"]) == [
        fallback.lexical("query", "similar", None),
        fallback.lexical("query", "different", None),
    ]


def test_hybrid_resolver_requires_non_strict_configured_provider():
    hybrid_ready = replace(
        SETTINGS,
        data_egress="relaxed",
        embedding_provider="openai",
        embedding_api_key="test-key",
    )
    assert resolve_retrieval_scorer("hybrid", hybrid_ready) is not None
    strict = replace(hybrid_ready, data_egress="strict")
    assert resolve_retrieval_scorer("hybrid", strict) is None
    disabled = replace(hybrid_ready, embedding_provider="disabled")
    assert resolve_retrieval_scorer("hybrid", disabled) is None


def test_retrieve_examples_uses_batch_scorer_when_available(tmp_path):
    store = Store(tmp_path / "examples.db")
    spec = {"intent": "kpi", "source": "upload", "metrics": ["sum_amount"]}
    store.add_example_candidate("owner", "ds", "turn-1", "本月销售", spec)
    store.add_example_candidate("owner", "ds", "turn-2", "利润", spec)
    for item in store.list_examples("owner", "ds", "pending"):
        store.set_example_status(item["example_id"], "owner", "approved")

    class BatchScorer:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def score_many(self, _question, candidates, _terms=None):
            self.calls.append(list(candidates))
            return [0.9 if "销售" in candidate else 0.1 for candidate in candidates]

    scorer = BatchScorer()
    found = retrieve_examples(store, "owner", "ds", "销售", scorer=scorer)
    assert len(found) == 1
    assert found[0]["question"] == "本月销售"
    assert scorer.calls == [["本月销售", "利润"]]
    assert example_score_many(scorer, "q", ["销售", "利润"], None) == [0.9, 0.1]
    store.close()


def test_metadata_uses_batch_scorer():
    columns = [
        {"name": "special_column", "label": "特殊字段", "type": "VARCHAR"},
        *[
            {"name": f"extra_{index}", "label": f"附加{index}", "type": "VARCHAR"}
            for index in range(45)
        ],
    ]
    meta = DatasetMeta(
        id="wide",
        name="wide",
        table="upload",
        columns=columns,
        time_field="",
        ready=True,
    )

    class BatchScorer:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def score_many(self, _question, candidates, _terms=None):
            self.calls.append(list(candidates))
            return [1.0 if "special_column" in candidate else 0.0 for candidate in candidates]

    scorer = BatchScorer()
    text = describe_meta(
        meta,
        {},
        replace(SETTINGS, data_egress="relaxed"),
        question="xx",
        scorer=scorer,
    )
    assert "special_column" in text
    assert scorer.calls and len(scorer.calls[0]) == 46
