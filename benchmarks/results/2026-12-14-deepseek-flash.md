# Query Benchmark

- Model: `deepseek-flash`
- Generated: 2026-12-14T14:11:10+00:00
- Cases: 36 (answerable 30)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- Latency p50/p95: 4242 / 5763 ms
- Estimated cost: $0.069406 ($0.001928/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 5439 ms | 4520/497 |
| customer_high_income_response | filter | answer | yes | 0 | 3996 ms | 4482/378 |
| customer_web_conversion | kpi | answer | yes | 0 | 3721 ms | 4504/398 |
| customer_category_amount | breakdown | answer | yes | 0 | 4070 ms | 4495/505 |
| customer_campaign_response | breakdown | answer | yes | 0 | 3642 ms | 4543/564 |
| customer_repurchase | kpi | answer | yes | 0 | 4194 ms | 4628/506 |
| customer_avg_income | kpi | answer | yes | 0 | 2872 ms | 4429/248 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 6567 ms | 4484/498 |
| customer_count | kpi | answer | yes | 0 | 3012 ms | 4405/231 |
| customer_avg_age | kpi | answer | yes | 0 | 3892 ms | 4418/228 |
| customer_response_by_education | breakdown | answer | yes | 0 | 5280 ms | 4521/489 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 4329 ms | 4503/480 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2130 ms | 3388/363 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 2352 ms | 3387/388 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 4488 ms | 4525/419 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 5763 ms | 5084/686 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 4242 ms | 5013/651 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 4324 ms | 5277/573 |
| retail_top_products | breakdown | answer | yes | 0 | 4513 ms | 4936/671 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 5165 ms | 5110/657 |
| retail_compare_gmv | compare | answer | yes | 0 | 4023 ms | 4804/448 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3673 ms | 4789/364 |
| retail_return_rate | trap | answer | yes | 0 | 3498 ms | 4760/303 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4250 ms | 4729/500 |
| retail_repurchase | rfm | answer | yes | 0 | 5563 ms | 4847/436 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 4289 ms | 3157/804 |
| retail_cohort_size | cohort | answer | yes | 0 | 7149 ms | 3157/863 |
| retail_top_country_orders | filter | answer | yes | 0 | 5615 ms | 4743/457 |
| retail_aov_12m | kpi | answer | yes | 0 | 5066 ms | 4804/372 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 5699 ms | 4767/344 |
| retail_uk_top_products | filter | answer | yes | 0 | 4144 ms | 4850/531 |
| retail_active_customers_12m | filter | answer | yes | 0 | 3196 ms | 4790/337 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 3638 ms | 4823/459 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 2372 ms | 3650/435 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 2683 ms | 3651/498 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 4751 ms | 5160/724 |
