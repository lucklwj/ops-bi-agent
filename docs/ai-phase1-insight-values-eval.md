# Phase 1：原语 AI 洞察、值域感知与评测基线

> 历史记录：本页描述 Phase 1 完成时的状态；后续 Phase 2A 已将 planner 升至 v11、语料扩至 40 题，当前状态见 [`ai-phase2-context-values-retrieval.md`](ai-phase2-context-values-retrieval.md)。

本轮按“先量测、再增强”的顺序完成三件事，范围小于完整 AI 优化路线：
指标/术语的 Embedding 检索、负向记忆、自适应 Step-2 路由和显式 `context_policy` 留待后续阶段。

## 1. 原语 AI 洞察

- `cohort`、`funnel`、`pareto`、`period_compare` 不再一律使用固定模板。
- `insight_payload` 新增 `analysis_kind` 和 `model_summary`；原语洞察只传代码计算的摘要，不传原始长表，避免模型重算。
- `insight.v5` 升级到 `insight.v6`：要求模型把摘要当数据事实、区分归因推测，并输出针对最大流失、留存衰减、CR80 或同环比变化的下一步建议。
- `strip_ungrounded` 支持 `extra_candidates`，原语 AI 洞察复用 `_summary_candidates` 作为可信数字白名单；编造数字仍会被移除。
- 严格出境模式和 Mock 模式仍走 `insight_from_summary` 的确定性兜底，不在隐私模式下增加外部模型调用。
- 原语 AI 洞察失败时也回退摘要，不把图表结果丢掉。

## 2. 低基数取值样本（Value Linking 第一版）

- 预处理画像对 `distinct <= 30` 的分类字段保留最多 10 个高频样本（原为最多 3 个 `DISTINCT` 任意样本）。
- `describe_meta` 在字段行附带“样本（实际值）”，用于过滤值和漏斗步骤匹配。
- `planner.v9` 升级到 `planner.v10`，要求模型优先使用样本或用户显式给出的值，不得从中文翻译猜测不存在的枚举。
- 严格出境模式默认不发送真实样本；仅显式标记 `safe_for_prompt` 的字段例外。上传数据默认不自动标记安全。
- 既有内置 manifest 若只有旧样本，会使用现有样本回退；需要 Top 10 时重新运行 `scripts/prepare_datasets.py --force` 生成新的 prepared manifest。

## 3. 评测基线

- 修复与 P3 后 cohort 输出不一致的两条 golden case，并增加 cohort 留存率、Pareto CR80、标准同环比表 case。
- 当前 golden 集从 36 增至 39 题；最新历史 live 记录仍明确标注为 planner v7、36 题的旧基线。
- `scripts/benchmark.py` 在 validate/live 报告和 Markdown 中记录 `prompt_versions`。
- `--validate` 会校验新增参考 SQL 的 guard 和只读执行。
- 当前 live 基线：2026-12-15（UTC），planner v10 / insight v6，39 题（33 可回答），First-pass/Final 100%，capability 2/2，clarification 4/4，p50/p95 4,178/6,082 ms，估算成本 $0.0896；结果见 [`benchmarks/results/2026-12-15-deepseek-flash.json`](../benchmarks/results/2026-12-15-deepseek-flash.json)。

## 4. 验收与后续

- 后端测试覆盖：摘要透传、`strip_ungrounded` 摘要候选、严格值域门控、原语 AI 调用参数、原语失败回退。
- `benchmarks/golden` 的参考 SQL 通过 `scripts/benchmark.py --validate`。
- 下一阶段再做：空结果自动纠偏（必须限定在错误枚举值且无合法空结果时）、`context_policy`、字段/术语 Top-K 与负向记忆、多轮/多表/漏斗评测扩展。
- Embedding 检索和自适应 Step-2 路由以后续评测指标与延迟/成本门禁为前提，不默认启用。
