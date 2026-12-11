"""Phase 3 smoke test against a live model endpoint (S1-S4, S6).

Never prints the API key. Run with the project virtualenv:

    python scripts/smoke_real.py                 # against 127.0.0.1:8000 (real key)
    python scripts/smoke_real.py --base http://127.0.0.1:8001
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent

# DeepSeek published list price for deepseek-flash (peak, cache-miss), USD / 1M tokens.
PRICE_INPUT = 0.30
PRICE_OUTPUT = 1.20


def client() -> httpx.Client:
    return httpx.Client(timeout=180, trust_env=False)


def stream(base: str, session_id: str, question: str, spec: dict | None = None) -> dict:
    payload: dict = {"session_id": session_id, "question": question}
    if spec:
        payload["spec"] = spec
    started = time.perf_counter()
    first_event_ms = None
    events: list[dict] = []
    with client() as http:
        with http.stream("POST", f"{base}/api/chat/stream", json=payload) as response:
            if response.status_code != 200:
                raise RuntimeError(f"stream HTTP {response.status_code}: {response.read()[:300]!r}")
            name = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: ") and name:
                    if first_event_ms is None:
                        first_event_ms = int((time.perf_counter() - started) * 1000)
                    events.append({"event": name, "data": json.loads(line[6:])})
    total_ms = int((time.perf_counter() - started) * 1000)
    return {"events": events, "first_event_ms": first_event_ms, "total_ms": total_ms}


def summarize(result: dict) -> dict:
    events = result["events"]
    names = [event["event"] for event in events]
    done = next((event["data"] for event in events if event["event"] == "done"), None)
    error = next((event["data"] for event in events if event["event"] == "error"), None)
    chart = next((event["data"] for event in events if event["event"] == "chart"), None)
    insight = next((event["data"] for event in events if event["event"] == "insight"), None)
    return {
        "sequence": names,
        "first_event_ms": result["first_event_ms"],
        "total_ms": result["total_ms"],
        "done_status": (done or {}).get("status"),
        "repairs": (done or {}).get("repairs"),
        "turn_id": (done or {}).get("turn_id"),
        "error": error,
        "sql": (chart or {}).get("sql"),
        "chart_type": ((chart or {}).get("chart") or {}).get("type"),
        "row_count": (chart or {}).get("row_count"),
        "assumptions": ((chart or {}).get("spec") or {}).get("assumptions"),
        "headline": (insight or {}).get("headline"),
        "bullets": [item.get("text") for item in (insight or {}).get("bullets", [])],
        "caveats": (insight or {}).get("caveats"),
        "generated_by": (insight or {}).get("generated_by"),
    }


def turn_detail(base: str, turn_id: str) -> dict:
    with client() as http:
        response = http.get(f"{base}/api/turns/{turn_id}")
        return response.json()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    base = args.base

    report: dict = {"base": base, "checks": {}}
    with client() as http:
        health = http.get(f"{base}/api/health").json()
    report["mode"] = health["llm"]
    if health["llm"]["mode"] != "deepseek":
        print(json.dumps({"fatal": "model is not in deepseek mode", "llm": health["llm"]}, ensure_ascii=False))
        return 2

    with client() as http:
        datasets = http.get(f"{base}/api/datasets").json()["datasets"]
        dataset = next(item for item in datasets if item["id"] == "online_retail_ii")
        session = http.post(f"{base}/api/sessions", json={"dataset_id": dataset["id"]}).json()
    sid = session["session_id"]
    report["session_id"] = sid

    # S1 -- core question, model must plan it from scratch
    s1 = summarize(stream(base, sid, "近 12 个月 GMV 月度趋势"))
    report["checks"]["S1_trend"] = {
        key: s1[key]
        for key in ("first_event_ms", "total_ms", "done_status", "repairs", "chart_type", "row_count", "generated_by", "headline")
    }
    report["checks"]["S1_trend"]["sql_has_guard"] = bool(s1["sql"] and "NOT is_cancelled" in s1["sql"])
    report["checks"]["S1_trend"]["caveats"] = s1["caveats"]
    report["checks"]["S1_trend"]["grounding_removed"] = any("无法回溯" in caveat for caveat in (s1["caveats"] or []))

    # S2 -- capability gap: retail data has no channel/conversion metric
    s2 = summarize(stream(base, sid, "对比各渠道下单用户的转化率"))
    report["checks"]["S2_capability"] = {
        "sequence": s2["sequence"],
        "error_code": (s2["error"] or {}).get("error", {}).get("code"),
        "chart_type": s2["chart_type"],
        "assumptions": s2["assumptions"],
        "headline": s2["headline"],
    }

    # S3 -- multi-turn patch on a KPI
    s3a = summarize(stream(base, sid, "复购客户占比与销售贡献"))
    s3b = summarize(stream(base, sid, "只看近三个月有复购的用户"))
    detail = turn_detail(base, s3b["turn_id"]) if s3b["turn_id"] else {}
    report["checks"]["S3_multiturn"] = {
        "base_done": s3a["done_status"],
        "followup_done": s3b["done_status"],
        "followup_sql_has_recency": bool(detail.get("sql") and "r_days" in detail["sql"]),
        "followup_sql_has_repurchase_filter": bool(detail.get("sql") and "f_orders" in detail["sql"]),
        "followup_headline": s3b["headline"],
    }

    # S4 -- grounding kept intact (no stripped claims)
    report["checks"]["S4_grounding"] = {
        "generated_by": s3a["generated_by"],
        "grounding_removed": any("无法回溯" in caveat for caveat in (s3a["caveats"] or [])),
        "bullets": s3a["bullets"][:3],
    }

    # S6 -- tokens, latency and cost estimate from persisted turns
    usage = []
    for turn_id in (s1["turn_id"], s3a["turn_id"], s3b["turn_id"]):
        if not turn_id:
            continue
        detail = turn_detail(base, turn_id)
        usage.append(
            {
                "turn_id": turn_id,
                "question": detail.get("question"),
                "latency_ms": detail.get("latency_ms"),
                "tokens_in": detail.get("tokens_in"),
                "tokens_out": detail.get("tokens_out"),
                "repairs": detail.get("repairs"),
                "mode": detail.get("mode"),
            }
        )
    total_in = sum(item["tokens_in"] or 0 for item in usage)
    total_out = sum(item["tokens_out"] or 0 for item in usage)
    report["checks"]["S6_usage"] = {
        "turns": usage,
        "total_tokens_in": total_in,
        "total_tokens_out": total_out,
        "estimated_cost_usd": round(total_in / 1e6 * PRICE_INPUT + total_out / 1e6 * PRICE_OUTPUT, 6),
    }

    # HTTP error envelope
    with client() as http:
        not_found = http.get(f"{base}/api/turns/does-not-exist")
        bad_body = http.post(f"{base}/api/sessions", json={})
    report["checks"]["http_errors"] = {
        "404": {"status": not_found.status_code, "code": not_found.json()["error"]["code"]},
        "422": {"status": bad_body.status_code, "code": bad_body.json()["error"]["code"]},
    }

    out = ROOT / "data" / "smoke-real.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nreport saved to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
