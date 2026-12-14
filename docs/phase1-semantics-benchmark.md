# P1：可量化评测、口径飞轮、澄清与主动巡检

本文件记录 2026-12-14 的 P1 实现。目标不是再堆功能，而是把“能不能跑通”变成
“能否被重复衡量”，并让 owner 的业务语义和审核过的 Planner 示例进入闭环。

## 1. 离线 Benchmark

- 题库：`benchmarks/golden/online_retail_ii.yaml` 与
  `benchmarks/golden/customer_personality.yaml`，共 36 题。
- 覆盖：趋势、环比、过滤、分组/TopN、Cohort、RFM、口径陷阱、模糊澄清、
  能力缺口。
- 参考 SQL 独立编写，不是由模型的 preset spec 反推。`--validate` 会运行 guard
  和只读 DuckDB，确认参考查询可执行。
- 正确性定义为**执行后的结果集等价**：参考列必须出现在模型结果中，行数相同，
  数值有容差，分组顺序默认忽略，趋势题按时间顺序比较。
- 指标：首次通过率、最终准确率、自愈率、能力缺口处理、澄清准确率、p50/p95、
  Token 与估算美元成本、错误码。
- 运行：
  - `python scripts/benchmark.py --validate`
  - `python scripts/benchmark.py --live`（显式使用当前 DeepSeek Key）
- Live 运行使用临时 SQLite 和全新会话，不写生产库，不把参考 spec 或参考结果
  传给模型；CI 不跑 live。

详细方法与本轮结果见 [`benchmarks/README.md`](../benchmarks/README.md)。

## 2. 业务术语与受限自定义口径

- `dataset_terms`：owner/dataset 级术语、定义和可选指标映射。
- `custom_metrics`：owner 上传数据集的自定义指标；公式存为受限 AST，例如
  `sum(实付金额) - sum(退款)`，由代码生成 SQL，不存任意 SQL。
- 支持 `sum / avg / count` 叶子、`+ - * /`，除法自动 `NULLIF(..., 0)`；字段必须
  存在，数值聚合字段必须是数值列；AST 深度/节点数、术语数和指标数均有限制。
- 内置数据集保留 curated 指标，只允许术语别名；自定义公式只对上传单表开放。
- 新增 API：
  - `GET /api/datasets/{id}/semantics`
  - `POST/DELETE /api/datasets/{id}/terms`
  - `POST/DELETE /api/datasets/{id}/custom-metrics`
- 业务术语变更会刷新当前 owner 的空闲会话；下一轮 chat 前也会重新加载语义。
- 术语和指标进入 `describe_meta` 的 Planner 上下文；术语是数据，不是指令。

## 3. 点赞 → 示例候选 → 人工确认

- 👍 只代表洞察反馈，不等于 QuerySpec 正确。因此点赞只产生 `pending` 示例候选，
  不直接进入 Prompt。
- 只有 `approved` 示例参与检索；`down` 会撤销该轮候选和已批准示例。
- 示例只存 question 与通过校验的 spec，不存结果行、洞察或 SQL；owner 和
  dataset 严格隔离。
- 检索为确定性词法检索（字符 bigram + 术语命中加权），P1 不引入向量库/
  Embedding 服务；同一 owner/dataset 取 Top 2。
- `DATA_EGRESS=strict` 时禁用示例注入，因为示例包含历史问题文本；业务术语仍
  作为 schema 数据注入。
- 新增 API：`GET /api/examples`、`POST /api/examples/{id}/approve|reject`。
- Planner Prompt 升级到 v7，包含示例数据块、业务术语和澄清输出协议。

## 4. 歧义澄清协议

- Planner 可在无法合理唯一确定口径时返回 `clarification`，带 2–3 个选项；每个
  选项包含 label、description、完整 spec 和 assumptions。
- 服务端逐项校验 spec（resolve/compile/guard），不执行；只有全部有效才返回澄清。
- SSE 新增 `clarify` 事件，随后 `done.status = needs_clarification`，没有
  chart/insight；Turn 持久化 `clarification`，新增
  `needs_clarification` 状态。
- 用户点击选项后复用现有 `spec` 覆盖请求，不再次调用 Planner，也不会产生澄清循环。
- 不用于常规缺时间/能力边界问题，避免过度追问。

## 5. 主动数据体检

- `backend/inspection.py` 为确定性扫描：月度突变（下降/上升，排除不完整锚点月
  和缺失月份）、高缺失字段（默认 ≥20%）、低基数维度头部集中度（默认 ≥50%）。
- 每次最多返回 3 条 finding；每条带 evidence 和已校验的 `run_spec` 或
  `show_profile` 动作，不调用 LLM。
- 数据库表 `dataset_inspections` 缓存 owner/dataset 状态；创建会话和
  `GET /api/datasets/{id}/inspection` 会按需入队，`POST .../refresh` 强制重跑。
- 独立 `INSPECTION_EXECUTOR` 使用只读 DuckSession，不与会话查询共用连接；应用
  关停时在最后一次 SQLite 备份之前等待执行器完成。
- 前端在数据摘要下方显示“数据体检”，轮询 pending/running，findings 可点击
  直接执行既有 QuerySpec 或提示查看字段概览。

## 6. 数据库迁移与兼容

- Schema 版本从 7 升到 8：
  - 新增 `dataset_terms`、`custom_metrics`、`fewshot_examples`、
    `dataset_inspections`，所有表带 owner 隔离。
  - `turns` 增加 `clarification` 列并扩展状态 CHECK；SQLite 无法原地修改 CHECK，
    因此检测到 v7 表时重建 `turns` 表并复制数据。
  - 迁移前若发现旧 schema_version，写入 `<db>.pre-v8.bak` 备份。
- TOS 数据库备份自动包含新表；上传文件/TOS 归档格式未变。
- 所有新 API 带 owner 校验、统一错误 envelope 和响应模型；术语、示例和自定义
  指标变更写审计。
- 关停顺序：报告执行器 → 上传执行器 → 巡检执行器 → 最终数据库备份 → 会话关闭。

## 7. 测试

- 后端新增：
  - `tests/test_phase1_features.py`：公式安全、owner 隔离、示例审核、澄清 turn、
    巡检、v7→v8 迁移、API 端到端。
  - `tests/test_benchmark.py`：题库结构、参考 SQL validate、结果集等价、容差、
    顺序/null。
- 前端新增：
  - 澄清状态映射与 `ChatTurn` 选项点击。
  - 巡检面板无 Planner 的直接下钻。
  - 自定义口径构造器生成受限 AST（不接收自由 SQL）。
- 测试用 conftest 固定 `LLM_PROVIDER=mock`；不产生真实模型调用。

## 8. 不在本阶段

上传文件多表关联建模（项目/多文件/关联键确认/只读 VIEW）在本记录对应的 P1
阶段仍是“一文件一数据集”；它在后续 P2 中实现，见
[`docs/phase2-multi-table.md`](phase2-multi-table.md)。P2 使用独立的
upload project 数据模型、TOS 归档和 UI 确认流程。
