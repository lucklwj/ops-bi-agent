"""Offline golden benchmark for the query-planning pipeline.

Accuracy here means *executed result-set equivalence* against an independently
written reference SQL, not textual SQL similarity. The planner emits QuerySpec,
so comparing strings would be the wrong contract.

Examples:
    python scripts/benchmark.py --validate
    python scripts/benchmark.py --live
    python scripts/benchmark.py --live --limit 5 --category trend

Live mode needs the normal DEEPSEEK_API_KEY configuration. It uses a temporary
SQLite store, never the development/production database, and never passes a
golden reference spec or expected result into the model.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agent import TurnContext, run_turn  # noqa: E402
from backend.config import SETTINGS  # noqa: E402
from backend.duck import DuckSession  # noqa: E402
from backend.llm import build_llm  # noqa: E402
from backend.metadata import DatasetRegistry  # noqa: E402
from backend.models import QuerySpec  # noqa: E402
from backend.prompt_loader import PROMPT_VERSIONS  # noqa: E402
from backend.sqlguard import allowed_tables_for, guard_sql  # noqa: E402
from backend.store import Store  # noqa: E402
from backend.uploads import UPLOAD_ROOT, load_upload, save_upload  # noqa: E402

GOLDEN_DIR = ROOT / "benchmarks" / "golden"
CONFIG_PATH = ROOT / "benchmarks" / "config.yaml"
_FIXTURE_LOCK = threading.RLock()


def _load_cases(paths: list[Path] | None = None) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for path in paths or sorted(GOLDEN_DIR.glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        dataset = document.get("dataset")
        for raw in document.get("cases") or []:
            case = dict(raw)
            case["dataset"] = dataset
            cases.append(case)
    return cases


def _config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}


def _normalize_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    return str(value)


def _rows(columns: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    normalized = []
    for row in rows:
        normalized.append({column: _normalize_value(row[index] if index < len(row) else None) for index, column in enumerate(columns)})
    return normalized


def _canonical_table(columns: list[str], rows: list[list[Any]]) -> tuple[set[str], Counter[str]]:
    records = _rows(columns, rows)
    keys = []
    for record in records:
        keys.append(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str))
    return set(columns), Counter(keys)


def _same_result(
    columns: list[str],
    rows: list[list[Any]],
    reference: Any,
    *,
    ordered: bool = False,
    exact_rows: bool = True,
) -> bool:
    ref_columns = list(reference.columns)
    # Extra columns are tolerated (for example the cohort planner intentionally
    # returns all retained_mN columns), but every reference column must be present.
    if not set(ref_columns).issubset(set(columns)):
        return False

    def project(model_columns: list[str], model_rows: list[list[Any]]) -> list[dict[str, Any]]:
        indexes = {column: model_columns.index(column) for column in ref_columns}
        return [
            {
                column: _normalize_value(row[index] if index < len(row) else None)
                for column, index in indexes.items()
            }
            for row in model_rows
        ]

    model_table = project(columns, rows)
    ref_table = _rows(ref_columns, [list(row) for row in reference.rows])
    if exact_rows and len(model_table) != len(ref_table):
        return False
    if not exact_rows:
        # For an open-ended breakdown ("各国销售占比") a model may return more
        # rows than the reference top-N. Every reference row must still be present.
        model_counter = Counter(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in model_table)
        ref_counter = Counter(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in ref_table)
        return all(model_counter[key] >= count for key, count in ref_counter.items())
    if ordered:
        model_keys = [json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in model_table]
        ref_keys = [json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in ref_table]
        return model_keys == ref_keys
    model_counter = Counter(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in model_table)
    ref_counter = Counter(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) for record in ref_table)
    return model_counter == ref_counter


def _materialize_fixture(case: dict[str, Any], store: Store) -> dict[str, Any] | None:
    # project_uploads uses a module-level STORE and storage switches.  Keep
    # fixture construction serialized so two concurrent benchmark cases cannot
    # observe each other's temporary module state.
    with _FIXTURE_LOCK:
        return _materialize_fixture_locked(case, store)


def _materialize_fixture_locked(case: dict[str, Any], store: Store) -> dict[str, Any] | None:
    """Build an upload/project fixture for a benchmark case using local storage."""
    fixture = case.get("fixture")
    if not fixture:
        return None
    kind = str(fixture.get("kind") or "upload")
    owner = "benchmark"

    if kind == "upload":
        from backend import uploads as uploads_module

        filename = str(fixture.get("filename") or "fixture.csv")
        payload = str(fixture.get("csv") or "").encode("utf-8")
        original_storage = uploads_module.storage_enabled
        uploads_module.storage_enabled = lambda _settings: False
        try:
            saved = save_upload(filename, payload, owner)
        finally:
            uploads_module.storage_enabled = original_storage
        loaded = load_upload(saved["upload_id"], owner)
        if loaded is None:
            raise RuntimeError(f"fixture upload not loadable: {saved['upload_id']}")
        return {
            "meta": loaded["meta"],
            "metrics": loaded["metrics"],
            "duck_path": loaded["duck_path"],
            "cleanup": lambda: shutil.rmtree(
                UPLOAD_ROOT / saved["upload_id"], ignore_errors=True
            ),
        }

    if kind == "project":
        from backend import project_uploads as project_module
        from backend import uploads as uploads_module

        old_store = project_module.STORE
        old_project_storage = project_module.storage_enabled
        old_upload_storage = uploads_module.storage_enabled
        project_module.STORE = store
        project_module.storage_enabled = lambda _settings: False
        uploads_module.storage_enabled = lambda _settings: False
        project_id = ""
        try:
            raw_files = list(fixture.get("files") or [])
            file_specs = []
            for item in raw_files:
                name = str(item.get("filename") or "table.csv")
                data = str(item.get("csv") or "").encode("utf-8")
                file_specs.append((name, data))
            project = project_module.create_project(
                owner,
                str(fixture.get("name") or "benchmark project"),
                [{"filename": name, "size": len(data)} for name, data in file_specs],
            )
            project_id = str(project["project_id"])
            for target, (name, data) in zip(project["files"], file_specs):
                temp = tempfile.NamedTemporaryFile(delete=False, suffix=".upload")
                temp.write(data)
                temp.close()
                project_module.direct_upload(
                    owner,
                    project_id,
                    str(target["file_id"]),
                    Path(temp.name),
                    name,
                )
            store.update_upload(project_id, status="processing", error=None)
            for file in store.list_upload_files(project_id, owner):
                store.update_upload_file(file["file_id"], status="processing", error=None)
            project_module.process_project_job(project_id, owner)
            project_module.confirm_project_relations(
                owner,
                project_id,
                str(fixture["primary_table"]),
                list(fixture.get("relations") or []),
            )
            loaded = uploads_module.load_upload(project_id, owner)
            if loaded is None:
                raise RuntimeError(f"fixture project not loadable: {project_id}")
        finally:
            project_module.STORE = old_store
            project_module.storage_enabled = old_project_storage
            uploads_module.storage_enabled = old_upload_storage
        return {
            "meta": loaded["meta"],
            "metrics": loaded["metrics"],
            "duck_path": loaded["duck_path"],
            "cleanup": lambda: shutil.rmtree(UPLOAD_ROOT / project_id, ignore_errors=True),
        }

    raise RuntimeError(f"unsupported benchmark fixture kind: {kind}")


def _seed_planner_notes(
    case: dict[str, Any],
    store: Store,
    meta: Any,
) -> None:
    """Seed case-local negative memory; approval is explicit in the fixture."""
    for index, note in enumerate(case.get("planner_notes") or []):
        if not isinstance(note, dict) or not note.get("question"):
            continue
        record = store.add_planner_note(
            "local",
            meta.id,
            f"bench-{case['id']}-{index}",
            str(note["question"]),
            reason=str(note.get("reason") or "repaired"),
            spec=note.get("spec"),
            spec_role=note.get("spec_role"),
            failed_spec=note.get("failed_spec"),
            error_code=note.get("error_code"),
            error_message=note.get("error_message"),
            note=note.get("note"),
        )
        if note.get("status", "approved") == "approved":
            store.set_planner_note_status(record["note_id"], "local", "approved")


def _query_reference(
    dataset: str,
    sql: str,
    meta: Any,
    *,
    duck_path: Path | None = None,
) -> Any:
    allowed = allowed_tables_for(meta)
    guarded = guard_sql(sql, allowed)
    if not guarded.ok:
        raise RuntimeError(f"reference SQL rejected by guard: {guarded.reason}")
    path = duck_path or SETTINGS.prepared_dir / f"{dataset}.duckdb"
    duck = DuckSession(path, read_only=True)
    try:
        return duck.query(sql, 5000)
    finally:
        duck.close()


def validate(cases: list[dict[str, Any]], registry: DatasetRegistry) -> dict[str, Any]:
    results = []
    for case in cases:
        item = {
            "id": case["id"],
            "dataset": case["dataset"],
            "category": case.get("category"),
            "expected": case.get("expected"),
            "ok": True,
        }
        if case.get("expected") == "answer":
            fixture = None
            try:
                if case.get("fixture"):
                    with tempfile.TemporaryDirectory(prefix="bi-bench-fixture-") as tmp:
                        store = Store(Path(tmp) / "fixture.sqlite3")
                        try:
                            fixture = _materialize_fixture(case, store)
                            meta = fixture["meta"]
                            result = _query_reference(
                                case["dataset"],
                                case["reference_sql"],
                                meta,
                                duck_path=fixture["duck_path"],
                            )
                        finally:
                            if fixture is not None:
                                fixture["cleanup"]()
                            store.close()
                else:
                    meta = registry.get(case["dataset"])
                    if not meta.ready:
                        raise RuntimeError(meta.missing_reason or "dataset not ready")
                    result = _query_reference(case["dataset"], case["reference_sql"], meta)
                item["reference_rows"] = result.row_count
            except Exception as exc:  # noqa: BLE001
                item["ok"] = False
                item["error"] = f"{type(exc).__name__}: {exc}"
        results.append(item)
    failures = [item for item in results if not item["ok"]]
    return {
        "mode": "validate",
        "cases": len(cases),
        "prompt_versions": dict(PROMPT_VERSIONS),
        "categories": dict(Counter(case.get("category", "unknown") for case in cases)),
        "failures": failures,
        "ok": not failures,
    }


def live(
    cases: list[dict[str, Any]],
    registry: DatasetRegistry,
    config: dict[str, Any],
) -> dict[str, Any]:
    llm = build_llm()
    if getattr(llm, "name", "mock") != "deepseek":
        raise RuntimeError("live benchmark requires a configured DeepSeek key; use --validate for offline checks")
    pricing = config.get("pricing") or {}
    input_price = float(pricing.get("input_per_million_usd", 0))
    output_price = float(pricing.get("output_per_million_usd", 0))
    results = []
    started = time.perf_counter()
    for case in cases:
        fixture = None
        meta = None
        if not case.get("fixture"):
            meta = registry.get(case["dataset"])
            if not meta.ready:
                results.append({"id": case["id"], "error": "dataset not ready", "status": "error"})
                continue
        case_started = time.perf_counter()
        events: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="bi-bench-") as tmp:
            store = Store(Path(tmp) / "bench.sqlite3")
            try:
                if case.get("fixture"):
                    fixture = _materialize_fixture(case, store)
                    meta = fixture["meta"]
                    metrics = fixture["metrics"]
                    duck_path = fixture["duck_path"]
                else:
                    assert meta is not None
                    metrics = registry.metrics(meta.id)
                    duck_path = registry.template_path(meta.id)
                _seed_planner_notes(case, store, meta)
                session_id = store.add_session(meta.id, meta.name, "fixture" if fixture else "builtin")
                duck = DuckSession(duck_path, read_only=True)
                ctx = TurnContext(
                    session_id=session_id,
                    meta=meta,
                    metrics=metrics,
                    duck=duck,
                    store=store,
                    llm=llm,
                    mode="deepseek",
                )
                questions = case.get("turns") or [case.get("question", "")]
                previous_spec = None
                all_turn_events: list[list[dict[str, Any]]] = []
                events: list[dict[str, Any]] = []
                failed = False
                try:
                    for turn in questions:
                        question = turn.get("question", "") if isinstance(turn, dict) else str(turn)
                        events = list(run_turn(ctx, question, previous=previous_spec))
                        all_turn_events.append(events)
                        chart_turn = next(
                            (event["data"] for event in events if event["event"] == "chart"),
                            None,
                        )
                        previous_spec = None
                        if chart_turn and chart_turn.get("spec"):
                            try:
                                previous_spec = QuerySpec(**chart_turn["spec"])
                            except Exception:  # noqa: BLE001 - a malformed chart spec falls back to no history
                                previous_spec = None
                except Exception:
                    failed = True
                    raise
                finally:
                    duck.close()
                    if failed and fixture is not None:
                        fixture["cleanup"]()
                        fixture = None
            finally:
                store.close()
        elapsed_ms = int((time.perf_counter() - case_started) * 1000)
        done = next((event["data"] for event in events if event["event"] == "done"), {}) or {}
        total_tokens_in = 0
        total_tokens_out = 0
        for turn_events in all_turn_events:
            turn_done = next(
                (event["data"] for event in turn_events if event["event"] == "done"),
                {},
            ) or {}
            turn_tokens = turn_done.get("tokens") or {}
            total_tokens_in += int(turn_tokens.get("in") or 0)
            total_tokens_out += int(turn_tokens.get("out") or 0)
        error = next((event["data"] for event in events if event["event"] == "error"), None)
        clarify = next((event["data"] for event in events if event["event"] == "clarify"), None)
        chart = next((event["data"] for event in events if event["event"] == "chart"), None)
        insight = next((event["data"] for event in events if event["event"] == "insight"), None)
        expected = case.get("expected")
        result: dict[str, Any] = {
            "id": case["id"],
            "category": case.get("category"),
            "dataset": case["dataset"],
            "expected": expected,
            "status": done.get("status") or "error",
            "repairs": int(done.get("repairs") or 0),
            "turns": len(questions),
            "latency_ms": elapsed_ms,
            "tokens_in": total_tokens_in,
            "tokens_out": total_tokens_out,
            "sql": (chart or {}).get("sql"),
            "assumptions": ((chart or {}).get("spec") or {}).get("assumptions") or [],
            "caveats": (insight or {}).get("caveats") or [],
            "error_code": ((error or {}).get("error") or {}).get("code"),
        }
        result["cost_usd"] = round(
            result["tokens_in"] / 1e6 * input_price + result["tokens_out"] / 1e6 * output_price,
            6,
        )
        result["hallucination_violation"] = any(
            "无法回溯" in str(caveat) for caveat in result.get("caveats", [])
        )
        passed = False
        if expected == "answer":
            if chart and done.get("status") == "ok":
                try:
                    reference = _query_reference(
                        case["dataset"],
                        case["reference_sql"],
                        meta,
                        duck_path=fixture["duck_path"] if fixture else None,
                    )
                    passed = _same_result(
                        chart.get("columns") or [],
                        chart.get("rows") or [],
                        reference,
                        ordered=bool(case.get("ordered")),
                        exact_rows=bool(case.get("exact_rows", case.get("category") != "breakdown")),
                    )
                except Exception as exc:  # noqa: BLE001
                    result["error"] = f"reference failed: {exc}"
        elif expected == "clarify":
            passed = bool(clarify) and done.get("status") == "needs_clarification"
        elif expected == "capability":
            notes = [*(result.get("assumptions") or []), *(result.get("caveats") or [])]
            states_gap = any(
                any(token in str(note) for token in ("无法", "没有", "不能", "缺失", "替代", "快照"))
                for note in notes
            )
            passed = bool(
                (not chart and bool(error or done.get("status") in {"error", "empty"}))
                or (chart and states_gap)
            )
        result["correct"] = passed
        result["first_pass"] = bool(passed and expected == "answer" and result["repairs"] == 0)
        results.append(result)
        if fixture is not None:
            fixture["cleanup"]()

    answer = [item for item in results if item.get("expected") == "answer"]
    repaired = [item for item in answer if item.get("repairs", 0) > 0]
    healed = [item for item in repaired if item.get("correct")]
    capability = [item for item in results if item.get("expected") == "capability"]
    ambiguous = [item for item in results if item.get("expected") == "clarify"]
    false_clarify = [item for item in answer if item.get("status") == "needs_clarification"]
    false_refusal = [
        item for item in answer if item.get("status") in {"error", "empty"}
    ]
    hallucination_violations = [
        item for item in answer if item.get("hallucination_violation")
    ]
    latencies = sorted(item.get("latency_ms", 0) for item in results)

    def percentile(values: list[int], fraction: float) -> int:
        if not values:
            return 0
        index = min(len(values) - 1, max(0, int(round(fraction * (len(values) - 1)))))
        return values[index]

    summary = {
        "mode": "live",
        "model": getattr(getattr(llm, "settings", None), "llm_model", None)
        or getattr(llm, "name", "deepseek"),
        "prompt_versions": dict(PROMPT_VERSIONS),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cases": len(results),
        "answerable": len(answer),
        "first_pass_accuracy": round(sum(1 for item in answer if item.get("first_pass")) / len(answer), 4) if answer else 0.0,
        "final_accuracy": round(sum(1 for item in answer if item.get("correct")) / len(answer), 4) if answer else 0.0,
        "self_heal_rate": round(len(healed) / len(repaired), 4) if repaired else 0.0,
        "capability_accuracy": round(sum(1 for item in capability if item.get("correct")) / len(capability), 4) if capability else 0.0,
        "clarification_accuracy": round(sum(1 for item in ambiguous if item.get("correct")) / len(ambiguous), 4) if ambiguous else 0.0,
        "false_clarification_rate": round(len(false_clarify) / len(answer), 4) if answer else 0.0,
        "false_refusal_rate": round(len(false_refusal) / len(answer), 4) if answer else 0.0,
        "hallucination_violation_rate": round(
            len(hallucination_violations) / len(answer), 4
        ) if answer else 0.0,
        "hallucination_violations": len(hallucination_violations),
        "latency_ms": {
            "p50": percentile(latencies, 0.5),
            "p95": percentile(latencies, 0.95),
            "max": latencies[-1] if latencies else 0,
        },
        "tokens": {
            "in": sum(item.get("tokens_in", 0) for item in results),
            "out": sum(item.get("tokens_out", 0) for item in results),
        },
        "estimated_cost_usd": round(sum(item.get("cost_usd", 0) for item in results), 6),
        "per_case_cost_usd": round(
            (sum(item.get("cost_usd", 0) for item in results) / len(results)) if results else 0,
            6,
        ),
        "categories": dict(Counter(item.get("category") or "unknown" for item in results)),
    }
    return {
        "summary": summary,
        "cases": results,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Query Benchmark",
        "",
        f"- Model: `{summary['model']}`",
        f"- Prompt versions: `{json.dumps(summary.get('prompt_versions') or {}, ensure_ascii=False)}`",
        f"- Generated: {summary['generated_at']}",
        f"- Cases: {summary['cases']} (answerable {summary['answerable']})",
        f"- First-pass accuracy: {summary['first_pass_accuracy']:.1%}",
        f"- Final accuracy: {summary['final_accuracy']:.1%}",
        f"- Self-heal rate: {summary['self_heal_rate']:.1%}",
        f"- Capability-gap handling: {summary['capability_accuracy']:.1%}",
        f"- Clarification accuracy: {summary['clarification_accuracy']:.1%}",
        f"- False clarification rate: {summary.get('false_clarification_rate', 0):.1%}",
        f"- False refusal rate: {summary.get('false_refusal_rate', 0):.1%}",
        f"- Hallucination/grounding violation rate (answerable): {summary.get('hallucination_violation_rate', 0):.1%} ({summary.get('hallucination_violations', 0)}/{summary.get('answerable', 0)})",
        f"- Latency p50/p95: {summary['latency_ms']['p50']} / {summary['latency_ms']['p95']} ms",
        f"- Estimated cost: ${summary['estimated_cost_usd']:.6f} (${summary['per_case_cost_usd']:.6f}/case)",
        "",
        "Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.",
        "The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.",
        "",
        "| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for item in report["cases"]:
        lines.append(
            f"| {item['id']} | {item.get('category', '')} | {item.get('expected', '')} | "
            f"{'yes' if item.get('correct') else 'no'} | {item.get('repairs', 0)} | "
            f"{item.get('latency_ms', 0)} ms | {item.get('tokens_in', 0)}/{item.get('tokens_out', 0)} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--validate", action="store_true", help="validate corpus and execute reference SQL")
    parser.add_argument("--live", action="store_true", help="run the configured DeepSeek model")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--category", default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    if not args.validate and not args.live:
        args.validate = True
    cases = _load_cases()
    if args.category:
        cases = [case for case in cases if case.get("category") == args.category]
    if args.limit:
        cases = cases[: args.limit]
    registry = DatasetRegistry()
    if args.validate:
        report = validate(cases, registry)
    else:
        report = live(cases, registry, _config())
    output = args.output
    if output is None:
        output = ROOT / "data" / "benchmarks" / f"{'validate' if args.validate else 'live'}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(
        json.dumps(
            report.get("summary")
            or {
                key: report[key]
                for key in ("mode", "cases", "prompt_versions", "ok", "categories")
                if key in report
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"report: {output}")
    if not args.validate and report.get("summary"):
        output.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
        print(f"markdown: {output.with_suffix('.md')}")
    return 0 if (args.validate and report.get("ok")) or (args.live) else 1


if __name__ == "__main__":
    raise SystemExit(main())
