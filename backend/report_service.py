"""Report synthesis/job runner: keeps model calls out of API routes and makes reports recoverable."""

from __future__ import annotations

import base64
import json
import logging
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import SETTINGS, Settings
from .storage import get_storage, storage_enabled
from .llm import MockLLM
from .models import ReportSynthesis
from .report import PNG_PREFIX, render_board_report_html, validate_png_data_url
from .store import STORE
from .task_tracker import TaskTracker
from .validate import strip_ungrounded_report

LOG = logging.getLogger("bi.report")

# Two concurrent reports keep the single-user MVP responsive without unbounded
# model cost; extra submissions stay queued in SQLite.
REPORT_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report")
REPORT_TASKS = TaskTracker()


def _run_tracked_report(report_id: str, llm: Any) -> None:
    with REPORT_TASKS.track("report"):
        process_report_job(report_id, llm)


def submit_report_job(report_id: str, llm: Any) -> None:
    REPORT_EXECUTOR.submit(_run_tracked_report, report_id, llm)


def normalize_report_payload(data: Any) -> dict[str, Any]:
    """Tolerate common model shape drift before ReportSynthesis validation."""
    if not isinstance(data, dict):
        return {}
    payload = dict(data)

    def text(value: Any) -> str:
        return str(value).strip() if value is not None else ""

    for key in ("overview_lead", "overview_summary", "overall_judgement", "closing"):
        payload[key] = text(payload.get(key))

    narratives: list[dict[str, str]] = []
    raw_narratives = payload.get("card_narratives")
    if isinstance(raw_narratives, dict):
        raw_narratives = [raw_narratives]
    for item in raw_narratives if isinstance(raw_narratives, list) else []:
        if isinstance(item, str):
            continue
        if not isinstance(item, dict) or not item.get("card_id"):
            continue
        narratives.append(
            {"card_id": str(item["card_id"]), "narrative": text(item.get("narrative"))}
        )
    payload["card_narratives"] = narratives

    diagnoses: list[dict[str, str]] = []
    raw_diagnoses = payload.get("diagnoses")
    if isinstance(raw_diagnoses, dict):
        raw_diagnoses = [raw_diagnoses]
    for item in raw_diagnoses if isinstance(raw_diagnoses, list) else []:
        if isinstance(item, str):
            item = {"title": item, "detail": ""}
        if not isinstance(item, dict) or not text(item.get("title")):
            continue
        diagnoses.append(
            {"title": text(item["title"]), "detail": text(item.get("detail"))}
        )
    payload["diagnoses"] = diagnoses

    def as_strings(value: Any) -> list[str]:
        if value is None:
            return []
        return [text(item) for item in (value if isinstance(value, list) else [value]) if text(item)]

    payload["warnings"] = as_strings(payload.get("warnings"))

    recommendations = payload.get("recommendations")
    if not isinstance(recommendations, dict):
        recommendations = {}
    payload["recommendations"] = {
        key: as_strings(recommendations.get(key))
        for key in ("short_term", "mid_term", "long_term")
    }
    return payload


def image_data_urls(images_dir: Path) -> dict[str, str]:
    images: dict[str, str] = {}
    if not images_dir.exists():
        return images
    for path in sorted(images_dir.glob("*.png")):
        try:
            raw = path.read_bytes()
            data_url = PNG_PREFIX + base64.b64encode(raw).decode("ascii")
            if validate_png_data_url(data_url):
                images[path.stem] = data_url
        except OSError:
            LOG.warning("failed to read report image %s", path.name)
    return images


def _missing_image_warnings(cards: list[dict[str, Any]], images: dict[str, str]) -> list[str]:
    missing = 0
    for card in cards:
        chart = card.get("chart") or {}
        if chart.get("type") in {"kpi", "table"}:
            continue
        if card.get("card_id") not in images:
            missing += 1
    if not missing:
        return []
    return [f"{missing} 张图表截图不可用，报告已用数据表/指标卡兜底。"]


def _synthesize(
    cards: list[dict[str, Any]],
    title: str,
    llm: Any,
    settings: Settings | None = None,
) -> tuple[ReportSynthesis, str, int, int, int]:
    started = time.perf_counter()
    effective = settings or getattr(llm, "settings", SETTINGS)
    strict = effective.data_egress == "strict"
    if strict:
        # Do not send any card values to a remote model in strict egress mode.
        reply = MockLLM().write_report(cards, title)
        synthesis = ReportSynthesis(**normalize_report_payload(reply.data))
        synthesis.generated_by = "local"
        return (
            synthesis,
            "local",
            reply.tokens_in,
            reply.tokens_out,
            int((time.perf_counter() - started) * 1000),
        )

    try:
        reply = llm.write_report(cards, title)
        normalized = normalize_report_payload(reply.data)
        synthesis = ReportSynthesis(**normalized)
        if not (synthesis.overview_lead or synthesis.overview_summary or synthesis.card_narratives):
            raise ValueError("report model returned empty content")
        synthesis.generated_by = reply.model
        return (
            synthesis,
            reply.model,
            reply.tokens_in,
            reply.tokens_out,
            int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001 - report must degrade to local rules
        LOG.exception("report synthesis failed; falling back to local rules: %s", exc)
        reply = MockLLM().write_report(cards, title)
        synthesis = ReportSynthesis(**normalize_report_payload(reply.data))
        synthesis.generated_by = "mock"
        synthesis.warnings.append(
            "综合结论生成遇到模型异常，已自动切换规则汇总，指标数值与图表保持准确。"
        )
        return (
            synthesis,
            "mock",
            reply.tokens_in,
            reply.tokens_out,
            int((time.perf_counter() - started) * 1000),
        )


def process_report_job(report_id: str, llm: Any) -> None:
    # Atomic transition queued -> running: a cancel that already landed wins.
    if not STORE.start_report(report_id):
        return
    job = STORE.get_report(report_id)
    if job is None:
        return
    owner = str(job.get("owner_id") or "local")
    started = time.perf_counter()
    try:
        card_ids = job.get("card_ids") or []
        cards = []
        for card_id in card_ids:
            card = STORE.get_card(str(card_id), owner)
            if card is None:
                raise ValueError(f"card missing: {card_id}")
            cards.append(card)

        images_dir = Path(job.get("images_dir") or "")
        if not images_dir.name:
            raise ValueError("report image directory is missing")
        images = image_data_urls(images_dir)
        synthesis, model, tokens_in, tokens_out, latency = _synthesize(
            cards,
            str(job.get("title") or "运营数据分析综合报告"),
            llm,
            getattr(llm, "settings", SETTINGS),
        )
        # A cancel may arrive while the model is thinking; never publish after it.
        current = STORE.get_report(report_id)
        if current is None or current.get("status") == "cancelled":
            return

        synthesis = strip_ungrounded_report(synthesis, cards)
        for warning in _missing_image_warnings(cards, images):
            if warning not in synthesis.warnings:
                synthesis.warnings.append(warning)
        notes = {
            str((card.get("chart") or {}).get("note") or "").strip()
            for card in cards
            if (card.get("chart") or {}).get("note")
        }
        if len(notes) > 1:
            warning = "所选看板的口径/时间范围不完全一致，报告中不做跨口径合并计算。"
            if warning not in synthesis.warnings:
                synthesis.warnings.append(warning)

        html_doc = render_board_report_html(
            cards,
            synthesis,
            title=str(job.get("title") or "运营数据分析综合报告"),
            subtitle=str(job.get("subtitle") or "专项经营复盘与策略优化"),
            scenario=str(job.get("scenario") or "经营汇报、专题复盘、策略评审"),
            images=images,
        )
        result_dir = images_dir.parent
        result_dir.mkdir(parents=True, exist_ok=True)
        result_path = result_dir / "report.html"
        temp_path = result_dir / "report.html.tmp"
        temp_path.write_text(html_doc, encoding="utf-8")
        temp_path.replace(result_path)

        published = STORE.complete_report(
            report_id,
            result_path=str(result_path),
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=None,
        )
        if not published:
            # Cancelled between rendering and publication; do not leave an
            # unreachable artifact behind.
            try:
                result_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        if storage_enabled(SETTINGS):
            try:
                get_storage().upload_file(
                    result_path,
                    f"reports/{owner}/{report_id}.html",
                    content_type="text/html; charset=utf-8",
                )
            except Exception:  # noqa: BLE001 - local artifact still works in this instance
                LOG.exception("failed to archive report to TOS: %s", report_id)
        STORE.audit("", "report_ok", f"{report_id} cards={len(cards)} model={model}", owner)
    except Exception as exc:  # noqa: BLE001 - job state carries the recoverable failure
        LOG.exception("report job failed: %s", report_id)
        STORE.fail_report(
            report_id,
            f"报告生成失败：{type(exc).__name__}",
            int((time.perf_counter() - started) * 1000),
        )
        STORE.audit("", "report_error", f"{report_id} {type(exc).__name__}", owner)


def cleanup_old_reports(max_age_days: int = 7) -> int:
    """Remove report files older than the retention window; DB rows stay queryable."""
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    if not SETTINGS.reports_dir.exists():
        return 0
    for path in SETTINGS.reports_dir.iterdir():
        if not path.is_dir():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
