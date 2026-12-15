# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v11", "insight": "v7", "report": "v3"}`
- Generated: 2026-12-15T14:01:25+00:00
- Cases: 40 (answerable 34)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Latency p50/p95: 4526 / 7354 ms
- Estimated cost: $0.098475 ($0.002462/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 6198 ms | 6381/535 |
| customer_high_income_response | filter | answer | yes | 0 | 3839 ms | 6342/392 |
| customer_web_conversion | kpi | answer | yes | 0 | 3521 ms | 6360/336 |
| customer_category_amount | breakdown | answer | yes | 0 | 3924 ms | 6355/491 |
| customer_campaign_response | breakdown | answer | yes | 0 | 4552 ms | 6392/581 |
| customer_repurchase | kpi | answer | yes | 0 | 3883 ms | 6469/498 |
| customer_avg_income | kpi | answer | yes | 0 | 4091 ms | 6284/250 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 4774 ms | 6342/503 |
| customer_count | kpi | answer | yes | 0 | 3129 ms | 6261/205 |
| customer_avg_age | kpi | answer | yes | 0 | 3693 ms | 6280/261 |
| customer_response_by_education | breakdown | answer | yes | 0 | 4469 ms | 6370/515 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 5079 ms | 6368/533 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2894 ms | 4949/332 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 3777 ms | 4948/401 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 4817 ms | 6430/501 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 5196 ms | 6884/641 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 6223 ms | 6807/556 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 7354 ms | 7054/591 |
| retail_top_products | breakdown | answer | yes | 0 | 9085 ms | 6729/741 |
| retail_followup_uk | followup | answer | yes | 0 | 13828 ms | 13912/981 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 4786 ms | 6646/566 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 4876 ms | 6695/494 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 4963 ms | 6905/621 |
| retail_compare_gmv | compare | answer | yes | 0 | 4682 ms | 6596/408 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 4285 ms | 6612/391 |
| retail_return_rate | trap | answer | yes | 0 | 4526 ms | 6554/336 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4813 ms | 6538/505 |
| retail_repurchase | rfm | answer | yes | 0 | 4585 ms | 6643/512 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3475 ms | 1879/666 |
| retail_cohort_size | cohort | answer | yes | 0 | 5778 ms | 1879/581 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 3782 ms | 1879/591 |
| retail_top_country_orders | filter | answer | yes | 0 | 3901 ms | 6551/394 |
| retail_aov_12m | kpi | answer | yes | 0 | 3900 ms | 6598/378 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 3926 ms | 6564/317 |
| retail_uk_top_products | filter | answer | yes | 0 | 5120 ms | 6647/702 |
| retail_active_customers_12m | filter | answer | yes | 0 | 4303 ms | 6586/347 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 4035 ms | 6593/439 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 4392 ms | 5146/392 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 3664 ms | 5147/433 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 7337 ms | 6945/767 |
