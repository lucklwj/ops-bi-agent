# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v11", "insight": "v6", "report": "v3"}`
- Generated: 2026-12-15T13:25:04+00:00
- Cases: 40 (answerable 34)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Latency p50/p95: 4163 / 5811 ms
- Estimated cost: $0.097223 ($0.002431/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 5811 ms | 6274/509 |
| customer_high_income_response | filter | answer | yes | 0 | 5053 ms | 6237/408 |
| customer_web_conversion | kpi | answer | yes | 0 | 3941 ms | 6258/335 |
| customer_category_amount | breakdown | answer | yes | 0 | 3788 ms | 6253/416 |
| customer_campaign_response | breakdown | answer | yes | 0 | 4763 ms | 6288/569 |
| customer_repurchase | kpi | answer | yes | 0 | 4617 ms | 6367/465 |
| customer_avg_income | kpi | answer | yes | 0 | 3990 ms | 6182/238 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 4232 ms | 6244/509 |
| customer_count | kpi | answer | yes | 0 | 3443 ms | 6161/214 |
| customer_avg_age | kpi | answer | yes | 0 | 3647 ms | 6175/255 |
| customer_response_by_education | breakdown | answer | yes | 0 | 3943 ms | 6274/513 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 5675 ms | 6264/481 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2242 ms | 4917/374 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 3844 ms | 4916/405 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 4163 ms | 6272/412 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 4401 ms | 6815/639 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 5857 ms | 6742/731 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 5565 ms | 6995/680 |
| retail_top_products | breakdown | answer | yes | 0 | 5244 ms | 6660/643 |
| retail_followup_uk | followup | answer | yes | 0 | 7782 ms | 13501/960 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 5282 ms | 6560/548 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 4597 ms | 6621/478 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 4772 ms | 6835/634 |
| retail_compare_gmv | compare | answer | yes | 0 | 3695 ms | 6528/433 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3702 ms | 6536/404 |
| retail_return_rate | trap | answer | yes | 0 | 3472 ms | 6484/339 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4207 ms | 6459/505 |
| retail_repurchase | rfm | answer | yes | 0 | 4222 ms | 6571/492 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3997 ms | 1809/592 |
| retail_cohort_size | cohort | answer | yes | 0 | 3951 ms | 1809/592 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 4142 ms | 1809/679 |
| retail_top_country_orders | filter | answer | yes | 0 | 4021 ms | 6474/446 |
| retail_aov_12m | kpi | answer | yes | 0 | 4000 ms | 6509/338 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 3254 ms | 6491/315 |
| retail_uk_top_products | filter | answer | yes | 0 | 4828 ms | 6577/609 |
| retail_active_customers_12m | filter | answer | yes | 0 | 3844 ms | 6528/381 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 4383 ms | 6533/438 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 3491 ms | 5146/495 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 2502 ms | 5147/420 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 4258 ms | 6894/598 |
