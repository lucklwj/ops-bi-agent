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
- 当前基线：40 题、34 可回答，First-pass/Final 100%，false clarify/refusal 0%，capability 2/2，clarification 4/4；p50/p95 4,163/5,811 ms，估算成本 $0.0972。结果见 [`benchmarks/results/2026-12-15-deepseek-flash-v11.json`](../benchmarks/results/2026-12-15-deepseek-flash-v11.json)。

## 5. 已知边界 / 下一批

- 尚未实现负向记忆（低分/修复过的问题、审核后注入）；目前只有现有 fewshot 的正向审核流。
- 评测 runner 还没有上传数据、多表关联和漏斗 fixture；当前新增的是多轮内置数据集 case。
- 尚未接入 Embedding/BM25 复核或自适应 Step-2 路由。
- 当前内置 prepared manifest 的取值样本仍是旧版 3 个；重新运行 `scripts/prepare_datasets.py --force` 可生成 Top 10。
