# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v13", "insight": "v8", "report": "v3"}`
- Generated: 2026-12-15T15:34:01+00:00
- Cases: 47 (answerable 40)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Hallucination/grounding violation rate (answerable): 10.0% (4/40)
- Latency p50/p95: 6503 / 15310 ms
- Estimated cost: $0.123010 ($0.002617/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 12757 ms | 6612/499 |
| customer_high_income_response | filter | answer | yes | 0 | 3402 ms | 6580/439 |
| customer_web_conversion | kpi | answer | yes | 0 | 3855 ms | 6612/336 |
| customer_category_amount | breakdown | answer | yes | 0 | 5585 ms | 6589/438 |
| customer_campaign_response | breakdown | answer | yes | 0 | 6717 ms | 6626/551 |
| customer_repurchase | kpi | answer | yes | 0 | 7208 ms | 6705/521 |
| customer_avg_income | kpi | answer | yes | 0 | 8503 ms | 6526/263 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 11376 ms | 6576/398 |
| customer_count | kpi | answer | yes | 0 | 11524 ms | 6496/204 |
| customer_avg_age | kpi | answer | yes | 0 | 7290 ms | 6514/223 |
| customer_response_by_education | breakdown | answer | yes | 0 | 5285 ms | 6613/513 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 5161 ms | 6602/492 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 3413 ms | 5059/433 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 2822 ms | 5058/394 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 4807 ms | 6643/504 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 6503 ms | 7115/642 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 6181 ms | 7044/654 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 8764 ms | 7278/572 |
| retail_top_products | breakdown | answer | yes | 0 | 12371 ms | 6952/655 |
| retail_followup_uk | followup | answer | yes | 0 | 10113 ms | 14126/934 |
| retail_context_reset | followup | answer | yes | 0 | 15974 ms | 14723/1241 |
| retail_followup_metric_only | followup | answer | yes | 0 | 19528 ms | 14622/1393 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 8272 ms | 6880/523 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 6001 ms | 6934/473 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 8194 ms | 7141/675 |
| retail_compare_gmv | compare | answer | yes | 0 | 8600 ms | 6832/435 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 6008 ms | 6848/411 |
| retail_return_rate | trap | answer | yes | 0 | 15310 ms | 6789/297 |
| retail_rfm_segments | rfm | answer | yes | 0 | 5016 ms | 6775/511 |
| retail_repurchase | rfm | answer | yes | 0 | 5888 ms | 6878/487 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3260 ms | 2003/667 |
| retail_cohort_size | cohort | answer | yes | 0 | 4321 ms | 2003/676 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 5105 ms | 2003/667 |
| retail_top_country_orders | filter | answer | yes | 0 | 6226 ms | 6784/408 |
| retail_aov_12m | kpi | answer | yes | 0 | 9291 ms | 6821/371 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 6979 ms | 6798/314 |
| retail_uk_top_products | filter | answer | yes | 0 | 12784 ms | 6881/615 |
| retail_active_customers_12m | filter | answer | yes | 0 | 12108 ms | 6822/391 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 10213 ms | 6832/412 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 6312 ms | 5256/467 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 6046 ms | 5257/434 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 5404 ms | 7193/716 |
| upload_region_amount | upload | answer | yes | 0 | 6080 ms | 5603/348 |
| upload_funnel_conversion | funnel | answer | yes | 0 | 7609 ms | 5947/524 |
| upload_negative_memory_bad_example | negative_memory | answer | yes | 0 | 7333 ms | 5756/265 |
| upload_unknown_region_clarification | value_link | clarify | yes | 0 | 2491 ms | 4134/88 |
| project_customer_spend | multi_table | answer | yes | 0 | 6086 ms | 5697/399 |
