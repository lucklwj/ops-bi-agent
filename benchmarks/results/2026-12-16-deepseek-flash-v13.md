# Query Benchmark

- Model: `deepseek-flash`
- Prompt versions: `{"planner": "v13", "insight": "v8", "report": "v3", "router": "v1"}`
- Generated: 2026-12-16T06:21:30+00:00
- Cases: 47 (answerable 40)
- First-pass accuracy: 100.0%
- Final accuracy: 100.0%
- Self-heal rate: 0.0%
- Capability-gap handling: 100.0%
- Clarification accuracy: 100.0%
- False clarification rate: 0.0%
- False refusal rate: 0.0%
- Hallucination/grounding violation rate (answerable): 10.0% (4/40)
- Latency p50/p95: 4991 / 9822 ms
- Estimated cost: $0.122761 ($0.002612/case)

Accuracy means executed result-set equivalence against reference SQL, not SQL text similarity.
The corpus is a small engineering regression set; do not treat it as a statistically authoritative benchmark.

| Case | Category | Expected | Correct | Repairs | Latency | Tokens (in/out) |
|---|---|---|---:|---:|---:|---:|
| customer_avg_spend_by_education | breakdown | answer | yes | 0 | 7362 ms | 6612/495 |
| customer_high_income_response | filter | answer | yes | 0 | 4479 ms | 6591/421 |
| customer_web_conversion | kpi | answer | yes | 0 | 3467 ms | 6599/326 |
| customer_category_amount | breakdown | answer | yes | 0 | 3710 ms | 6589/423 |
| customer_campaign_response | breakdown | answer | yes | 0 | 5647 ms | 6626/563 |
| customer_repurchase | kpi | answer | yes | 0 | 5534 ms | 6706/525 |
| customer_avg_income | kpi | answer | yes | 0 | 5107 ms | 6521/264 |
| customer_spend_by_marital | breakdown | answer | yes | 0 | 6148 ms | 6575/367 |
| customer_count | kpi | answer | yes | 0 | 6300 ms | 6496/219 |
| customer_avg_age | kpi | answer | yes | 0 | 6045 ms | 6509/254 |
| customer_response_by_education | breakdown | answer | yes | 0 | 8694 ms | 6609/477 |
| customer_response_by_marital | breakdown | answer | yes | 0 | 6833 ms | 6602/505 |
| customer_ambiguous_value | ambiguous | clarify | yes | 0 | 2512 ms | 5059/370 |
| customer_ambiguous_segment | ambiguous | clarify | yes | 0 | 4256 ms | 5058/429 |
| customer_unsupported_window | unsupported | capability | yes | 0 | 4572 ms | 6643/511 |
| retail_trend_gmv_12m | trend | answer | yes | 0 | 4250 ms | 7121/684 |
| retail_trend_orders_12m | trend | answer | yes | 0 | 5773 ms | 7041/672 |
| retail_gmv_by_country | breakdown | answer | yes | 0 | 5730 ms | 7293/546 |
| retail_top_products | breakdown | answer | yes | 0 | 7420 ms | 6955/686 |
| retail_followup_uk | followup | answer | yes | 0 | 9822 ms | 14129/925 |
| retail_context_reset | followup | answer | yes | 0 | 13465 ms | 14716/1246 |
| retail_followup_metric_only | followup | answer | yes | 0 | 12339 ms | 14626/1389 |
| retail_pareto_gmv_country | pareto | answer | yes | 0 | 6430 ms | 6880/479 |
| retail_period_compare_gmv | period_compare | answer | yes | 0 | 3665 ms | 6934/464 |
| retail_uk_trend_gmv | trend | answer | yes | 0 | 4098 ms | 7141/663 |
| retail_compare_gmv | compare | answer | yes | 0 | 3686 ms | 6832/440 |
| retail_uk_orders_12m | filter | answer | yes | 0 | 3988 ms | 6826/363 |
| retail_return_rate | trap | answer | yes | 0 | 3785 ms | 6789/298 |
| retail_rfm_segments | rfm | answer | yes | 0 | 4370 ms | 6764/518 |
| retail_repurchase | rfm | answer | yes | 0 | 6436 ms | 6878/451 |
| retail_cohort_m1 | cohort | answer | yes | 0 | 3600 ms | 2003/674 |
| retail_cohort_size | cohort | answer | yes | 0 | 3097 ms | 2003/674 |
| retail_cohort_m3 | cohort | answer | yes | 0 | 3473 ms | 2003/580 |
| retail_top_country_orders | filter | answer | yes | 0 | 4635 ms | 6778/406 |
| retail_aov_12m | kpi | answer | yes | 0 | 4991 ms | 6842/389 |
| retail_2011_11_gmv | filter | answer | yes | 0 | 6551 ms | 6798/304 |
| retail_uk_top_products | filter | answer | yes | 0 | 6134 ms | 6874/594 |
| retail_active_customers_12m | filter | answer | yes | 0 | 5821 ms | 6839/417 |
| retail_items_per_order_12m | kpi | answer | yes | 0 | 4228 ms | 6842/491 |
| retail_ambiguous_business | ambiguous | clarify | yes | 0 | 2329 ms | 5256/414 |
| retail_ambiguous_repurchase | ambiguous | clarify | yes | 0 | 6814 ms | 5257/437 |
| retail_unsupported_category | unsupported | capability | yes | 0 | 7941 ms | 7193/727 |
| upload_region_amount | upload | answer | yes | 0 | 4039 ms | 5599/302 |
| upload_funnel_conversion | funnel | answer | yes | 0 | 5582 ms | 5919/524 |
| upload_negative_memory_bad_example | negative_memory | answer | yes | 0 | 4399 ms | 5749/274 |
| upload_unknown_region_clarification | value_link | clarify | yes | 0 | 1464 ms | 4134/99 |
| project_customer_spend | multi_table | answer | yes | 0 | 3772 ms | 5698/394 |
