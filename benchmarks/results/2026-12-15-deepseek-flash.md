# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v10", "insight": "v6", "report": "v3"}`
- Generated: 2026-12-15T12:34:54+00:00
- Cases: 39 (answerable 33)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- Latency p50/p95: 4178 / 6082 ms
- Estimated cost: $0.089629 ($0.002298/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 6133 ms | 6090/478 |
| customer_high_income_response | filter | answer | yes | 0 | 3784 ms | 6063/379 |
| customer_web_conversion | kpi | answer | yes | 0 | 5001 ms | 6083/398 |
| customer_category_amount | breakdown | answer | yes | 0 | 4091 ms | 6071/424 |
| customer_campaign_response | breakdown | answer | yes | 0 | 3748 ms | 6106/553 |
| customer_repurchase | kpi | answer | yes | 0 | 4261 ms | 6192/502 |
| customer_avg_income | kpi | answer | yes | 0 | 3486 ms | 6005/253 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 4096 ms | 6058/489 |
| customer_count | kpi | answer | yes | 0 | 3761 ms | 5980/244 |
| customer_avg_age | kpi | answer | yes | 0 | 4104 ms | 5995/212 |
| customer_response_by_education | breakdown | answer | yes | 0 | 4417 ms | 6091/476 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 4639 ms | 6084/475 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2261 ms | 4736/363 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 2539 ms | 4735/376 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 3763 ms | 6092/406 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 4473 ms | 6630/661 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 4203 ms | 6556/511 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 4432 ms | 6812/598 |
| retail_top_products | breakdown | answer | yes | 0 | 5257 ms | 6481/636 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 6986 ms | 6384/561 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 4361 ms | 6441/479 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 5214 ms | 6655/723 |
| retail_compare_gmv | compare | answer | yes | 0 | 3962 ms | 6347/442 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3279 ms | 6365/384 |
| retail_return_rate | trap | answer | yes | 0 | 3376 ms | 6305/333 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4879 ms | 6287/499 |
| retail_repurchase | rfm | answer | yes | 0 | 4828 ms | 6397/471 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 5329 ms | 1809/554 |
| retail_cohort_size | cohort | answer | yes | 0 | 6082 ms | 1809/553 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 4178 ms | 1809/679 |
| retail_top_country_orders | filter | answer | yes | 0 | 4982 ms | 6300/489 |
| retail_aov_12m | kpi | answer | yes | 0 | 4110 ms | 6349/377 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 3403 ms | 6313/296 |
| retail_uk_top_products | filter | answer | yes | 0 | 4635 ms | 6395/564 |
| retail_active_customers_12m | filter | answer | yes | 0 | 4072 ms | 6352/377 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 4173 ms | 6343/421 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 2991 ms | 4965/372 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 3786 ms | 4966/437 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 4973 ms | 6699/710 |
