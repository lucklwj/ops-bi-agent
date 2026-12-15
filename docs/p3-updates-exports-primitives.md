# P3：数据更新、完整结果导出与运营分析原语

## 1. 数据更新与周报复用

- **同一个 dataset_id / project_id 原地更新**，不新建数据集。
- Schema v10 增加 `uploads.data_version`、`dataset_updates`、`dataset_update_files`；首次启动写 `.pre-v10.bak`。
- 更新目标：
  - 单表数据集：`upload`；
  - 多表项目：当前项目的任一基础表（不是最终 `upload` VIEW）。
- 模式：
  - `overwrite`：覆盖目标表；
  - `append`：追加；
  - `upsert`：按一组主键去重追加；已有和传入数据的主键都必须非空且唯一。
- 列名必须与目标表一致，类型必须同族；通过 `UPDATE_SCHEMA_MISMATCH`、`UPDATE_TYPE_MISMATCH`、`UPDATE_KEY_*` 返回结构化错误。
- 更新在临时目录完成解析、合并、重建最终 VIEW 和关系校验，通过数据更新锁与原子替换提交；旧库不会被半成品覆盖。
- 业务术语、自定义口径、示例库、看板卡片和项目关系不删除；更新后保留同一地址。
- 更新接口：
  - `GET /api/datasets/{id}/update-targets`
  - `POST /api/datasets/{id}/updates`
  - `POST /api/datasets/{id}/updates/{update_id}/files/{file_id}`
  - `POST /api/datasets/{id}/updates/{update_id}/complete`
  - `GET /api/datasets/{id}/updates/{update_id}`
  - `GET /api/datasets/{id}/updates`
- 看板新增 `POST /api/boards/refresh-all`；前端提供“全部刷新并生成本周周报”，刷新所选卡片（未选择则全部，最多 20 张）后创建综合报告。

## 2. 完整结果导出

- 新增接口：
  - `GET /api/turns/{turn_id}/export?format=csv|xlsx[&step_id=...]`
  - `GET /api/boards/{card_id}/export?format=csv|xlsx`
- 导出不使用图表缓存的截断结果，而是用原始 `QuerySpec` 在当前数据上重新编译执行；仍经过 `resolve_spec → compile_spec → guard_sql` 和只读沙箱。
- `QuerySpec.limit` 的 500 行展示上限保持不变；导出使用独立 limit override。
- 安全上限：`MAX_EXPORT_ROWS`（默认 100000）、`MAX_EXPORT_BYTES`（默认 50MB）、`EXPORT_TIMEOUT_SECONDS`；超限返回 413，不静默截断。
- CSV 使用 UTF-8 BOM；XLSX 使用 openpyxl write_only；表格字符串做公式注入保护；临时文件下载后清理。
- Workbench 每轮结果和看板卡片均提供“完整 CSV / 完整 Excel”入口。

## 3. 分析原语

### 3.1 契约

`QuerySpec` 新增 `cohort`、`funnel`、`pareto`、`period_compare` 四种 intent，以及：

```json
{
  "analysis": {
    "kind": "cohort|funnel|pareto|period_compare",
    "entity_field": "user_id",
    "time_field": "event_time",
    "step_field": "event",
    "steps": ["visit", "cart", "order", "pay"],
    "cohort_grain": "month",
    "cohort_periods": 12,
    "funnel_window_days": 30
  }
}
```

`ChartSpec` / `cards.chart` 新增：

- `analysis_kind`
- `model_summary`

所有摘要由 `backend/analysis_summary.py` 从 DuckDB 结果行计算，作为前端、单卡简报、综合报告和 AI 报告的同一来源。

### 3.2 原语语义

- **cohort**：首事件定义队列；输出 `cohort`、`cohort_size`、`retention_1..N`；内置 `cohort_retention` 视图和新上传数据通用适配器均可使用；`time.range` 筛 cohort 周期。
- **funnel**：事件型数据上的有序步骤；实体每步取首次出现时间，要求时间非递减；可选窗口；输出步骤、实体数、环节/累计转化率、流失率。
- **pareto**：单指标 + 单维度；按指标降序计算 `cumulative_share`；默认 Top 20。
- **period_compare**：单指标、零或一个维度；要求 `time.range` 或可解析的 `time.relative`；输出本期、上期、环比、去年同期、同比。

`ChartType` 增加 `heatmap`、`funnel`、`pareto`；前端 ECharts 渲染热力图、漏斗图和帕累托柱线组合，报告 HTML 同步做热力/箭头/80% 截断语义。

### 3.3 报告与 AI

- `_extract_overview_metrics` 按 `analysis_kind` 从 `model_summary` 提取总转化/最大流失、首月留存、CR80、本期/环比/同比。
- 单卡 HTML 和多卡 HTML 共用 `_render_table` 的语义样式。
- `report_payload` 传入 `analysis_kind`、`model_summary`；report prompt 升级到 v3。
- `strip_ungrounded_report` 的候选数字加入代码计算的 `model_summary`；模型编造数字仍会被过滤。
- 原语 turn 的洞察由 `model_summary` 生成确定性结论；不依赖额外模型调用。

## 4. 限制

- 漏斗只支持具备事件字段的数据；当前内置 Online Retail 没有访问/加购事件，不虚构漏斗数据。
- 更新要求严格同构列/类型；schema 变化请新建数据集。
- 本期没有回滚 UI；更新采用预验证 + 原子提交，保留更新历史。
- 导出是有上限的受保护大结果，不是无限导出。
- 不自动部署；云端升级需 schema v10 迁移和数据库快照。
