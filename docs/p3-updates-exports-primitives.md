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
- 选择页的数据集目录（`GET /api/datasets`）同时返回内置数据集与当前 owner 的可用上传；历史本地上传会扫描 `UPLOAD_ROOT` 并懒登记，未确认项目仍在待确认区，不混入可用列表。
- TOS 模式下如果本地 `meta.json` 已被清理，列表返回轻量占位卡而不是下载解压每个归档；用户进入会话或更新弹框时再按需恢复，恢复后列表自动显示完整元数据。
- 单表更新成功后保留 `uploads.object_key` 作为初始来源记录，不再被本次更新文件覆盖；归档排除 `raw.*` 并清理已被替换的本地原始源文件，更新文件仍保留在 `dataset_update_files` 历史中。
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
- **pareto**：单指标 + 单维度；按指标降序（`NULLS LAST`）计算 `cumulative_share`；窗口层附带 `total_items`（LIMIT 前的全量对象数），CR80 对象占比使用全量分母，展示/导出仍限制为 `limit` 行。默认 Top 20。
- **period_compare**：单指标、零或一个维度；要求 `time.range` 或可解析的 `time.relative`；三个周期的维度键取并集后关联，缺失周期显示为 0，避免上期有值、本期为 0 的维度丢失；输出本期、上期、环比、去年同期、同比，NULL 明确排后。

`ChartType` 增加 `heatmap`、`funnel`、`pareto`；前端 ECharts 渲染热力图、漏斗图和帕累托柱线组合，报告 HTML 同步做热力/箭头/80% 截断语义。

### 3.3 规划器与离线规则

- P3 将 Planner prompt 升级到 v9，删除旧的 `cohort_retention + breakdown` 留存口径，改为完整说明四种原语、`analysis` 字段、自然语言触发词及反例；后续 AI Phase 1 再升级到 v10（低基数值域样本）。
- MockLLM 增加漏斗/帕累托/同环比/通用 cohort 关键词规则；仅在元数据能验证指标、维度、实体/时间/事件字段和有序步骤时生成，否则明确回到能力不足/澄清，不编造字段。
- `prompt_loader.py` 当前加载 `planner.v11` 与 `insight.v7`；旧版本保留为历史版本，详见 [`ai-phase1-insight-values-eval.md`](ai-phase1-insight-values-eval.md) 与 [`ai-phase2-context-values-retrieval.md`](ai-phase2-context-values-retrieval.md)。
- Mock 的“环比/同比”不再优先于趋势词；只有标准表信号或可解析时间才选 `period_compare`，构造失败时回落普通查询分支，避免离线模式拒绝普通提问或把趋势问题变成汇总表。

### 3.4 报告与 AI

- `_extract_overview_metrics` 按 `analysis_kind` 从 `model_summary` 提取总转化/最大流失、首月留存、CR80、本期/环比/同比。
- 单卡 HTML 和多卡 HTML 共用 `_render_table` 的语义样式。
- 工作台 `buildBrief` 保留 `model_summary` 分析摘要；`buildBriefHtml` 的表格同步 cohort 热力、周期红绿箭头和 CR80 截断，Markdown brief 使用同一 `number_format` 格式化数值，并保留文本箭头和 CR80 截断。
- 移动端“数据集与推荐问题”弹框对上传数据集提供“更新数据”入口，点击后关闭信息弹框并打开更新对话框。
- `report_payload` 传入 `analysis_kind`、`model_summary`；report prompt 升级到 v3。
- `strip_ungrounded_report` 的候选数字加入代码计算的 `model_summary`；模型编造数字仍会被过滤。
- 原语 turn 的洞察由 `model_summary` 生成确定性结论；不依赖额外模型调用。

## 4. 限制

- 漏斗只支持具备事件字段的数据；当前内置 Online Retail 没有访问/加购事件，不虚构漏斗数据。
- 周期对比中某周期没有该维度记录时按 0 展示；比率型指标也采用该展示策略，报告口径需保留“缺失周期按 0”的说明。
- 更新要求严格同构列/类型；schema 变化请新建数据集。
- 本期没有回滚 UI；更新采用预验证 + 原子提交，保留更新历史。
- 导出是有上限的受保护大结果，不是无限导出。
- 不自动部署；云端升级需 schema v10 迁移和数据库快照。
