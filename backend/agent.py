"""The agent turn: plan -> compile -> execute -> verify -> present.

One turn makes at most two model calls (spec + insight); repairs add calls only
when something actually fails. Every stage is streamed so the UI timeline is
driven by real work, not a timer.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator

import duckdb
from pydantic import ValidationError

from .analysis_context import build_context as build_analysis_context
from .analysis_context import dump_context, render_memory
from .charts import build_chart
from .compile import SpecError, compile_spec, resolve_spec
from .config import SETTINGS
from .duck import DuckSession
from .llm import MockLLM, ModelError, format_value
from .metadata import DatasetRegistry
from .models import DatasetMeta, Insight, MetricRef, QuerySpec, ResultSet
from .sqlguard import allowed_tables_for, guard_sql
from .store import Store
from .validate import Issue, strip_ungrounded, validate_result

LOG = logging.getLogger("bi.agent")


@dataclass
class TurnContext:
    session_id: str
    meta: DatasetMeta
    metrics: dict[str, MetricRef]
    duck: DuckSession
    store: Store
    llm: Any
    mode: str = "mock"
    analysis_context: dict[str, Any] = field(default_factory=dict)

def _narrow_incompatible_metrics(
    spec: QuerySpec, metrics: dict[str, MetricRef]
) -> tuple[QuerySpec, list[str]]:
    """Choose a compatible metric subset instead of failing on mixed filters.

    The model sometimes pairs e.g. GMV (excludes non-product rows) with active
    customers (also excludes missing customer_id). Those predicates cannot share a
    single aggregate, so keep the metrics that match the first one and record why.
    """
    known = [metric_id for metric_id in spec.metrics if metric_id in metrics]
    if len(known) <= 1:
        return spec, []
    base = tuple(sorted(metrics[known[0]].required_where))
    compatible = [
        metric_id
        for metric_id in spec.metrics
        if metric_id in metrics
        and tuple(sorted(metrics[metric_id].required_where)) == base
    ]
    dropped = [metric_id for metric_id in spec.metrics if metric_id not in compatible]
    if not dropped:
        return spec, []
    note = (
        f"指标口径前置过滤不一致，已保留与主指标同口径的 {', '.join(compatible)}"
        f"（未包含 {', '.join(dropped)}）"
    )
    return spec.model_copy(update={"metrics": compatible}), [note]


def _stage(stage: str, label: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "event": "stage",
        "data": {"stage": stage, "label": label, "status": status, **extra},
    }


def _suggestions(meta: DatasetMeta, limit: int = 3) -> list[str]:
    return [item.get("text", "") for item in meta.questions[:limit] if item.get("text")]


def run_turn(
    ctx: TurnContext,
    question: str,
    spec_override: dict[str, Any] | None = None,
    previous: QuerySpec | None = None,
) -> Iterator[dict[str, Any]]:
    started = time.perf_counter()
    turn_id = uuid.uuid4().hex[:12]
    tokens_in = 0
    tokens_out = 0
    repairs = 0
    attempts = 0
    stage_log: list[dict[str, Any]] = []

    def record(stage: str, label: str, status: str, **fields: Any) -> dict[str, Any]:
        event = _stage(stage, label, status, **fields)
        event["data"]["turn_id"] = turn_id
        stage_log.append({"stage": stage, "status": status, **fields})
        try:
            ctx.store.record_stage(
                session_id=ctx.session_id,
                turn_id=turn_id,
                stage=stage,
                label=label,
                outcome=status,
                model=ctx.mode,
                **{key: fields.get(key) for key in ("attempt", "latency_ms", "tokens_in", "tokens_out", "error_code")},
            )
        except Exception:  # noqa: BLE001 - telemetry must never break the turn
            pass
        return event

    def persist(status: str, **extra: Any) -> None:
        try:
            ctx.store.save_turn(
                {
                    "turn_id": turn_id,
                    "session_id": ctx.session_id,
                    "question": question,
                    "status": status,
                    "repairs": repairs,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "mode": ctx.mode,
                    **extra,
                }
            )
        except Exception:  # noqa: BLE001
            pass

    # A turn is persisted before any model call so a crash is visible, not lost.
    persist("running", question=question)

    # ---------------- plan + compile + execute (with repair) ----------------
    yield record("plan", "拆解指标口径", "start")
    plan_started = time.perf_counter()
    spec: QuerySpec | None = None
    resolved: QuerySpec | None = None
    compiled = None
    result: ResultSet | None = None
    last_error = ""
    assumptions: list[str] = []
    memory = render_memory(ctx.analysis_context, ctx.meta.id)

    while True:
        try:
            if attempts == 0 and spec_override:
                payload = {"dataset_id": ctx.meta.id, **spec_override}
                spec = QuerySpec(**payload)
                assumptions = ["使用推荐问题预设的口径"]
            else:
                prompt = question
                if attempts > 0 and last_error:
                    prompt = (
                        f"{question}\n\n上一次查询计划失败，原因：{last_error}\n"
                        "请修正后重新输出完整的 spec（不要解释）。"
                    )
                reply = ctx.llm.plan_spec(ctx.meta, ctx.metrics, prompt, previous, memory=memory)
                tokens_in += reply.tokens_in
                tokens_out += reply.tokens_out
                data = reply.data.get("spec", reply.data) if isinstance(reply.data, dict) else {}
                if not isinstance(data, dict) or not data:
                    raise SpecError("模型没有返回可执行的查询计划", "MODEL_NO_SPEC")
                spec = QuerySpec(**{"dataset_id": ctx.meta.id, **data})
                assumptions = list(reply.data.get("assumptions", []) or []) or list(spec.assumptions)

            spec.assumptions = assumptions
            if not spec.title:
                spec.title = question.strip()[:40]
            spec, narrowed = _narrow_incompatible_metrics(spec, ctx.metrics)
            assumptions = assumptions + narrowed
            spec.assumptions = assumptions
            resolved = resolve_spec(spec, ctx.meta, ctx.metrics)
            compile_started = time.perf_counter()
            compiled = compile_spec(resolved, ctx.meta, ctx.metrics)
            guard = guard_sql(compiled.sql, allowed_tables_for(ctx.meta))
            if not guard.ok:
                raise SpecError(guard.reason, guard.code)
            compile_elapsed = int((time.perf_counter() - compile_started) * 1000)
            result = ctx.duck.query(compiled.sql, SETTINGS.max_result_rows)
            ctx.store.audit(ctx.session_id, "run_sql", compiled.sql)
            break
        except TypeError as exc:
            # A TypeError means our own code got an unexpected shape; retrying the
            # model cannot fix it, so fail fast and keep the stack in the server log.
            LOG.exception("internal TypeError while building the query")
            message = "分析引擎内部错误（已记录日志），请换一种问法或稍后重试。"
            yield record("plan", "拆解指标口径", "error", detail=message, error_code="INTERNAL")
            persist("error", error=str(exc).splitlines()[0][:300], question=question)
            yield {
                "event": "error",
                "data": {
                    "error": {"code": "INTERNAL", "message": message},
                    "suggestions": _suggestions(ctx.meta),
                },
            }
            return
        except (SpecError, ValidationError, duckdb.Error, ValueError, ModelError) as exc:
            if isinstance(exc, ModelError) and exc.code == "UNSUPPORTED_QUESTION":
                yield record("plan", "拆解指标口径", "error", detail=str(exc), error_code=exc.code)
                persist("error", error=str(exc), question=question)
                yield {
                    "event": "error",
                    "data": {
                        "error": {"code": exc.code, "message": str(exc)},
                        "suggestions": _suggestions(ctx.meta),
                    },
                }
                return
            if isinstance(exc, ModelError) and exc.code == "MODEL_CALL_FAILED":
                # Retrying a broken model endpoint three times only burns the user's time.
                message = "模型服务暂时不可用（网络或鉴权失败），请稍后重试；也可以先用推荐问题。"
                yield record("plan", "拆解指标口径", "error", detail=message, error_code="MODEL_UNAVAILABLE")
                persist("error", error=str(exc).splitlines()[0][:300], question=question)
                yield {
                    "event": "error",
                    "data": {
                        "error": {"code": "MODEL_UNAVAILABLE", "message": message},
                        "suggestions": _suggestions(ctx.meta),
                    },
                }
                return
            last_error = str(exc).splitlines()[0][:300]
            attempts += 1
            if attempts > SETTINGS.max_repairs:
                message = f"这个问题暂时查不出来：{last_error}"
                yield record("plan", "拆解指标口径", "error", detail=message, error_code="REPAIR_EXHAUSTED")
                persist("error", error=last_error, question=question)
                yield {
                    "event": "error",
                    "data": {
                        "error": {"code": "REPAIR_EXHAUSTED", "message": message},
                        "suggestions": _suggestions(ctx.meta),
                    },
                }
                return
            # Count only retries that are actually attempted; the exhausted
            # attempt above is the fourth failure, not a fourth repair.
            repairs += 1
            yield record(
                "plan",
                "拆解指标口径",
                "retry",
                attempt=attempts,
                detail=f"自动修正（{attempts}/{SETTINGS.max_repairs}）：{last_error}",
                elapsed_ms=int((time.perf_counter() - plan_started) * 1000),
            )

    assert spec is not None and resolved is not None and compiled is not None and result is not None
    plan_ms = int((time.perf_counter() - plan_started) * 1000)
    yield record(
        "plan",
        "拆解指标口径",
        "done",
        latency_ms=plan_ms,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        detail="；".join(assumptions)[:200],
    )
    yield record("compile", "生成查询", "start")
    yield record(
        "compile",
        "生成查询",
        "done",
        latency_ms=compile_elapsed,
        detail=f"只读 SQL · 数据源 {compiled.source}",
    )
    yield record("exec", "执行查询", "start")
    yield record(
        "exec",
        "执行查询",
        "done",
        latency_ms=result.elapsed_ms,
        detail=f"{result.row_count} 行{'（已截断）' if result.truncated else ''}",
    )

    # ---------------- verify ----------------
    yield record("verify", "校验计算", "start")
    verify_started = time.perf_counter()
    refs = [ctx.metrics[metric_id] for metric_id in resolved.metrics]
    issues: list[Issue] = validate_result(resolved, refs, result, ctx.meta)
    verify_elapsed = int((time.perf_counter() - verify_started) * 1000)
    errors = [issue for issue in issues if issue.level == "error"]
    if errors:
        yield record("verify", "校验计算", "error", detail=errors[0].message, error_code=errors[0].code)
        persist("empty", spec=resolved.model_dump(mode="json"), sql=compiled.sql, error=None)
        yield {
            "event": "notice",
            "data": {
                "level": "warning",
                "text": errors[0].message,
                "suggestions": _suggestions(ctx.meta),
            },
        }
        yield {
            "event": "done",
            "data": {
                "turn_id": turn_id,
                "status": "empty",
                "repairs": repairs,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "tokens": {"in": tokens_in, "out": tokens_out},
                "result_url": f"/api/turns/{turn_id}",
            },
        }
        return

    chart = build_chart(resolved, ctx.meta, refs, result)
    warnings = [issue for issue in issues if issue.level == "warning"]
    yield record(
        "verify",
        "校验计算",
        "done",
        latency_ms=verify_elapsed,
        detail="；".join(issue.message for issue in warnings)[:160] or "通过",
    )

    chart_payload = {
        "turn_id": turn_id,
        "chart": chart.model_dump(mode="json"),
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated": result.truncated,
        "sql": compiled.sql,
        "spec": resolved.model_dump(mode="json"),
        "metric_names": compiled.metric_names,
    }
    yield {"event": "chart", "data": chart_payload}

    # ---------------- present ----------------
    yield record("present", "产出洞察", "start")
    insight_started = time.perf_counter()
    try:
        reply = ctx.llm.write_insight(ctx.meta, resolved, refs, result, issues)
        tokens_in += reply.tokens_in
        tokens_out += reply.tokens_out
        insight = Insight(**reply.data)
        insight.generated_by = reply.model
    except Exception as exc:  # noqa: BLE001 - insight is best effort
        insight = Insight(
            headline="图表已生成，洞察生成失败",
            caveats=[f"洞察服务异常：{type(exc).__name__}"],
            generated_by="fallback",
        )
    insight = strip_ungrounded(insight, result)
    for issue in warnings:
        if issue.code == "PERIOD_INCOMPLETE" and any("末月" in caveat or "不完整" in caveat for caveat in insight.caveats):
            continue
        if issue.message not in insight.caveats:
            insight.caveats.append(issue.message)
    deduped: list[str] = []
    seen_caveats: set[str] = set()
    for caveat in insight.caveats:
        key = "".join(caveat.split())[:40]
        if key in seen_caveats:
            continue
        seen_caveats.add(key)
        deduped.append(caveat)
    insight.caveats = deduped
    caveat_total = len(insight.caveats)
    try:
        ctx.analysis_context = build_analysis_context(
            ctx.analysis_context,
            question,
            resolved,
            result,
            insight,
            turn_id,
            ctx.meta,
        )
        ctx.store.update_session_context(ctx.session_id, dump_context(ctx.analysis_context))
    except Exception:  # noqa: BLE001 - memory is an enhancement, never a blocker
        LOG.exception("failed to build analysis context")
    yield record(
        "present",
        "产出洞察",
        "done",
        latency_ms=int((time.perf_counter() - insight_started) * 1000),
        detail=f"{len(insight.bullets)} 条要点 · {caveat_total} 条口径说明",
    )

    persist(
        "ok",
        spec=resolved.model_dump(mode="json"),
        sql=compiled.sql,
        chart=chart_payload,
        insight=insight.model_dump(mode="json"),
        result={"columns": result.columns, "rows": result.rows},
    )
    yield {"event": "insight", "data": insight.model_dump(mode="json")}
    yield {
        "event": "done",
        "data": {
            "turn_id": turn_id,
            "status": "ok",
            "repairs": repairs,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "tokens": {"in": tokens_in, "out": tokens_out},
            "result_url": f"/api/turns/{turn_id}",
            "stages": [entry.get("stage") for entry in stage_log],
        },
    }


def sse(event: dict[str, Any]) -> str:
    return f"event: {event['event']}\ndata: {json.dumps(event['data'], ensure_ascii=False, default=str)}\n\n"


def format_metric(value: Any, kind: str) -> str:
    return format_value(value, kind)


def build_context(
    session_id: str,
    meta: DatasetMeta,
    registry: DatasetRegistry,
    duck: DuckSession,
    store: Store,
    llm: Any,
) -> TurnContext:
    return TurnContext(
        session_id=session_id,
        meta=meta,
        metrics=registry.metrics(meta.id),
        duck=duck,
        store=store,
        llm=llm,
        mode=getattr(llm, "name", "mock"),
    )


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
