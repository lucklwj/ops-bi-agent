# P2：多文件上传与关联建模

## 目标

一次上传 2–5 个 CSV / TSV / XLSX 文件，由后端自动列出同名候选关联键，用户显式确认主表、关联键和 join 类型后，生成只读 VIEW `upload`，进入现有的 `QuerySpec → SQL → guard → 结果` 链路。

`QuerySpec` 仍是单数据源；P2 不引入跨源查询。

## 边界（v1）

- 最多 5 个文件；主表 + 最多 2 个一跳关联。
- 只支持单列关联键；右侧键必须唯一且非空。
- 仅 one-to-one / many-to-one；不做多对多、复合键、自关联、多跳/递归。
- `left` 或 `inner` join；默认 `left`。
- 不自动启用关联，必须由用户确认；可以确认空关系，只分析主表。

## 数据与视图

1. 每个文件先独立解析为 `data.parquet`；
2. 一个项目只用一个写连接顺序导入基础表；
3. 用户确认后，以主表为基础建立 `upload` VIEW；
4. 主表字段保留原名，关联表字段使用 `{table}_{column}`，并在“主表全部字段 + 所有已关联字段”中做全局去重；
5. 基础表保留在项目库里，但不会进入 `allowed_tables_for(meta)`；分析查询只能访问 `upload`。

项目总大小上限默认 100MB（`MAX_UPLOAD_PROJECT_MB`），单文件仍为 50MB；视图构建受
`DUCK_MEMORY_LIMIT` 和 `PROJECT_VIEW_TIMEOUT_SECONDS`（默认 30 秒）约束，失败会
清理临时数据库，不留下半成品 VIEW。

多文件项目归档只包含 `session.duckdb`、`data.parquet`、`labels.json`、`meta.json`；
各文件的 `source.*` 保留为独立 TOS 对象，不重复打进 ZIP。解析任务失败时只把仍在
`processing` 的文件标为 error，已经 `ready` 的文件不回退。

保留名：`upload` 是最终 VIEW 名称，源文件 `upload.csv` 会映射为 `tbl_upload`（重复则 `_2`、`_3`）。

## 类型与校验

- 只允许同族类型关联：整数族、字符串族、`DATE`、`TIMESTAMP` 各自内部兼容。
- 项目 CSV 中 `id` / `_id` / `code` / `编号` / `编码` 类列按文本读取，保留 `00123`
  这类前导零，避免左右两侧因数字推断而产生隐式转换。
- 禁止整数 ↔ 字符串、浮点/`DOUBLE`/`FLOAT`/`DECIMAL`、布尔作为关联键；不做隐式 CAST。
- 右侧键用单条 SQL 检查：`COUNT(*)`、`COUNT(key)`、`COUNT(DISTINCT key)`，一次得到空值数、重复数和总行数。
- 右侧键为空、重复、空表时返回 409；错误信息带诊断数字。
- 项目接口使用 `ApiError` 保留业务 `code` 与 `details`，例如
  `RELATION_KEY_INVALID`、`RELATION_TYPE_MISMATCH`、`PROJECT_RELATIONS_LOCKED`；
  不按 HTTP 状态码统一改写成 `NOT_READY`。
- 关联修改前检查：
  - 项目已有 `dataset_terms`、`custom_metrics`、`fewshot_examples`、`boards` 时拒绝（409）；
  - 有活跃分析轮次或运行中的巡检时拒绝；
  - 空闲会话会被关闭并逐出；重建后清除该数据集所有会话的 `last_spec` / `analysis_context`，历史 turns 保留。

## 防文件锁

关系重建先写入临时 DuckDB 文件，验证通过后再关闭空闲 session 句柄并原子替换
`session.duckdb`。进程内按 dataset 使用可重入锁：会话加载、聊天启动、项目重建、
inspection 和项目清理共用同一把锁；已经开始流式响应的会话由 `active_turn` 阻止
重建并返回 `PROJECT_BUSY`，不尝试在旧库上直接重写 VIEW。

## 待确认项目与交互

- 关闭关联确认弹窗不会丢弃项目；页面顶部“待确认的多表项目”区域可从服务端恢复
  并重新打开，或二次确认后清理。
- 弹窗支持左右列独立选择；超过 2 条关联时禁用新增关联；任意列组合可先调用
  preview 校验右侧键。
- 文件选择器接受 CSV / TSV / TXT / XLSX / XLS；项目 CSV 与 Excel 中的 ID/code
  类列按文本读取（Excel 数值型单元格本身无法恢复已丢失的前导零）。

## 时间字段与未命中提示

- `meta.time_field` 优先且只从主表原始字段选择。
- 为每个 `left join` 统计主表未匹配行数；`inner join` 统计被丢弃行数，写入 `meta.traps`，提醒空值来自关联未命中。
- 关联字段保留可读 `label`，例如 `customers · name`；前端表头、图例和推荐问题使用 label。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/upload-projects` | 创建项目、文件记录和上传目标 |
| POST | `/api/upload-projects/{id}/files/{file_id}` | 本地模式直传文件 |
| POST | `/api/upload-projects/{id}/complete` | 文件齐全后异步解析（202） |
| GET | `/api/upload-projects/{id}` | 项目/文件状态 |
| GET | `/api/upload-projects?scope=unconfirmed` | 列出待确认/失败的项目 |
| DELETE | `/api/upload-projects/{id}` | 清理未确认项目（含 TOS 对象） |
| GET | `/api/upload-projects/{id}/relations?primary=...` | 候选关联键、列元数据和诊断 |
| POST | `/api/upload-projects/{id}/relations/preview` | 任意左右列的只读校验 |
| POST | `/api/upload-projects/{id}/relations` | 确认主表和关联，构建 VIEW |

项目 ID 沿用 `up_[0-9a-f]{8}`；文件 ID 为 `fl_[0-9a-f]{8}`。S3/TOS 模式下每个文件使用独立预签名地址；项目归档仍为 `uploads/{owner}/{project_id}.zip`。

## Schema v9

- `uploads` 增加 `kind`、`primary_table`、`relations_confirmed`。
- 新增 `upload_files`、`upload_relations`。
- 迁移前写 `<db>.pre-v9.bak`。
- 启动时 `uploads` 中 pending/processing 项目标记 error，`upload_files` 中 processing 文件同步标记 error。

## 限制

- P2 v1 不做复合键、多对多、多跳关联、跨项目关联。
- 不把多表数据加入 36 题内置 Benchmark；多表正确性使用独立 fixture 测试。
- 关联变更不会删除历史 turns；旧会话的追问上下文会被清空，需要重新提问或创建新会话。
