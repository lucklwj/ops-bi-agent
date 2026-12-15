# AI Phase 3：可选 Embedding / 混合检索与自适应 Step-2

本阶段实现可选的 lexical + vector 混合检索和自适应 Step-2 路由，不改变默认行为：没有配置
Embedding provider 时继续使用 deterministic character-bigram，严格出境模式
也强制走本地词法路径。

## 自适应 Step-2 路由

- 明显的下跌诊断（如“为什么最近 GMV 下跌”）继续沿用确定性触发：先强制趋势，检测异常月，再自动下钻。
- 非显式时间的原因/异常/归因问题（如“为什么最近 GMV 变化”）作为软候选；由 `router.v1` 判断第二步是否值得做。
- 路由只在真实 DeepSeek、非严格出境、第一步为趋势且找到异常与候选维度时调用；最多一个路由调用、最多一个额外步骤。
- 路由输入只包含问题、第一步趋势摘要、异常月份/降幅和候选维度；strict 模式、Mock、路由不可用、返回非法或 `step2=false` 时保守跳过，不改变旧行为。
- 第二步仍经过 `QuerySpec` 解析、字段校验、SQL guard、超时和行数预算；失败时保留第一步趋势并记录 caveat。
- 流程控制开关为 `ADAPTIVE_ROUTER_ENABLED=true`（默认开启）；原有 `MULTI_STEP_ENABLED` 仍总开关。

## 启用方式

```dotenv
RETRIEVAL_SCORER=hybrid
EMBEDDING_PROVIDER=openai
EMBEDDING_API_KEY=...
EMBEDDING_BASE_URL=https://api.openai.com/v1
EMBEDDING_MODEL=text-embedding-3-small
HYBRID_VECTOR_WEIGHT=0.5
```

- `RETRIEVAL_SCORER=hybrid`：词法分与向量 cosine 相似度按 `HYBRID_VECTOR_WEIGHT` 混合。
- `RETRIEVAL_SCORER=embedding`：只用向量相似度（仍保留 `MIN_SCORE` 门控）。
- `RETRIEVAL_SCORER=module:function`：继续支持自定义 scorer，函数签名
  `(question, candidate, terms) -> float`。
- Provider 未配置、超时、返回数量异常或调用失败时自动回退词法评分；失败后 60 秒内不再重复冲击同一端点。
- Embedding 客户端有进程内 LRU 缓存；同一轮中 approved examples、negative notes、
  metadata Top-K 共用同一个缓存实例。
- `EMBEDDING_BATCH_SIZE` 控制单次请求文本数；`EMBEDDING_CACHE_SIZE` 控制缓存条数。

## 接线位置

1. `backend/embeddings.py`：OpenAI-compatible embedding client，支持批量、缓存、超时和 fail-open。
2. `backend/retrieval.py`: `HybridScorer` 暴露单条 `__call__` 和批量 `score_many`；运行时由
   `resolve_retrieval_scorer` 根据 `SETTINGS` 解析。
3. `backend/examples.py`：approved examples / planner notes 先筛选再批量评分。
4. `backend/metadata.py`：宽表列、指标、术语 Top-K 也使用同一批处理 scorer。
5. `backend/agent.py` 和 `backend/llm.py`：每轮解析当前 scorer 并传给检索/元数据路径，不修改业务代码即可替换。

## 安全与边界

- `DATA_EGRESS=strict` 时 `resolve_retrieval_scorer` 返回词法 scorer，不向 embedding provider
  发送用户问题、历史示例、提醒或字段/术语。
- 默认 `EMBEDDING_PROVIDER=disabled`，不会产生额外费用或网络请求。
- 向量服务是增强而非硬依赖；服务不可用不会阻断查询，只是退回原有检索质量。
- 测试使用 fake embedding client，不访问网络；覆盖批量、缓存、严格模式、fallback 和批量 metadata 排序。
- 自适应路由测试覆盖软候选门控、模型拒绝/允许、硬诊断兼容、路由 prompt 和 token 计费路径。
- `router` 在 `PROMPT_VERSIONS` 中单独版本化为 `v1`。
