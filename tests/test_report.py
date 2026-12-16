"""Tests for HTML brief exports, PNG validation, grounded synthesis, and comprehensive board reports."""

from __future__ import annotations

import base64
import json
import struct
import threading
import time
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend import api as api_module
from backend.api import get_state
from backend.app import app
from backend.config import SETTINGS, Settings
from backend.llm import DeepSeekLLM, MockLLM, report_payload
from backend.models import CardNarrative, ReportDiagnosis, ReportRecommendations, ReportSynthesis
from backend.prompt_loader import load_prompt
from backend.report import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_DIMENSION,
    render_board_report_html,
    render_card_brief_html,
    validate_png_data_url,
)
from backend.report_service import _synthesize, normalize_report_payload
from backend.schemas import BoardReportRequest
from backend.store import STORE
from backend.validate import strip_ungrounded_report


def _make_png_data_url() -> str:
    """Create a valid minimal 1x1 RGB PNG data URL."""

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00\xff\x00\x00"
    idat = zlib.compress(raw_scanline)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


def _sample_cards() -> list[dict]:
    return [
        {
            "card_id": "card_region_01",
            "title": "各战区成交额与逾期率",
            "dataset_id": "credit_ops",
            "dataset_name": "分期信贷经营数据",
            "spec": {"title": "各战区成交额与逾期率"},
            "sql": "SELECT region, SUM(gmv) AS gmv, AVG(overdue_rate) AS overdue_rate FROM loans GROUP BY region",
            "chart": {
                "type": "bar",
                "title": "各战区成交额与逾期率",
                "x": "region",
                "y": ["gmv", "overdue_rate"],
                "labels": {"region": "战区", "gmv": "成交额", "overdue_rate": "逾期率"},
                "number_format": {"gmv": "currency_cny", "overdue_rate": "percent"},
                "note": "统计周期：2026-08",
            },
            "result": {
                "columns": ["region", "gmv", "overdue_rate"],
                "rows": [
                    ["东部战区", 57006694, 0.0172],
                    ["南部战区", 19702075, 0.0255],
                    ["北部战区", 7044180, 0.0265],
                ],
                "row_count": 3,
                "truncated": False,
                "elapsed_ms": 12,
            },
            "insight": {
                "headline": "东部战区贡献 58.65% 成交额，北部战区逾期率最高为 2.65%。",
                "facts": [{"text": "东部战区成交额 57,006,694 元，逾期率 1.72%。", "refs": []}],
                "hypotheses": [],
                "bullets": [{"text": "南部战区成交额 19,702,075 元。", "refs": []}],
                "caveats": ["数据仅覆盖 2026-08 账期，不含次月提前结清调整。"],
                "next_suggestions": [],
                "generated_by": "mock",
            },
        },
        {
            "card_id": "card_kpi_02",
            "title": "整体放款核心指标",
            "dataset_id": "credit_ops",
            "dataset_name": "分期信贷经营数据",
            "spec": {"title": "整体放款核心指标"},
            "sql": "SELECT 83752949 AS total_gmv, 0.3074 AS conv_rate",
            "chart": {
                "type": "kpi",
                "title": "整体放款核心指标",
                "y": ["total_gmv", "conv_rate"],
                "labels": {"total_gmv": "总成交额", "conv_rate": "整体转化率"},
                "number_format": {"total_gmv": "currency_cny", "conv_rate": "percent"},
                "note": "统计周期：2026-08",
            },
            "result": {
                "columns": ["total_gmv", "conv_rate"],
                "rows": [[83752949, 0.3074]],
                "row_count": 1,
                "truncated": False,
                "elapsed_ms": 8,
            },
            "insight": {
                "headline": "整体总成交额 83,752,949 元，转化率 30.74%。",
                "facts": [],
                "hypotheses": [],
                "bullets": [],
                "caveats": [],
                "next_suggestions": [],
                "generated_by": "mock",
            },
        },
    ]


def test_report_prompt_and_mock_synthesis() -> None:
    prompt_text = load_prompt("report")
    assert "card_narratives" in prompt_text
    assert "recommendations" in prompt_text
    assert "existing_insight.facts" in prompt_text

    cards = _sample_cards()
    result = MockLLM().write_report(cards, title="月度诊断")
    synthesis = ReportSynthesis(**result.data, generated_by="mock")
    assert len(synthesis.card_narratives) == 2
    assert synthesis.recommendations.short_term


def test_deepseek_write_report_strict_egress_no_raw_rows() -> None:
    cards = _sample_cards()
    payload = report_payload(cards, title="战区复盘", include_rows=False)
    assert payload["report_title"] == "战区复盘"
    for card_item in payload["cards"]:
        assert card_item["rows"] == []
        assert card_item["existing_insight"] == {"headline": "", "facts": [], "caveats": []}

    captured_messages: list[dict] = []

    class _FakeCompletions:
        def create(self, **kwargs):
            captured_messages.extend(kwargs["messages"])
            fake_json = {
                "overview_lead": "基于各战区成交额与逾期率分析，东部战区保持规模优势。",
                "overview_summary": "东部战区成交额 57,006,694 元。",
                "overall_judgement": "需平衡放款规模与逾期率控制。",
                "card_narratives": [
                    {
                        "card_id": "card_region_01",
                        "narrative": "东部战区成交额 57,006,694 元，北部战区逾期率 2.65%。",
                    }
                ],
                "diagnoses": [{"title": "区域风险分化", "detail": "北部战区逾期率 2.65% 高于东部 1.72%。"}],
                "warnings": ["数据仅覆盖 2026-08 账期。"],
                "recommendations": {
                    "short_term": ["优先收紧北部战区新增高风险客群。"],
                    "mid_term": ["建立战区级转化与逾期双指标考核。"],
                    "long_term": ["完善分期信贷全生命周期风险定价模型。"],
                },
                "closing": "建议以风险调整后收益为核心推进季度复盘。",
            }
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(fake_json, ensure_ascii=False)))]
            )

    llm = DeepSeekLLM(Settings(llm_provider="deepseek", llm_api_key="test-key", data_egress="strict"))
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))

    result = llm.write_report(cards, title="战区复盘")
    synthesis = ReportSynthesis(**result.data, generated_by="deepseek")
    assert synthesis.diagnoses[0].title == "区域风险分化"
    sent_payload = json.loads(captured_messages[-1]["content"])
    assert all(item["rows"] == [] for item in sent_payload["cards"])


def test_strip_ungrounded_report_drops_fabricated_numbers() -> None:
    cards = _sample_cards()
    synthesis = ReportSynthesis(
        overview_lead="东部战区成交额 57,006,694 元。某虚假门店暴涨 99.99%。",
        overview_summary="总成交额 83,752,949 元。",
        overall_judgement="虚构利润率 77.77% 需要忽略。",
        card_narratives=[
            CardNarrative(
                card_id="card_region_01",
                narrative="东部战区成交额 57,006,694 元。虚构指标增长 88.88%。",
            )
        ],
        diagnoses=[
            ReportDiagnosis(title="真实风险差异", detail="北部战区逾期率 2.65% 高于东部 1.72%。"),
            ReportDiagnosis(title="虚假问题 66.66%", detail="神秘渠道违约率高达 66.66%。"),
            ReportDiagnosis(title="无数字标题保留", detail="但此处编造 66.66%。"),
        ],
        warnings=["数据覆盖 2026-08。", "虚构违约暴增 55.55%。"],
        recommendations=ReportRecommendations(
            short_term=["聚焦东部与南部战区复盘。", "补贴 44.44% 折扣。"],
            mid_term=["优化审批流。"],
            long_term=[],
        ),
        closing="持续复盘。预计带来 33.33% 提升。",
        generated_by="llm",
    )

    cleaned = strip_ungrounded_report(synthesis, cards)
    assert "99.99%" not in cleaned.overview_lead
    assert "57,006,694" in cleaned.overview_lead
    assert "77.77%" not in cleaned.overall_judgement
    assert "88.88%" not in cleaned.card_narratives[0].narrative
    assert [d.title for d in cleaned.diagnoses] == ["真实风险差异", "无数字标题保留"]
    assert cleaned.diagnoses[1].detail == ""
    assert cleaned.warnings == [
        "数据覆盖 2026-08。",
        "部分综合摘要语句因数字无法回溯到所选看板结果集，已被自动移除",
    ]
    assert cleaned.recommendations.short_term == ["聚焦东部与南部战区复盘。"]
    assert "33.33%" not in cleaned.closing


def test_validate_png_data_url() -> None:
    valid = _make_png_data_url()
    normalized = validate_png_data_url(valid)
    assert normalized is not None
    assert normalized.startswith("data:image/png;base64,")

    assert validate_png_data_url(None) is None
    assert validate_png_data_url("data:image/svg+xml,<svg></svg>") is None
    assert validate_png_data_url("data:image/png;base64,not-valid-base64!!!") is None
    fake_bytes = base64.b64encode(b"NOT_A_PNG_FILE").decode("ascii")
    assert validate_png_data_url(f"data:image/png;base64,{fake_bytes}") is None

    oversized_b64 = "A" * (MAX_IMAGE_BYTES * 4 // 3 + 128)
    assert validate_png_data_url(f"data:image/png;base64,{oversized_b64}") is None

    # A valid header with an excessive dimension must be rejected even though
    # the payload itself is tiny.
    huge_header = b"\x89PNG\r\n\x1a\n" + struct.pack("!I", 13) + b"IHDR"
    huge_header += struct.pack("!IIBBBBB", MAX_IMAGE_DIMENSION + 1, 1, 8, 2, 0, 0, 0)
    huge_b64 = base64.b64encode(huge_header).decode("ascii")
    assert validate_png_data_url(f"data:image/png;base64,{huge_b64}") is None


def test_normalize_report_payload_and_strict_synthesis() -> None:
    normalized = normalize_report_payload(
        {
            "overview_lead": None,
            "overview_summary": "摘要",
            "card_narratives": ["ignored", {"card_id": "a", "narrative": "解读"}],
            "diagnoses": ["口径问题"],
            "warnings": "单条预警",
            "recommendations": {"short_term": "动作一", "mid_term": ["动作二"]},
        }
    )
    synthesis = ReportSynthesis(**normalized)
    assert synthesis.overview_lead == ""
    assert synthesis.card_narratives[0].card_id == "a"
    assert synthesis.diagnoses[0].title == "口径问题"
    assert synthesis.recommendations.short_term == ["动作一"]
    assert synthesis.recommendations.mid_term == ["动作二"]

    class _BombLLM:
        def write_report(self, *args, **kwargs):
            raise AssertionError("strict egress must not call the remote model")

    original = SETTINGS.data_egress
    object.__setattr__(SETTINGS, "data_egress", "strict")
    try:
        strict, model, *_ = _synthesize(_sample_cards(), "严格模式", _BombLLM())
        custom, custom_model, *_ = _synthesize(
            _sample_cards(),
            "自定义严格设置",
            _BombLLM(),
            Settings(data_egress="strict"),
        )
    finally:
        object.__setattr__(SETTINGS, "data_egress", original)
    assert model == "local"
    assert custom_model == "local"
    assert strict.card_narratives
    assert custom.card_narratives
    assert strict.generated_by == "local"


def test_report_store_transitions_and_stale_status() -> None:
    report_id = "test-transition-report"
    STORE.create_report(
        {
            "report_id": report_id,
            "client_request_id": "test-transition-request",
            "status": "queued",
            "card_ids": [],
            "title": "transition",
            "images_dir": str(SETTINGS.reports_dir / report_id / "images"),
        }
    )
    try:
        assert STORE.start_report(report_id) is True
        assert STORE.start_report(report_id) is False
        assert STORE.cancel_report(report_id) is True
        assert STORE.complete_report(
            report_id, result_path=str(SETTINGS.reports_dir / report_id / "report.html")
        ) is False
        assert STORE.get_report(report_id)["status"] == "cancelled"

        ok_id = "test-stale-report"
        STORE.create_report(
            {
                "report_id": ok_id,
                "client_request_id": "test-stale-request",
                "status": "ok",
                "card_ids": [],
                "title": "stale",
                "images_dir": str(SETTINGS.reports_dir / ok_id / "images"),
                "result_path": str(SETTINGS.reports_dir / ok_id / "missing.html"),
            }
        )
        client = TestClient(app)
        stale = client.get(f"/api/boards/reports/{ok_id}")
        assert stale.status_code == 200
        assert stale.json()["status"] == "error"
        assert stale.json()["download_url"] is None
        assert STORE.get_report(ok_id)["status"] == "error"
        STORE.delete_report(ok_id)
    finally:
        STORE.delete_report(report_id)


def test_invalid_report_requests_do_not_consume_rate_limit() -> None:
    client = TestClient(app)
    api_module._REPORT_RATE.clear()
    for _ in range(6):
        response = client.post(
            "/api/boards/reports",
            json={"card_ids": ["does-not-exist"], "client_request_id": None},
        )
        assert response.status_code == 404
    assert not api_module._REPORT_RATE.get("testclient")

    card_id = STORE.add_card(_sample_cards()[0])
    try:
        response = client.post("/api/boards/reports", json={"card_ids": [card_id]})
        assert response.status_code == 202
    finally:
        STORE.delete_card(card_id)
        api_module._REPORT_RATE.clear()


def test_report_request_bounds_and_store_schema() -> None:
    cards = _sample_cards()
    with pytest.raises(ValueError):
        BoardReportRequest(card_ids=[cards[0]["card_id"]] * 2)
    with pytest.raises(ValueError):
        BoardReportRequest(
            card_ids=[cards[0]["card_id"]],
            images={f"k{index}": "data:image/png;base64,AA==" for index in range(21)},
        )
    with pytest.raises(ValueError):
        BoardReportRequest(card_ids=[cards[0]["card_id"]], title="x" * 101)

    columns = {row[1] for row in STORE.execute("PRAGMA table_info(reports)")}
    assert {"report_id", "status", "card_ids", "result_path", "tokens_in"} <= columns


def test_render_card_brief_vs_board_report_html() -> None:
    cards = _sample_cards()
    png = _make_png_data_url()

    # Single-card brief must stay lightweight: no cover page or formal chapter numbering, HTML-escaped.
    card_xss = dict(cards[0])
    card_xss["title"] = '<script>alert("xss")</script>'
    brief_html = render_card_brief_html(card_xss, image=png)
    assert 'class="cover-page"' not in brief_html
    assert "一、" not in brief_html
    assert "<script>alert" not in brief_html
    assert "&lt;script&gt;alert" in brief_html
    assert png in brief_html

    # Multi-board report follows formal structure with cover, Chinese chapters, 图 1 caption, and embedded PNG.
    raw = MockLLM().write_report(cards, title="分期信贷综合报告")
    synthesis = ReportSynthesis(**raw.data, generated_by="mock")
    report_html = render_board_report_html(
        cards,
        synthesis,
        title="分期信贷综合报告",
        subtitle="8月复盘",
        scenario="经营汇报",
        images={"card_region_01": png},
    )
    assert 'class="cover-page"' in report_html
    assert "分期信贷综合报告" in report_html
    assert "一、" in report_html and "报告概述" in report_html
    assert "二、" in report_html and "整体经营概况" in report_html
    assert "2.1 核心指标总览" in report_html
    assert "图 1" in report_html
    assert png in report_html
    assert "<details" in report_html
    assert 'class="dataset-divider"' in report_html
    assert "分期信贷经营数据" in report_html


def test_board_report_groups_chapters_by_dataset() -> None:
    cards = _sample_cards()
    cards[1] = {
        **cards[1],
        "dataset_id": "customer_data",
        "dataset_name": "客户经营数据",
    }
    raw = MockLLM().write_report(cards, title="多数据集报告")
    synthesis = ReportSynthesis(**raw.data, generated_by="mock")
    report_html = render_board_report_html(cards, synthesis, title="多数据集报告")
    assert report_html.count('class="dataset-divider"') == 2
    assert report_html.index("分期信贷经营数据") < report_html.index("客户经营数据")


def test_report_image_keys_are_bound_to_issued_draft(monkeypatch):
    class FakeStorage:
        def __init__(self) -> None:
            self.objects: dict[str, bytes] = {}

        def presign_put(self, key: str, *, content_type: str, expires_in: int = 900) -> str:
            return f"https://tos.fake/{key}"

        def download_file(self, key: str, local_path) -> None:
            Path(local_path).write_bytes(self.objects[key])

        def delete(self, key: str) -> None:
            self.objects.pop(key, None)

    storage = FakeStorage()
    monkeypatch.setattr(api_module, "storage_enabled", lambda settings: True)
    monkeypatch.setattr(api_module, "get_storage", lambda: storage)
    monkeypatch.setattr(api_module, "submit_report_job", lambda *_args, **_kwargs: None)
    card_id = STORE.add_card(_sample_cards()[0])
    client = TestClient(app)
    try:
        draft = client.post("/api/boards/reports/images/presign", json={"card_ids": [card_id]})
        assert draft.status_code == 200, draft.text
        draft_id = draft.json()["draft_id"]
        key = draft.json()["images"][0]["key"]
        raw = base64.b64decode(_make_png_data_url().split(",", 1)[1])
        storage.objects[key] = raw

        rejected = client.post(
            "/api/boards/reports",
            json={
                "card_ids": [card_id],
                "image_draft_id": draft_id,
                "image_keys": {card_id: "report-images/local/other/other.png"},
            },
        )
        assert rejected.status_code == 403
        assert key in storage.objects

        accepted = client.post(
            "/api/boards/reports",
            json={
                "card_ids": [card_id],
                "image_draft_id": draft_id,
                "image_keys": {card_id: key},
            },
        )
        assert accepted.status_code == 202, accepted.text
        assert key not in storage.objects
        assert STORE.get_report_image_draft(draft_id, "local") is None
    finally:
        STORE.delete_card(card_id)
        STORE.execute("DELETE FROM reports WHERE card_ids LIKE ?", (f'%"{card_id}"%',))


def _wait_report(client: TestClient, report_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/boards/reports/{report_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"ok", "error", "cancelled", "interrupted"}:
            return job
        time.sleep(0.1)
    raise AssertionError(f"report did not finish: {report_id}")


def test_concurrent_same_request_id_returns_one_job() -> None:
    card_id = STORE.add_card(_sample_cards()[0])
    request_id = f"concurrent-{uuid.uuid4().hex}"
    barrier = threading.Barrier(2)

    def submit():
        client = TestClient(app)
        barrier.wait()
        return client.post(
            "/api/boards/reports",
            json={"card_ids": [card_id], "client_request_id": request_id},
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: submit(), range(2)))
        assert all(response.status_code == 202 for response in responses)
        assert len({response.json()["report_id"] for response in responses}) == 1
    finally:
        STORE.delete_card(card_id)
        STORE.execute("DELETE FROM reports WHERE client_request_id = ?", (request_id,))
        api_module._REPORT_RATE.clear()


def test_board_export_and_async_report_routes() -> None:
    client = TestClient(app)
    state = get_state()
    sample = _sample_cards()
    png = _make_png_data_url()

    card_ids = [STORE.add_card(card) for card in sample]
    original_llm = state.llm
    state.llm = MockLLM()

    try:
        # 1. Single-card POST HTML brief with valid PNG
        resp = client.post(f"/api/boards/{card_ids[0]}/export", json={"image": png})
        assert resp.status_code == 200
        assert "text/html" in resp.headers["content-type"]
        assert png in resp.text
        assert 'class="cover-page"' not in resp.text

        # 2. Missing card -> 404 envelope
        missing = client.post("/api/boards/nonexistent_card/export", json={})
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "NOT_FOUND"

        # 3. Empty card_ids -> 422 validation envelope
        invalid = client.post("/api/boards/reports", json={"card_ids": []})
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"

        # 4. Create an async job; same client_request_id is idempotent.
        payload = {
            "card_ids": card_ids,
            "title": "战区经营诊断报告",
            "subtitle": "月度专题",
            "scenario": "管理层汇报",
            "images": {card_ids[0]: png},
            "client_request_id": f"test-report-request-{uuid.uuid4().hex}",
        }
        created = client.post("/api/boards/reports", json=payload)
        assert created.status_code == 202
        report_id = created.json()["report_id"]
        assert created.json()["status"] in {"queued", "running", "ok"}

        duplicate = client.post("/api/boards/reports", json=payload)
        assert duplicate.status_code == 202
        assert duplicate.json()["report_id"] == report_id

        job = _wait_report(client, report_id)
        assert job["status"] == "ok", job
        assert job["download_url"] == f"/api/boards/reports/{report_id}/download"
        assert job["tokens_in"] >= 0

        downloaded = client.get(job["download_url"])
        assert downloaded.status_code == 200
        assert "text/html" in downloaded.headers["content-type"]
        assert "战区经营诊断报告" in downloaded.text
        assert 'class="cover-page"' in downloaded.text
        assert "图 1" in downloaded.text
        assert png in downloaded.text

        # 5. Invalid image fails before a job is created.
        bad_image = client.post(
            "/api/boards/reports",
            json={
                "card_ids": [card_ids[0]],
                "images": {card_ids[0]: "bad-image-payload"},
                "client_request_id": f"test-report-bad-image-{uuid.uuid4().hex}",
            },
        )
        assert bad_image.status_code == 422
        assert bad_image.json()["error"]["code"] == "VALIDATION_ERROR"

        # 6. Model failure still produces a grounded local fallback report.
        class _FailingLLM:
            def write_report(self, *args, **kwargs):
                raise RuntimeError("simulated outage")

        state.llm = _FailingLLM()
        fallback = client.post(
            "/api/boards/reports",
            json={
                "card_ids": card_ids,
                "title": "降级报告",
                "client_request_id": f"test-report-fallback-{uuid.uuid4().hex}",
            },
        )
        assert fallback.status_code == 202
        fallback_job = _wait_report(client, fallback.json()["report_id"])
        assert fallback_job["status"] == "ok"
        fallback_html = client.get(fallback_job["download_url"]).text
        assert "模型异常" in fallback_html
    finally:
        state.llm = original_llm
        STORE.execute("DELETE FROM reports WHERE client_request_id LIKE 'test-report-%'")
        for cid in card_ids:
            STORE.delete_card(cid)
