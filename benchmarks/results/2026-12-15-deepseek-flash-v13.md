# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v13", "insight": "v8", "report": "v3", "router": "v1"}`
- Generated: 2026-12-15T16:05:46+00:00
- Cases: 47 (answerable 40)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Hallucination/grounding violation rate (answerable): 7.5% (3/40)
- Latency p50/p95: 3964 / 10884 ms
- Estimated cost: $0.123033 ($0.002618/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 12400 ms | 6612/499 |
| customer_high_income_response | filter | answer | yes | 0 | 4650 ms | 6573/428 |
| customer_web_conversion | kpi | answer | yes | 0 | 4575 ms | 6612/342 |
| customer_category_amount | breakdown | answer | yes | 0 | 3659 ms | 6589/439 |
| customer_campaign_response | breakdown | answer | yes | 0 | 3923 ms | 6624/561 |
| customer_repurchase | kpi | answer | yes | 0 | 4044 ms | 6705/512 |
| customer_avg_income | kpi | answer | yes | 0 | 3197 ms | 6526/247 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 4664 ms | 6576/467 |
| customer_count | kpi | answer | yes | 0 | 6393 ms | 6497/227 |
| customer_avg_age | kpi | answer | yes | 0 | 4387 ms | 6509/257 |
| customer_response_by_education | breakdown | answer | yes | 0 | 3999 ms | 6599/477 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 3739 ms | 6602/511 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2691 ms | 5059/404 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 2044 ms | 5058/389 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 5829 ms | 6653/505 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 6295 ms | 7121/649 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 8170 ms | 7041/672 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 7108 ms | 7286/561 |
| retail_top_products | breakdown | answer | yes | 0 | 8674 ms | 6955/678 |
| retail_followup_uk | followup | answer | yes | 0 | 12355 ms | 14115/923 |
| retail_context_reset | followup | answer | yes | 0 | 9470 ms | 14447/1251 |
| retail_followup_metric_only | followup | answer | yes | 0 | 10884 ms | 14626/1382 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 3964 ms | 6880/540 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 4223 ms | 6934/468 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 7429 ms | 7141/646 |
| retail_compare_gmv | compare | answer | yes | 0 | 3314 ms | 6832/426 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3128 ms | 6848/421 |
| retail_return_rate | trap | answer | yes | 0 | 3742 ms | 6789/315 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4292 ms | 6776/491 |
| retail_repurchase | rfm | answer | yes | 0 | 3594 ms | 6882/485 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3798 ms | 2003/625 |
| retail_cohort_size | cohort | answer | yes | 0 | 3140 ms | 2003/667 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 3226 ms | 2003/674 |
| retail_top_country_orders | filter | answer | yes | 0 | 3787 ms | 6778/414 |
| retail_aov_12m | kpi | answer | yes | 0 | 4114 ms | 6820/374 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 4668 ms | 6798/306 |
| retail_uk_top_products | filter | answer | yes | 0 | 3853 ms | 6881/667 |
| retail_active_customers_12m | filter | answer | yes | 0 | 3546 ms | 6815/360 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 3312 ms | 6835/459 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 2459 ms | 5256/468 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 2295 ms | 5257/440 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 4567 ms | 7196/750 |
| upload_region_amount | upload | answer | yes | 0 | 3451 ms | 5598/319 |
| upload_funnel_conversion | funnel | answer | yes | 0 | 3964 ms | 5947/523 |
| upload_negative_memory_bad_example | negative_memory | answer | yes | 0 | 3778 ms | 5749/273 |
| upload_unknown_region_clarification | value_link | clarify | yes | 0 | 1340 ms | 4134/83 |
| project_customer_spend | multi_table | answer | yes | 0 | 3970 ms | 5698/395 |
