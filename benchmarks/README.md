# Offline Query Benchmark

This directory contains the versioned golden question set and the runner for
the query-planning pipeline. It is a **small engineering regression benchmark**,
not a claim of parity with Dataherald/WrenAI or a statistically representative
evaluation.

## What is measured

The model does not write SQL in this product. It emits a structured `QuerySpec`
which the compiler turns into read-only SQL. Therefore accuracy is defined as
**executed result-set equivalence against an independently written reference
SQL**, not SQL text similarity.

- Reference columns must appear in the model result; extra columns are allowed
  (for example, a cohort result may contain all `retained_mN` columns).
- For explicit trends, comparisons, Top-N, scalar and cohort cases, the row
  count and rows must match.
- For open-ended breakdowns, the reference rows must be a subset of the model
  result; a model may return more groups than the reference top-N.
- Numeric values use a small absolute/relative tolerance; nulls must match.
- `capability` cases accept either a refusal or an explicit, correctly scoped
  fallback that states the missing capability (for example, no category column).
- `clarify` cases require a `clarify` event with no chart and a
  `needs_clarification` terminal status.

## Corpus

- `golden/online_retail_ii.yaml` — 27 cases.
- `golden/customer_personality.yaml` — 15 cases.
- `golden/upload_fixtures.yaml` — 5 cases (upload, funnel, negative-memory
  bad-example, Value Linking clarification, multi-table project).
- **Total: 47** cases covering trend, compare, filter, breakdown, cohort, Pareto
  CR80, standard period comparison, multi-turn follow-up (including reset and
  omitted-metric follow-up), upload, funnel, negative memory, multi-table, Value
  Linking clarification, RFM, metric/capability traps, ambiguous clarification,
  and capability gaps.
- All cases use the built-in datasets. Customer uploaded data is never used by
  this benchmark.
- Reference SQL is reviewed as code and is not generated from the planner's
  preset questions. `--validate` runs the guard and read-only DuckDB against it.
- The corpus intentionally avoids comparing a model answer with a hard-coded
  derivative of the same compiler implementation.

## Run

```powershell
# Offline: validate YAML, reference SQL and guard against prepared datasets.
.venv\Scripts\python.exe scripts\benchmark.py --validate

# Live: explicit DeepSeek calls; requires the normal DEEPSEEK_API_KEY config.
.venv\Scripts\python.exe scripts\benchmark.py --live

# Slice one category (useful when iterating on a prompt).
.venv\Scripts\python.exe scripts\benchmark.py --live --category clarify
```

Rules for live runs:

- They use a temporary SQLite store and a fresh session per case; no production
  database is written.
- The model gets only the natural-language question, the dataset schema and
  semantics; it never receives the reference SQL, expected result or golden
  spec.
- CI uses mock mode and never calls a paid model endpoint.
- Latency and token usage come from the `done` event; costs use
  `config.yaml` pricing and are labelled as estimates.

## Latest recorded live run

Recorded 2026-12-15 (UTC) against `deepseek-flash`, current prompt versions
`planner v13` / `insight v8` / `report v3` / `router v1`:

| Metric | Result |
|---|---:|
| Cases | 47 (40 answerable, 2 capability, 5 ambiguous/value-link) |
| First-pass accuracy | **100.0%** (40/40) |
| Final accuracy | **100.0%** (40/40) |
| Self-heal rate | 0.0% (no repairs were needed) |
| Capability-gap handling | **100.0%** (2/2) |
| Clarification accuracy | **100.0%** (5/5) |
| False clarification / refusal | **0.0% / 0.0%** |
| Hallucination/grounding violation rate (answerable) | **7.5%** (3/40, dropped-claim proxy) |
| Latency p50 / p95 | **3,964 / 10,884 ms** |
| Tokens in / out | 314,238 / 23,970 |
| Estimated cost | **$0.1230** (~$0.00262/case) |

Raw artifacts: [`results/2026-12-15-deepseek-flash-v13.json`](results/2026-12-15-deepseek-flash-v13.json)
and its Markdown companion. The 47-case corpus includes three two-turn
follow-ups (including reset and omitted-metric follow-up), upload/project
fixtures, funnel, negative-memory bad-example and Value Linking clarification;
turn tokens and latency are cumulative. The hallucination figure is a
conservative proxy based on grounding-drop caveats over answerable cases, not a
human adjudication of every sentence. This is one model run, not a population
estimate; see the limitations above. A repeated run can move clarification
behaviour, so always compare runs with the same prompt/model/date context.

Previous baseline:
[`results/2026-12-15-deepseek-flash-v12.json`](results/2026-12-15-deepseek-flash-v12.json)
— planner v12, insight v7; [`results/2026-12-15-deepseek-flash-v11-insight-v7.json`](results/2026-12-15-deepseek-flash-v11-insight-v7.json)
— planner v11, insight v7, 40 cases; [`results/2026-12-15-deepseek-flash-v11.json`](results/2026-12-15-deepseek-flash-v11.json)
— planner v11, insight v6, 40 cases; [`results/2026-12-15-deepseek-flash.json`](results/2026-12-15-deepseek-flash.json)
— planner v10, 39 cases; and the older
[`results/2026-12-14-deepseek-flash.json`](results/2026-12-14-deepseek-flash.json)
— planner v7, 36 cases.

## Metrics

- **First-pass accuracy**: correct answerable cases with zero repairs, divided
  by all answerable cases.
- **Final accuracy**: correct after ≤3 repairs, divided by all answerable cases.
- **Self-heal rate**: repaired-but-correct divided by cases that needed repair.
- **Capability-gap handling**: either a refusal or a caveated nearest fallback
  for questions the dataset cannot answer as asked.
- **Clarification accuracy**: ambiguous cases that returned a clarify event
  instead of fabricating a chart.
- **p50/p95**: end-to-end planning + execution + insight latency for all cases
  in the run, in milliseconds.
- **Cost**: input/output tokens × explicit USD-per-million pricing in
  `config.yaml`; this is an estimate, not a bill.

## Honest limitations

- 40 answerable cases are enough to catch regressions and prompt drift, not to
  establish a general accuracy rate.
- Model sampling is not perfectly deterministic even at temperature 0; report
  the model name, date and prompt version with every run. A single changed
  prompt can move clarification behaviour.
- The reference SQL is authored by the same project team; independent review
  of the corpus remains valuable.
- The corpus does not yet include multi-table uploaded datasets (P2).
