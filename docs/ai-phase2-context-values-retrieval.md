# AI Phase 2A：上下文策略、空结果取值纠偏与字段筛选

本轮继续按“可控、可评测”的顺序实施 Phase 2 的前半部分：
显式上下文策略、未知枚举值的本地纠偏、宽表字段/术语词法筛选，以及多轮评测 runner 支持。
负向记忆、上传/多表/漏斗 benchmark fixture 和 Embedding 检索仍需后续实施。

## 1. 显式上下文策略（`planner.v11`）

- Planner 顶层输出 `context_policy`：`inherit | override | reset`，由模型根据语义判断，而不是只靠“刚才/这个/继续”等连接词。
- DeepSeek 非严格出境模式始终接收上一轮查询意向与紧凑的会话记忆（`render_memory(compact=True)`，最多 900 字符，去掉 `findings`），从而让省略主语的追问也能被正确识别。
- 如果模型明确输出 `reset`，后续修复重试不再携带旧历史，避免把已放弃的上文重新注入。
- 严格出境模式、Mock 模式保留原有 gating 行为；不会新增历史数据出境。
- Planner 输出 JSON 增加 `context_policy`，`DeepSeekLLM.plan_spec` 历史提示同时声明 `reset` 时必须忽略上一轮。

## 2. 空结果取值纠偏

- 对空结果（`EMPTY_RESULT`、指标全 `NULL` 的 `ALL_NULL`，以及漏斗）检查低基数分类字段的真实枚举值。
- 支持：
  - `eq` 字符串过滤值不存在；
  - `in` 列表中**恰好一个**字符串不存在；
  - 漏斗 `steps` 中**恰好一个**步骤不存在。
- 如果存在 2–3 个实际候选值，返回 `Clarification` 选项，每个选项都是完整可执行的新 spec；不额外调用模型。
- 由其他合法过滤/时间范围导致的空结果保持不变；字段值存在时不会误报澄清。
- 严格出境模式仍可用（本地查值，不向模型发送样本）；错误枚举只生成一份澄清，不做无限修复。
- 失败/合法空结果不会变成错误码。

## 3. 字段、指标、术语的 Top-K 检索

- `describe_meta` 支持传入问题；超过阈值的宽 schema 按词法相关度保留 Top-K 列、指标和业务术语。
- 始终保留时间字段、`id`/`*_id` 键列和高相关列；内置数据源当前字段较少，通常不会截断。
- 这是确定性的本地检索，不是 Embedding；严格出境模式安全。后续可在该接口上替换/叠加向量检索。

## 4. 多轮评测

- `scripts/benchmark.py --live` 支持 `turns` 列表，同会话顺序执行并传递上一轮 spec；token 和延迟按所有轮次累计。
- Golden 语料新增一条两轮 follow-up case（各国 GMV 对比 → 只看英国，仍按国家拆解），共 40 题。
- 报告新增 `false_clarification_rate`、`false_refusal_rate`；仍保留首轮/最终准确率、能力缺口、澄清准确率、延迟与成本。
- 当前基线：40 题、34 可回答，planner v11 / insight v7，First-pass/Final 100%，false clarify/refusal 0%，capability 2/2，clarification 4/4；p50/p95 4,526/7,354 ms，估算成本 $0.0985。结果见 [`benchmarks/results/2026-12-15-deepseek-flash-v11-insight-v7.json`](../benchmarks/results/2026-12-15-deepseek-flash-v11-insight-v7.json)。

## 5. 评审修复（2026-12-15）

- **值域抽样完整性**：`value_link` 的候选查询上限与低基数阈值对齐为 50，并按频次降序取全量候选，避免 21–50 个枚举列把合法值误判为未知值；新增 38 个枚举值的回归测试。
- **多步骤错误漏斗**：漏斗同时存在多个未知步骤时不再渲染全 0 图，而是返回包含数据实际步骤的 `empty` 提示；单步骤错误仍给出 2–3 个可选值。
- **原语洞察第一名**：`analysis_summary` 的 Pareto 与带维度 `period_compare` 摘要新增 `top1_dimension`，`insight.v7` 要求模型点名第一位对象，不再只给模型比例/变化数字。
- **旧适配器兼容**：原语 `write_insight` 对新关键字参数增加 `TypeError` 回退，旧测试/嵌入适配器不再额外产出“AI 洞察生成失败”提示。
- **宽表保底列**：宽 schema 至少保留 20 列，且无字面匹配时优先保留低基数分类/步骤列（如 `event_name`），避免通用漏斗问题看不见步骤字段。
- **内置样本**：已执行 `scripts/prepare_datasets.py --force`，`distinct <= 30` 的内置字段样本重新生成 Top 10（例如客户画像 `num_*` 字段），`country`（43 个枚举）仍按 Phase 1 约定不进入样本阈值，但 `value_link` 会检查其全部枚举。

## 6. 已知边界 / 下一批

- 尚未实现负向记忆（低分/修复过的问题、审核后注入）；目前只有现有 fewshot 的正向审核流。
- 评测 runner 还没有上传数据、多表关联和漏斗 fixture；当前新增的是多轮内置数据集 case。
- 尚未接入 Embedding/BM25 复核或自适应 Step-2 路由。
- 已重建内置 prepared manifest；`distinct <= 30` 的字段样本已更新为 Top 10 口径。上传数据每次预处理都会按同一画像逻辑生成样本。
