# 首购 cohort 留存

> 2026-12-12　数据集：`online_retail_ii`　表：`cohort_retention` 视图

## 1. 解决什么问题

用户问“新客户首购后，后续月份还有多少人回来购买？”时，原实现让 planner 生成 `compare`/`breakdown`，但没有首购月维度，编译器报 `对比/拆解需要至少一个维度`，修复 3 次后失败。

现在改为**确定性 cohort 模板 + 预聚合视图**，问题直接走通，不再依赖模型是否理解 cohort。

## 2. 口径

- **首购月**：客户最早一笔正向商品购买所在的月份。
  - 排除游客订单（`customer_id` 为空）；
  - 排除取消单、退货行、非商品行。
- **cohort 规模**：该首购月的去重客户数。
- **retained_mN**：首购后第 N 个月仍有购买的去重客户数。
  - 不要求连续每个月都购买；
  - 未到第 N 个月的 cohort 该列为 `NULL`，不是 0；
  - 固定 12 个月窗口。
- **整体 cohort**：当前不按国家/品类拆分。

## 3. 视图

`backend/prepare.py` 在零售模板库创建：

```sql
CREATE VIEW cohort_retention AS
WITH first_purchase AS (
  SELECT customer_id, min(invoice_ts) AS first_ts
  FROM order_items
  WHERE customer_id IS NOT NULL
    AND quantity > 0 AND NOT is_cancelled AND is_product
  GROUP BY customer_id
),
cohorts AS (
  SELECT customer_id, date_trunc('month', first_ts) AS cohort_month
  FROM first_purchase
),
sizes AS (
  SELECT cohort_month, count(*) AS cohort_size FROM cohorts GROUP BY 1
),
activity AS (
  SELECT c.cohort_month, o.customer_id,
         date_diff('month', c.cohort_month, date_trunc('month', o.invoice_ts)) AS month_offset
  FROM order_items o JOIN cohorts c USING (customer_id)
  WHERE o.customer_id IS NOT NULL
    AND o.quantity > 0 AND NOT o.is_cancelled AND o.is_product
  GROUP BY 1,2,3
),
activity_counts AS (
  SELECT cohort_month, month_offset, count(DISTINCT customer_id) AS returning
  FROM activity WHERE month_offset >= 1 GROUP BY 1,2
),
anchor AS (
  SELECT date_trunc('month', max(invoice_ts)) AS max_month FROM order_items
)
SELECT
  s.cohort_month,
  s.cohort_size,
  CASE WHEN date_diff('month', s.cohort_month, a.max_month) >= 1
       THEN COALESCE(max(CASE WHEN x.month_offset = 1 THEN x.returning END), 0)
       ELSE NULL END AS retained_m1,
  -- m2 … m12 同理
FROM sizes s CROSS JOIN anchor a
LEFT JOIN activity_counts x USING (cohort_month)
GROUP BY s.cohort_month, s.cohort_size, a.max_month
ORDER BY s.cohort_month;
```

当前数据产出 25 个首购月 cohort；`2009-12` 规模最大（951 人），`2011-12` 为不完整月且未来月份为空。

## 4. 指标

| 指标 | 含义 |
|---|---|
| `cohort_size` | 首购 cohort 规模 |
| `retained_m1` … `retained_m12` | 首购后第 1–12 个月回访客户数 |

全部 `source=cohort_retention`、`format=integer`、`default_chart=table`。

## 5. 触发与查询

- `backend/cohort.py` 检测 `首购|新客|新客户|cohort|留存|回来购买|回访|次月|后续月份`；
- 命中且数据集有 `capabilities.cohort` 时，agent 直接使用固定 QuerySpec（跳过 planner）：
  - `source=cohort_retention`
  - `dimensions=["cohort_month"]`
  - 指标 `cohort_size` + `retained_m1..m12`
  - `chart=table`、`limit=30`、`sort=dim`
- 仍走 `resolve_spec → compile_spec → guard_sql → DuckDB → validate_result → insight`；
- 刷新、固定看板、SQL 抽屉、导出均复用现有链路。

追问（如“那第 3 个月呢”）由 planner v6 基于同一视图选择 `retained_m3`。

## 6. 边界

- 上传 CSV 默认没有 `cohort` capability，不触发。
- `customer_personality` 无 cohort。
- 不按国家/品类拆分；需要时先返回整体 cohort 并在 caveat 说明。
- 2011-12 首购月不完整；未来月份为 NULL。
- `retained_mN` 是“当月有购买”，不是连续留存。

## 7. 验证

- `pytest 105`：视图/模板/时间过滤/完整 turn。
- `vitest 52`。
- Playwright 7：新增“首购 cohort 留存表可核对”，验证表头、SQL 含 `cohort_retention`（另有综合报告条）。
- 真实 DeepSeek：
  - 首问返回 25 行 × 14 列，洞察 5 条事实；
  - 追问“那第3个月呢”返回 `cohort_size` + `retained_m3`。
