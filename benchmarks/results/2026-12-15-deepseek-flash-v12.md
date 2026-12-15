# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v12", "insight": "v7", "report": "v3"}`
- Generated: 2026-12-15T14:46:05+00:00
- Cases: 44 (answerable 37)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Hallucination/grounding violation rate: 13.6%
- Latency p50/p95: 3508 / 4764 ms
- Estimated cost: $0.107104 ($0.002434/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 4764 ms | 6452/515 |
| customer_high_income_response | filter | answer | yes | 0 | 2912 ms | 6417/375 |
| customer_web_conversion | kpi | answer | yes | 0 | 3136 ms | 6451/336 |
| customer_category_amount | breakdown | answer | yes | 0 | 4294 ms | 6428/488 |
| customer_campaign_response | breakdown | answer | yes | 0 | 3565 ms | 6466/571 |
| customer_repurchase | kpi | answer | yes | 0 | 3462 ms | 6546/468 |
| customer_avg_income | kpi | answer | yes | 0 | 2591 ms | 6359/238 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 3344 ms | 6416/434 |
| customer_count | kpi | answer | yes | 0 | 2398 ms | 6336/201 |
| customer_avg_age | kpi | answer | yes | 0 | 2912 ms | 6352/242 |
| customer_response_by_education | breakdown | answer | yes | 0 | 4438 ms | 6452/494 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 3631 ms | 6442/496 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2442 ms | 5023/372 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 2038 ms | 5022/386 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 3567 ms | 6453/427 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 3923 ms | 6957/652 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 4424 ms | 6880/615 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 4661 ms | 7126/569 |
| retail_top_products | breakdown | answer | yes | 0 | 4267 ms | 6803/718 |
| retail_followup_uk | followup | answer | yes | 0 | 7365 ms | 13816/1033 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 4161 ms | 6721/555 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 3463 ms | 6770/514 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 4308 ms | 6978/641 |
| retail_compare_gmv | compare | answer | yes | 0 | 3157 ms | 6672/413 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3189 ms | 6675/391 |
| retail_return_rate | trap | answer | yes | 0 | 3072 ms | 6628/335 |
| retail_rfm_segments | rfm | answer | yes | 0 | 3676 ms | 6616/519 |
| retail_repurchase | rfm | answer | yes | 0 | 4099 ms | 6709/484 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3318 ms | 1879/623 |
| retail_cohort_size | cohort | answer | yes | 0 | 3320 ms | 1879/662 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 3449 ms | 1879/531 |
| retail_top_country_orders | filter | answer | yes | 0 | 3860 ms | 6625/504 |
| retail_aov_12m | kpi | answer | yes | 0 | 2841 ms | 6653/328 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 2785 ms | 6638/343 |
| retail_uk_top_products | filter | answer | yes | 0 | 4473 ms | 6714/711 |
| retail_active_customers_12m | filter | answer | yes | 0 | 3565 ms | 6676/377 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 3447 ms | 6670/431 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 2532 ms | 5220/412 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 2566 ms | 5221/406 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 4847 ms | 7035/809 |
| upload_region_amount | upload | answer | yes | 0 | 3508 ms | 5448/376 |
| upload_funnel_conversion | funnel | answer | yes | 0 | 3699 ms | 5773/531 |
| upload_unknown_region_clarification | value_link | clarify | yes | 0 | 1789 ms | 4097/101 |
| project_customer_spend | multi_table | answer | yes | 0 | 3831 ms | 5542/400 |
