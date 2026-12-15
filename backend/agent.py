"""The agent turn: plan -> compile -> execute -> verify -> present.

One turn makes at most three model calls (spec + optional adaptive step-2
route + insight); hard diagnostic triggers keep the deterministic path, and
repairs add calls only when something actually fails. Every stage is streamed
so the UI timeline is driven by real work, not a timer.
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
from .analysis_summary import insight_from_summary
from .analysis_context import dump_context, is_followup, render_memory
from .charts import build_chart
from .cohort import cohort_spec, should_cohort
from .compile import SpecError, compile_spec, resolve_spec
from .config import SETTINGS
from .diagnose import (
    build_drill_spec,
    detect_anomaly,
    explicit_month_range,
    pick_dimension,
    should_diagnose,
    should_route_diagnostic,
    source_has_time,
)
from .duck import DuckSession
from .examples import retrieve_examples, retrieve_planner_notes
from .llm import MockLLM, ModelError, format_value
from .metadata import DatasetRegistry
from .retrieval import resolve_retrieval_scorer
from .models import (
    Clarification,
    DatasetMeta,
    Insight,
    MetricRef,
    QuerySpec,
    ResultSet,
    TimeSpec,
    normalize_insight_payload,
)
from .sqlguard import allowed_tables_for, guard_sql
from .store import Store
from .validate import Issue, strip_ungrounded, summary_candidates, validate_result
from .value_link import build_value_clarification, funnel_step_diagnostics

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
    owner_id: str = "local"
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


def _step_payload(
    step_id: str,
    index: int,
    title: str,
    purpose: str,
    spec: QuerySpec,
    compiled: Any,
    chart: Any,
    result: ResultSet,
) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "index": index,
        "title": title,
        "purpose": purpose,
        "spec": spec.model_dump(mode="json"),
        "sql": compiled.sql,
        "chart": chart.model_dump(mode="json"),
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated": result.truncated,
        "status": "ok",
    }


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
    first_error_code = ""
    first_error_message = ""
    first_failed_spec: dict[str, Any] | None = None
    assumptions: list[str] = []
    followup = is_followup(question)
    use_context_policy = (
        SETTINGS.data_egress != "strict"
        and getattr(ctx.llm, "name", "mock") == "deepseek"
    )
    if use_context_policy:
        memory = render_memory(ctx.analysis_context, ctx.meta.id, followup=True, compact=True)
        history = previous
    else:
        memory = render_memory(ctx.analysis_context, ctx.meta.id, followup=followup)
        history = previous if followup else None
    cohort = should_cohort(question, ctx.meta)
    diagnostic = should_diagnose(question, ctx.meta) and not cohort
    soft_diagnostic = (
        not diagnostic
        and not cohort
        and should_route_diagnostic(question, ctx.meta)
    )
    diagnostic_active = False
    soft_active = False
    # Prompt examples contain historical user questions. Respect strict egress:
    # business terms are schema data, but approved question/spec pairs are only
    # injected when data egress is relaxed.
    retrieval_scorer = resolve_retrieval_scorer()
    examples = (
        retrieve_examples(
            ctx.store,
            ctx.owner_id,
            ctx.meta.id,
            question,
            metrics=ctx.metrics,
            terms=ctx.meta.glossary,
            limit=SETTINGS.fewshot_max,
            scorer=retrieval_scorer,
        )
        if SETTINGS.data_egress != "strict" and SETTINGS.fewshot_enabled
        else []
    )
    notes = (
        retrieve_planner_notes(
            ctx.store,
            ctx.owner_id,
            ctx.meta.id,
            question,
            terms=ctx.meta.glossary,
            limit=SETTINGS.negative_memory_max,
            scorer=retrieval_scorer,
        )
        if SETTINGS.data_egress != "strict" and SETTINGS.negative_memory_enabled
        else []
    )

    while True:
        try:
            diagnostic_active = False
            soft_active = False
            if attempts == 0 and spec_override:
                payload = {"dataset_id": ctx.meta.id, **spec_override}
                spec = QuerySpec(**payload)
                assumptions = ["使用推荐问题预设的口径"]
            elif attempts == 0 and cohort and cohort_spec(ctx.meta, ctx.metrics) is not None:
                spec = cohort_spec(ctx.meta, ctx.metrics)
                assumptions = list(spec.assumptions)
            else:
                prompt = question
                if attempts > 0 and last_error:
                    prompt = (
                        f"{question}\n\n上一次查询计划失败，原因：{last_error}\n"
                        "请修正后重新输出完整的 spec（不要解释）。"
                    )
                try:
                    reply = ctx.llm.plan_spec(
                        ctx.meta,
                        ctx.metrics,
                        prompt,
                        history,
                        memory=memory,
                        examples=examples,
                        notes=notes,
                    )
                except TypeError as exc:
                    # Older/custom LLM adapters in tests and embeddings may not
                    # know about the newer optional keyword arguments.  Drop
                    # notes first, then examples, rather than failing the turn.
                    if "unexpected keyword" not in str(exc):
                        raise
                    try:
                        reply = ctx.llm.plan_spec(
                            ctx.meta,
                            ctx.metrics,
                            prompt,
                            history,
                            memory=memory,
                            examples=examples,
                        )
                    except TypeError as exc2:
                        if "unexpected keyword" not in str(exc2):
                            raise
                        reply = ctx.llm.plan_spec(
                            ctx.meta,
                            ctx.metrics,
                            prompt,
                            history,
                            memory=memory,
                        )
                tokens_in += reply.tokens_in
                tokens_out += reply.tokens_out
                raw_payload = reply.data if isinstance(reply.data, dict) else {}
                if str(raw_payload.get("context_policy") or "").lower() == "reset":
                    # If the planner explicitly resets context, subsequent repair
                    # attempts must not keep feeding the discarded prior intent.
                    history = None
                    memory = None
                if attempts == 0 and SETTINGS.clarify_enabled and raw_payload.get("clarification"):
                    clarification = Clarification(**raw_payload["clarification"])
                    valid_options = []
                    for option in clarification.options:
                        try:
                            candidate = QuerySpec(**{"dataset_id": ctx.meta.id, **option.spec})
                            candidate.assumptions = list(option.assumptions) or list(candidate.assumptions)
                            resolved_option = resolve_spec(candidate, ctx.meta, ctx.metrics)
                            compiled_option = compile_spec(resolved_option, ctx.meta, ctx.metrics)
                            guard_option = guard_sql(compiled_option.sql, allowed_tables_for(ctx.meta))
                            if not guard_option.ok:
                                continue
                            valid_options.append(option)
                        except (SpecError, ValidationError, ValueError):
                            # One malformed option must not throw away the other
                            # valid choices the user can actually click.
                            continue
                    if len(valid_options) < 2:
                        raise SpecError("规划器没有提供足够的可执行澄清选项", "CLARIFY_INVALID")
                    clarification = clarification.model_copy(update={"options": valid_options})
                    persist("needs_clarification", clarification=clarification.model_dump(mode="json"))
                    yield record(
                        "plan",
                        "拆解指标口径",
                        "done",
                        latency_ms=int((time.perf_counter() - plan_started) * 1000),
                        tokens_in=tokens_in,
                        tokens_out=tokens_out,
                        detail="需要确认口径后才能查询",
                    )
                    yield {
                        "event": "clarify",
                        "data": {
                            **clarification.model_dump(mode="json"),
                            "turn_id": turn_id,
                        },
                    }
                    yield {
                        "event": "done",
                        "data": {
                            "turn_id": turn_id,
                            "status": "needs_clarification",
                            "repairs": 0,
                            "latency_ms": int((time.perf_counter() - started) * 1000),
                            "tokens": {"in": tokens_in, "out": tokens_out},
                            "result_url": f"/api/turns/{turn_id}",
                        },
                    }
                    return
                data = raw_payload.get("spec", raw_payload)
                if not isinstance(data, dict) or not data:
                    raise SpecError("模型没有返回可执行的查询计划", "MODEL_NO_SPEC")
                spec = QuerySpec(**{"dataset_id": ctx.meta.id, **data})
                assumptions = list(raw_payload.get("assumptions", []) or []) or list(spec.assumptions)

            spec.assumptions = assumptions
            if not spec.title:
                spec.title = question.strip()[:40]
            spec, narrowed = _narrow_incompatible_metrics(spec, ctx.metrics)
            assumptions = assumptions + narrowed
            month_range = explicit_month_range(question, ctx.meta.anchor)
            if month_range is not None and not (
                spec.time
                and spec.time.range
                and spec.time.range.start == month_range.start
                and spec.time.range.end == month_range.end
            ):
                spec = spec.model_copy(
                    update={
                        "time": TimeSpec(range=month_range, grain="month"),
                    }
                )
                assumptions = [
                    *assumptions,
                    f"按问题中的月份限定为 {month_range.start:%Y-%m}",
                ]
            if diagnostic:
                diagnostic_active = not spec.dimensions and source_has_time(
                    ctx.meta, spec.source
                )
                if diagnostic_active:
                    time_spec = (
                        spec.time
                        if spec.time and spec.time.range
                        else TimeSpec(relative="近12个月", grain="month")
                    )
                    spec = spec.model_copy(
                        update={
                            "intent": "trend",
                            "dimensions": [],
                            "compare": False,
                            "chart": "line",
                            "time": time_spec,
                        }
                    )
                    assumptions = [
                        *assumptions,
                        "诊断模式：保留用户过滤条件，先看趋势再定位最大下跌月",
                    ]
            elif soft_diagnostic:
                soft_active = (
                    spec.intent == "trend"
                    and not spec.dimensions
                    and not spec.compare
                    and source_has_time(ctx.meta, spec.source)
                )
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
            if not first_error_code:
                first_error_code = str(getattr(exc, "code", "") or type(exc).__name__)
                first_error_message = str(exc).splitlines()[0][:300]
                if spec is not None:
                    try:
                        first_failed_spec = spec.model_dump(mode="json")
                    except Exception:  # noqa: BLE001 - diagnostic only
                        first_failed_spec = None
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
    funnel_analysis = resolved.analysis is not None and resolved.analysis.kind == "funnel"
    if (
        (errors and errors[0].code == "EMPTY_RESULT")
        or any(issue.code == "ALL_NULL" for issue in issues)
        or funnel_analysis
    ):
        clarification = build_value_clarification(
            resolved,
            ctx.meta,
            ctx.duck,
            ctx.metrics,
        )
        if clarification is not None:
            persist("needs_clarification", clarification=clarification.model_dump(mode="json"))
            yield record(
                "verify",
                "校验计算",
                "done",
                detail="空结果，需要确认数据中的实际枚举值",
            )
            yield {
                "event": "clarify",
                "data": {
                    **clarification.model_dump(mode="json"),
                    "turn_id": turn_id,
                },
            }
            yield {
                "event": "done",
                "data": {
                    "turn_id": turn_id,
                    "status": "needs_clarification",
                    "repairs": repairs,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "tokens": {"in": tokens_in, "out": tokens_out},
                    "result_url": f"/api/turns/{turn_id}",
                },
            }
            return
    if funnel_analysis and clarification is None:
        missing_steps, available_steps = funnel_step_diagnostics(
            resolved,
            ctx.meta,
            ctx.duck,
        )
        if missing_steps:
            shown_missing = "、".join(missing_steps[:3])
            shown_available = "、".join(available_steps[:12])
            more_available = "…" if len(available_steps) > 12 else ""
            message = (
                f"漏斗步骤「{shown_missing}」在数据中不存在；"
                f"数据中实际步骤为：{shown_available}{more_available}。"
                "请确认步骤名称后重试。"
            )
            yield record(
                "verify",
                "校验计算",
                "error",
                detail=message,
                error_code="FUNNEL_STEP_NOT_FOUND",
            )
            persist(
                "empty",
                spec=resolved.model_dump(mode="json"),
                sql=compiled.sql,
                error=None,
            )
            yield {
                "event": "notice",
                "data": {
                    "level": "warning",
                    "text": message,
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

    steps: list[dict[str, Any]] = []
    drill_result: ResultSet | None = None
    drill_resolved: QuerySpec | None = None
    drill_refs: list[MetricRef] = []
    drill_issues: list[Issue] = []
    diagnostic_note = ""
    anomaly: dict[str, Any] | None = None
    dimension: tuple[str, str] | None = None
    if diagnostic_active or soft_active:
        anomaly = detect_anomaly(resolved, result, ctx.meta.anchor)
        dimension = pick_dimension(ctx.meta, resolved.source) if anomaly else None
        route_skipped = False
        if anomaly and dimension and soft_active:
            proceed = True
            route_reason = ""
            router = getattr(ctx.llm, "route_diagnostic", None)
            if callable(router) and ctx.mode == "deepseek" and SETTINGS.data_egress != "strict":
                try:
                    route_reply = router(
                        ctx.meta,
                        question,
                        resolved,
                        result,
                        anomaly,
                        dimension,
                    )
                    tokens_in += route_reply.tokens_in
                    tokens_out += route_reply.tokens_out
                    data = route_reply.data if isinstance(route_reply.data, dict) else {}
                    proceed = data.get("step2") is True
                    route_reason = str(data.get("reason") or "")
                except Exception:  # noqa: BLE001 - adaptive routing is best effort
                    LOG.warning("adaptive step-2 router failed; skipping optional drilldown", exc_info=True)
                    proceed = False
            else:
                proceed = False
            if not proceed:
                route_skipped = True
                dimension = None
                diagnostic_note = "路由判断无需第二步下钻" + (
                    f"：{route_reason}" if route_reason else ""
                )
        if anomaly and dimension:
            try:
                drill_spec = build_drill_spec(
                    ctx.meta, resolved, anomaly, dimension[0], dimension[1]
                )
                drill_resolved = resolve_spec(drill_spec, ctx.meta, ctx.metrics)
                drill_compiled = compile_spec(drill_resolved, ctx.meta, ctx.metrics)
                guard2 = guard_sql(drill_compiled.sql, allowed_tables_for(ctx.meta))
                if not guard2.ok:
                    raise SpecError(guard2.reason, guard2.code)
                drill_result = ctx.duck.query(drill_compiled.sql, SETTINGS.max_result_rows)
                ctx.store.audit(ctx.session_id, "run_sql", drill_compiled.sql)
                drill_refs = [ctx.metrics[metric_id] for metric_id in drill_resolved.metrics]
                drill_issues = validate_result(drill_resolved, drill_refs, drill_result, ctx.meta)
                drill_errors = [issue for issue in drill_issues if issue.level == "error"]
                if drill_errors:
                    raise SpecError(drill_errors[0].message, drill_errors[0].code)
                drill_chart = build_chart(drill_resolved, ctx.meta, drill_refs, drill_result)
                steps = [
                    _step_payload(
                        "s1",
                        1,
                        "整体趋势",
                        "先确认整体走势，并定位最大环比下跌月",
                        resolved,
                        compiled,
                        chart,
                        result,
                    ),
                    _step_payload(
                        "s2",
                        2,
                        f"{anomaly['label']} 的{dimension[1]}贡献",
                        f"拆解 {anomaly['label']} 的贡献来源",
                        drill_resolved,
                        drill_compiled,
                        drill_chart,
                        drill_result,
                    ),
                ]
            except Exception as exc:  # noqa: BLE001 - drilldown is best effort
                LOG.warning("diagnostic drilldown failed: %s", exc)
                diagnostic_note = f"自动下钻未完成（{type(exc).__name__}），已保留趋势结果"
                drill_result = None
                drill_resolved = None
                steps = []
        elif anomaly and route_skipped:
            pass
        else:
            if anomaly:
                diagnostic_note = (
                    f"已定位 {anomaly['label']} 环比下降，"
                    "但当前数据源没有可自动拆解的低基数维度"
                )
            else:
                diagnostic_note = "近 12 个月未发现明显的环比下跌月，未自动下钻"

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
    if len(steps) > 1 and anomaly and dimension:
        chart_payload["steps"] = steps
        chart_payload["diagnostic"] = {
            "anomaly": {
                "period": anomaly["label"],
                "start": anomaly["start"].isoformat(),
                "end": anomaly["end"].isoformat(),
                "pct": anomaly["pct"],
            },
            "dimension": {"field": dimension[0], "label": dimension[1]},
            "metric": anomaly["metric"],
        }
    yield {"event": "chart", "data": chart_payload}

    # ---------------- present ----------------
    yield record("present", "产出洞察", "start")
    insight_started = time.perf_counter()
    primitive_intent = resolved.intent in {"cohort", "funnel", "pareto", "period_compare"}
    primitive_ai = False
    try:
        if primitive_intent:
            insight_llm = MockLLM() if SETTINGS.data_egress == "strict" else ctx.llm
            if getattr(insight_llm, "name", "") == "mock":
                insight = insight_from_summary(chart.model_summary)
            else:
                primitive_ai = True
                try:
                    reply = insight_llm.write_insight(
                        ctx.meta,
                        resolved,
                        refs,
                        result,
                        issues,
                        analysis_kind=resolved.intent,
                        model_summary=chart.model_summary,
                        include_rows=False,
                    )
                except TypeError as exc:
                    # Custom/older adapters may predate the primitive summary
                    # keyword arguments; fall back to the basic signature rather
                    # than degrading the whole primitive insight to the template.
                    if "unexpected keyword" not in str(exc):
                        raise
                    reply = insight_llm.write_insight(ctx.meta, resolved, refs, result, issues)
                tokens_in += reply.tokens_in
                tokens_out += reply.tokens_out
                insight = Insight(**normalize_insight_payload(reply.data))
                insight.generated_by = reply.model
        elif len(steps) > 1 and drill_resolved is not None and drill_result is not None:
            step_infos = [
                {
                    "step_id": "s1",
                    "purpose": "整体趋势",
                    "spec": resolved,
                    "metrics": refs,
                    "result": result,
                    "issues": issues,
                },
                {
                    "step_id": "s2",
                    "purpose": steps[1]["purpose"],
                    "spec": drill_resolved,
                    "metrics": drill_refs,
                    "result": drill_result,
                    "issues": drill_issues,
                },
            ]
            insight_llm = MockLLM() if SETTINGS.data_egress == "strict" else ctx.llm
            if hasattr(insight_llm, "write_diagnostic_insight"):
                reply = insight_llm.write_diagnostic_insight(ctx.meta, step_infos)
            else:
                reply = insight_llm.write_insight(ctx.meta, resolved, refs, result, issues)
            tokens_in += reply.tokens_in
            tokens_out += reply.tokens_out
            insight = Insight(**normalize_insight_payload(reply.data))
            insight.generated_by = "local" if SETTINGS.data_egress == "strict" else reply.model
        else:
            insight_llm = MockLLM() if SETTINGS.data_egress == "strict" else ctx.llm
            reply = insight_llm.write_insight(ctx.meta, resolved, refs, result, issues)
            tokens_in += reply.tokens_in
            tokens_out += reply.tokens_out
            insight = Insight(**normalize_insight_payload(reply.data))
            insight.generated_by = "local" if SETTINGS.data_egress == "strict" else reply.model
    except Exception as exc:  # noqa: BLE001 - insight is best effort
        if primitive_intent:
            insight = insight_from_summary(chart.model_summary)
            insight.generated_by = "fallback"
            insight.caveats.append(f"AI 洞察生成失败，已回退摘要：{type(exc).__name__}")
        else:
            insight = Insight(
                headline="图表已生成，洞察生成失败",
                caveats=[f"洞察服务异常：{type(exc).__name__}"],
                generated_by="fallback",
            )
    grounding = {"s1": result, "s2": drill_result} if drill_result is not None else result
    if primitive_intent:
        if primitive_ai:
            insight = strip_ungrounded(
                insight,
                result,
                extra_candidates=summary_candidates(chart.model_summary),
            )
    else:
        insight = strip_ungrounded(insight, grounding)
    if diagnostic_note:
        insight.caveats.append(diagnostic_note)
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
        extra_steps = []
        if len(steps) > 1 and drill_resolved is not None and drill_result is not None:
            extra_steps = [
                {
                    "spec": drill_resolved,
                    "result": drill_result,
                    "anomaly": anomaly,
                }
            ]
        ctx.analysis_context = build_analysis_context(
            ctx.analysis_context,
            question,
            resolved,
            result,
            insight,
            turn_id,
            ctx.meta,
            extra_steps=extra_steps,
        )
        ctx.store.update_session_context(ctx.session_id, dump_context(ctx.analysis_context))
    except Exception:  # noqa: BLE001 - memory is an enhancement, never a blocker
        LOG.exception("failed to build analysis context")
    yield record(
        "present",
        "产出洞察",
        "done",
        latency_ms=int((time.perf_counter() - insight_started) * 1000),
        detail=f"{len(insight.facts)} 条数据事实 · {len(insight.hypotheses)} 条推测 · {caveat_total} 条口径说明",
    )

    if repairs > 0:
        try:
            ctx.store.add_planner_note(
                ctx.owner_id,
                ctx.meta.id,
                turn_id,
                question,
                reason="repaired",
                spec=resolved.model_dump(mode="json"),
                spec_role="repaired_spec",
                failed_spec=first_failed_spec,
                error_code=first_error_code or "REPAIRED",
                error_message=first_error_message or last_error or "自动修复后获得可执行计划",
                note="该问题经过自动修复，请复核修正后的查询计划",
            )
        except Exception:  # noqa: BLE001 - negative memory must never block a turn
            LOG.exception("failed to stage planner note for turn %s", turn_id)

    persist(
        "ok",
        spec=resolved.model_dump(mode="json"),
        sql=compiled.sql,
        chart=chart_payload,
        insight=insight.model_dump(mode="json"),
        result={"columns": result.columns, "rows": result.rows},
        steps=steps if len(steps) > 1 else None,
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
