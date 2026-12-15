# AI Phase 2：上下文策略、空结果纠偏、负向记忆与评测覆盖

本页记录 Phase 2 的完整实现：显式上下文策略、未知枚举值纠偏、宽表字段/术语筛选、
负向 Planner 记忆、可插拔检索 scorer，以及上传/多表/漏斗/Value Linking 评测 fixture。
Embedding/混合检索与自适应 Step-2 路由已在 Phase 3 实现，见 [`ai-phase3-embedding-hybrid.md`](ai-phase3-embedding-hybrid.md)。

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
- Golden 语料包含一条两轮 follow-up case（各国 GMV 对比 → 只看英国，仍按国家拆解），并在本阶段扩展到 44 题。
- 报告输出 `false_clarification_rate`、`false_refusal_rate`；仍保留首轮/最终准确率、能力缺口、澄清准确率、延迟与成本。
- 当前基线：47 题、40 可回答，planner v13 / insight v8 / router v1，First-pass/Final 100%，false clarify/refusal 0%，capability 2/2，clarification 5/5，p50/p95 3,964/10,884 ms，估算成本 $0.1230。结果见 [`benchmarks/results/2026-12-15-deepseek-flash-v13.json`](../benchmarks/results/2026-12-15-deepseek-flash-v13.json)。

## 5. 负向 Planner 记忆

- 新增 `planner_notes` 表（Schema v11），记录低分反馈和自动修复过的问题、错误码、错误信息和修正后的 spec；按 owner/dataset 隔离。
- 低分反馈会生成 `feedback_down` 候选；需要修复才成功的回合会生成 `repaired` 候选。两者都先处于 `pending`。
- 通过 `/api/planner-notes` 列表、批准/拒绝；界面在“示例与易错提醒”中显示并允许审核。
- 只有 `approved` 的提醒才会被检索；检索沿用可插拔 `scorer` 接口（默认 character-bigram），严格出境模式不注入。
- `planner.v12` 增加易错提醒规则：把提醒当纠错参考，不照抄无关过滤条件，元数据冲突时以当前元数据为准。

## 6. 评测 fixture 与覆盖

- Benchmark 支持 `fixture.kind: upload` 和 `fixture.kind: project`，在临时会话中真实构造上传单表/多表 VIEW；`--validate` 和 `--live` 共用构造逻辑，结束后清理临时上传目录。
- 新增 `benchmarks/golden/upload_fixtures.yaml`：上传单表 breakdown、funnel、负向记忆 bad-example、Value Linking 未知枚举澄清、多表关联项目共 5 题；`online_retail_ii` 另新增 reset 与省略指标追问两条多轮 case。
- 新增 `hallucination_violation_rate`：基于接地移除 caveat 的保守代理指标，分母为可回答题而非全部题；当前 47 题基线为 3/40 = 7.5%。不是人工逐句判定。
- 当前 live 47 题全部正确，40 可回答题 First-pass/Final 100%，clarification 5/5，false clarify/refusal 0%；多轮覆盖三条 follow-up（含 `context_policy=reset` 与无指代词省略指标追问）。

## 7. 原语洞察、值域与修复项汇总

- 原语洞察：`model_summary` 透传、摘要候选接地、旧 `write_insight` 适配器回退。
- 值域：Top 10 样本、宽表至少 20 列且低基数分类列保底、Value Linking 候选上限 50。
- 漏斗：单步未知给 2–3 个 Clarification 选项；多步未知返回 empty 提示，不再渲染全 0 图。
- Pareto/period_compare 摘要带 `top1_dimension`，`insight.v7` 要求模型点名第一位对象。

## 8. 评审修复（2026-12-15）

- **值域抽样完整性**：`value_link` 的候选查询上限与低基数阈值对齐为 50，并按频次降序取全量候选，避免 21–50 个枚举列把合法值误判为未知值；新增 38 个枚举值的回归测试。
- **多步骤错误漏斗**：漏斗同时存在多个未知步骤时不再渲染全 0 图，而是返回包含数据实际步骤的 `empty` 提示；单步骤错误仍给出 2–3 个可选值。
- **原语洞察第一名**：`analysis_summary` 的 Pareto 与带维度 `period_compare` 摘要新增 `top1_dimension`，`insight.v7` 要求模型点名第一位对象，不再只给模型比例/变化数字。
- **旧适配器兼容**：原语 `write_insight` 对新关键字参数增加 `TypeError` 回退，旧测试/嵌入适配器不再额外产出“AI 洞察生成失败”提示。
- **宽表保底列**：宽 schema 至少保留 20 列，且无字面匹配时优先保留低基数分类/步骤列（如 `event_name`），避免通用漏斗问题看不见步骤字段。
- **内置样本**：已执行 `scripts/prepare_datasets.py --force`，`distinct <= 30` 的内置字段样本重新生成 Top 10（例如客户画像 `num_*` 字段），`country`（43 个枚举）仍按 Phase 1 约定不进入样本阈值，但 `value_link` 会检查其全部枚举。
- **负向记忆角色**：Schema v12 增加 `spec_role`/`failed_spec`；`feedback_down` 存为 `bad_example`，检索时不传其错误 spec，`repaired` 才是 `repaired_spec`；`planner.v13` 按角色约束模型。
- **修复初因**：自动修复记录保留第 1 次失败的错误码/错误信息和失败 spec，不再被最后一次 `last_error` 覆盖。
- **待审核不锁项目**：多表项目关联锁只检查 `approved` 的 planner notes；pending/rejected 不阻塞关联修改。
- **反馈原因与审核编辑**：点踩可填写原因；审核人可通过 `PATCH /api/planner-notes/{id}` 和界面“编辑说明”修改提醒说明。
- **运行时检索器**：新增 `RETRIEVAL_SCORER=module:function`，agent、examples 和宽表 metadata Top-K 都使用同一可插拔 scorer 解析。
- **评测清理与并发**：fixture 全局 monkeypatch 由锁串行化；`run_turn` 异常时也清理临时上传目录；`hallucination_violation_rate` 分母改为可回答题。根据抽样审计，`insight.v8` 明确禁止自行计算占比、Top N 合计、排名外推等派生统计量。

## 9. 已知边界 / 下一批

- Embedding/混合检索与自适应 Step-2 路由已由 Phase 3 接入；embedding 默认 disabled，router 仅在非严格模式且非显式时间的软诊断问题上调用。
- 评测仍是 47 题的小型工程回归集；`hallucination_violation_rate` 是基于接地移除 caveat 的保守代理，需要人工复核最终事实。
- 已重建内置 prepared manifest；`distinct <= 30` 的字段样本已更新为 Top 10 口径。上传数据每次预处理都会按同一画像逻辑生成样本。
