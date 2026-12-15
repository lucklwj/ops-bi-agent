# 运营对话式自助 BI 助手 · 架构方案（v0.5 · 实施版）

> 推导依据：`BI_worker.md`（PRD）+ `agent-blueprint/BLUEPRINT.md` 五步 SOP + `docs/handbook-v2.1.md`（工程底线）。
> 状态：**v1 已实现并跑通**（M1–M3）。本文与代码同源，描述的是实际交付物而不是设想。
> 版本：v0.5 · 2026-12-11。相对 v0.2 的关键修订见文末「决策记录」。

**v0.5 修订（手册合规整改，详见 `docs/audit-2026-12-11.md`）**

1. **API 契约**：所有路由声明响应模型（`backend/schemas.py`）；错误统一为 `{"error":{"code","message","details"}}`，含 422 与 SSE `error`；堆栈只进日志。
2. **SSE 契约**：`stage* → chart → insight →（notice）→ done | error`，`done` 带 `turn_id` 与 `result_url`。
3. **可恢复性**：会话与 `last_spec` 落 SQLite、重启按需重建；轮次 `running → ok/error/empty/interrupted`，重启把遗留 `running` 标为 `interrupted`。
4. **Prompt 外置**：`backend/prompts/{planner,insight}.v1.md` + `PROMPT_VERSION`，含正反例。
5. **前端工程**：ESLint 9 + typescript-eslint 纳入 `prebuild`；1440/768/390 三档无横向溢出。
6. **可复现**：`requirements.lock.txt` 精确锁定 + `.venv`；上传增加魔数校验；看板删除二次确认；`schema_version` 表。

---

## 0. 一页纸

**一句话**：一个「会话即数据沙箱」的自助 BI 工作台——每个会话打开一个只读 DuckDB（内置数据秒开、CSV 拖入即用）；运营用日常话提问，系统把问题**编译成结构化 `QuerySpec`**，再由代码生成只读 SQL，执行后用「口径校验 + 数字接地」兜住正确性；图表由前端按 `ChartSpec` 渲染，洞察由模型撰写但每个数字可回溯。

**五条关键判断**

| # | 判断 | 换来了什么 |
|---|---|---|
| 1 | **对话不是聊天，而是编译成查询**：模型只产出 `QuerySpec`，SQL 由代码生成 | 口径可复算、可下钻（改 spec）、可复用（看板存 spec）；比率类指标不会被写成"平均的比率" |
| 2 | **外层固定、内层自由**：UI 四段进度是产品语义，内部正常 **2 次模型**（spec / 洞察）；仅软诊断可选路由再 +1 次 | 正常一轮 4~6s；进度由真实事件驱动，不注水 |
| 3 | **正确性靠校验器**：引擎级只读沙箱 → 口径前置过滤 → 结果质量 → 数字接地，四层 | 幻觉与错口径被拦在交付前，且每层都能解释 |
| 4 | **时间锚点来自数据，不是今天**：交易数据止于 2011-12-09，"近 12 个月"锚定该日 | 不会因为"现在是 2026 年"而查出一片空 |
| 5 | **数据不出沙箱**：只读、函数白名单、外部文件访问关闭、会话隔离、限额 | 敢给运营自助用；审计可交代 |

**为什么仍需要 Agent**：问题到 schema / 口径 / 时间语义 / 图表形态的映射是开放集合（"各教育程度的人均消费""只看近三个月有复购的用户"），但映射一旦完成，执行必须确定性。模型负责"译"，代码负责"算"与"拦"。

---

## 1. Step 1 需求拆解（实测口径）

### 1.1 六维硬事实

| 维度 | 结论 | 依据 |
|---|---|---|
| **目标** | 运营零数据库配置，从拿到数据到产出可核对洞察，全流程自助 | PRD 目标行 |
| **用户** | 不懂 SQL 的运营/业务；1 会话 : 1 用户 : 1 循环，同步交互 | PRD 用户行 |
| **核心闭环** | 接入 → 自动体检与推荐问题 → 口语提问 → 透明进度（拆口径→生成查询→校验修正）→ 图表+洞察 → SQL/明细核对 → 多轮下钻 → 看板/导出 | PRD 核心闭环行 |
| **交付物** | ① 5 类图表（折线/柱状/饼图/指标卡/明细表）② 结构化洞察 ③ 可核对 SQL 与明细 ④ 看板卡片 ⑤ 导出简报 ⑥ **可观测性面板（耗时/Token/自愈率）** | PRD 交付物行 |
| **边界** | 只读；不把结果集原样喂给模型；不编造数字；不做预测建模；不对外发送数据 | PRD 边界行 |
| **约束** | DeepSeek（OpenAI 兼容）、每轮 ≤ ¥0.1、单轮 p95 ≤15s、CSV ≤50MB/200 万行、内置数据约 100 万行 | PRD 约束行 + 实测 |

### 1.2 可度量成功标准

| 指标 | 定义 | v1 目标 | 实测/落点 |
|---|---|---|---|
| 首值时间 | 打开页面 → 第一张图可见 | 内置 ≤15s | 本机 <2s（模板库直开，无拷贝） |
| 单轮时延 | 提交 → 图表渲染 | p50 ≤5s | 离线规则模式 130~210ms；接 DeepSeek 预估 4~6s |
| SQL 编译成功率 | 无需修复即可执行 | ≥98% | 编译由代码完成，19 个用例全通过 |
| 数字接地率 | 洞察数字可回溯 | ≥99% | 接地校验内建，无法回溯的断言会被移除并标注 |
| 推荐问题可用率 | 点击即出图 | 100% | 推荐问题内置 spec，加载即验算 |
| 单轮成本 | tokens × 单价 | ≤¥0.1 | 约 1.3 万输入 + 2 千输出 ≈ ¥0.03~0.05 |

### 1.3 PRD 六维 → 落点

| PRD 维度 | 落点 | 偏离 |
|---|---|---|
| 目标 | 会话级 DuckDB + 编译式查询（§4.2） | 无 |
| 用户 | 单角色 + 可选"切换数据集"，无需登录 | 无 |
| 核心闭环 | 接入/体检/推荐/进度/出图/核对/下钻/复用（§4.2、§4.12） | 无 |
| 交付物 | 5 类图表 + 洞察 + SQL 抽屉 + 看板 + 导出 + 监控页（§4.9） | 无 |
| 边界 | 结果集用 `turn_id` 句柄 + 仅前 60 行进洞察；guard 只读；接地校验 | 无 |
| 约束 | DeepSeek + 编译期强制过滤 + 每图绑定 SQL | 无 |

---

## 2. Step 2 领域建模（Harness 五要素）

```
Harness = 会话级只读数据沙箱（工具 + 行动）
        + 指标口径与数据集语义层（知识，YAML）
        + 编译期/结果期/洞察期三层校验（观察）
        + 图表与洞察的结构化断面（交付物）
        + 引擎级 + AST 级 + 传输级只读护栏（权限）
```

| 要素 | 本实现落点 |
|---|---|
| **工具** | `list_datasets`（数据集目录）、`load_dataset`（会话沙箱）、`profile_dataset`（预览/行列/字段/缺失）、`suggest_questions`（策划 + 试跑）、`compile_sql`（spec→SQL）、`run_sql`（只读执行）、`repair_spec`（失败修正）、`build_chart`、`write_insight`、`pin_to_dashboard`、`export_brief`、`get_detail_rows`（SQL 抽屉）、`ingest_upload`（CSV 入库）、`monitor_summary` |
| **知识** | `knowledge/datasets/<id>/schema.yaml`（字段语义、能力、陷阱）、`metrics.yaml`（口径与前置过滤）、`questions.yaml`（策划问题 + 预设 spec） |
| **观察** | profile（null 比/基数/样例）、SQL 回执（行数/耗时/截断）、校验回执（空结果/比率越界/末月不完整/过滤与口径重叠）、接地回执、`turn_stage` 遥测 |
| **行动** | 后端 Python → DuckDB（只读）；SSE 向 UI 下发；文件动作（上传件/会话库/导出）；正常两次模型调用，软诊断路由可选 +1 |
| **权限** | 引擎级 `enable_external_access=false`；AST 守卫（单条 SELECT / 表白名单 / 函数黑名单 / 必须 LIMIT / 禁 `CURRENT_DATE`）；会话隔离；上传限额；SQL 审计 |

---

## 3. Step 3 组件选型

### 3.1 选中

| 组件 | 选 | 没有它会怎样 | 落点 |
|---|---|---|---|
| Agent Loop | ✅ | 无法运转 | `agent.py` 的 `run_turn` |
| 工具系统 | ✅ | 无法触达数据 | 函数级分派 + 参数校验 |
| 权限系统（s03） | ✅ | 自助 = 直连数据库，一条 DROP 就够 | `sqlguard.py` + DuckDB 只读配置 |
| 钩子系统（s04） | ✅ | 进度/审计/计量要硬编码进主循环 | `record_stage` + `audit`（阶段结束时落库） |
| 工作流运行时（s16） | ✅ | 自由 loop 下进度不可信、成本不可控 | 6 阶段状态机（plan→compile→exec→verify→present） |
| 技能加载（s07） | ✅ | 口径全塞提示词 → 5k+ tokens 常驻、换数据集即失真 | `knowledge/` 按需注入 |
| 上下文压缩（s08） | ✅ | 多轮后历史与结果重放 → 成本与时延线性涨 | 结果不进上下文，只带行数/前若干行；spec 增量 patch |
| 轻量后台任务（s11） | ✅（部分） | 大 CSV 入库阻塞 UI | 上传解析走同步 + 限额；重活留 v1.5 |

### 3.2 放弃 / 延后

| 组件 | 结论 | 理由 |
|---|---|---|
| 任务规划 todo（s05） | ❌ | 已有阶段状态机，两套进度体系会打架 |
| 子 Agent（s06） | ⏳ v1.5 | 单轮不需要隔离上下文；SQL 修复在 3 次内 |
| 记忆系统（s09） | ⏳ v1.5 | 口径库收益更高；先落 `turn` 历史与看板 |
| 任务系统（s10） | ❌ | 无 DAG 需求 |
| 定时调度（s12） | ⏳ v2 | 每日经营日报是机会点，不属本闭环 |
| Agent 团队（s13） | ❌ | 单用户单会话 |
| MCP（s14） | ⏳ v2 | v1 零外部依赖 |
| 目标闭环（s17） | ❌ | 用校验器 + 接地 + 完成定义实现轻量自检 |

---

## 4. Step 4 架构设计

### 4.1 分层架构（7 层 + 数据流）

```mermaid
flowchart TB
  subgraph L1["① 交互层 — Next.js 工作台"]
    UI["数据集卡 / 上传 / 预览 / 推荐问题 / 对话流"]
    CARD["结果卡：图表 + 洞察 + 口径胶囊"]
    DRW["SQL 与明细抽屉"]
    BRD["看板页 / 导出"]
    MON["监控页"]
  end

  subgraph L2["② 产品层 — FastAPI"]
    API["/api/datasets · /sessions · /chat/stream · /turns · /boards · /monitor"]
    SSE["SSE 事件网关"]
    SESS["会话注册表（内存）+ 会话库"]
  end

  subgraph L3["③ 编排层 — 阶段机"]
    LOOP["plan → compile → exec → verify → present"]
    VAL["spec 校验 / 结果校验 / 接地"]
    TEL["turn_stage 遥测"]
  end

  subgraph L4["④ 模型层 — DeepSeek"]
    PLAN["plan_spec（JSON 模式，关 thinking）"]
    INS["write_insight"]
    MOCK["离线规则引擎（无 Key 时）"]
  end

  subgraph L5["⑤ 能力层"]
    DUCK["DuckDB 只读沙箱（模板库零拷贝）"]
    GUARD["AST 守卫"]
    COMP["编译器：QuerySpec → SQL"]
    CHART["ChartSpec 生成"]
    KB["语义层 YAML"]
    UPL["CSV/TSV/XLSX 解析"]
  end

  subgraph L6["⑥ 数据层"]
    TPL[("模板库 *.duckdb")]
    DB[("SQLite：会话 / 轮次 / 看板 / 审计 / turn_stage")]
    UP[("上传会话库")]
  end

  subgraph L7["⑦ 基础设施"]
    RUN["uvicorn 单进程 + 静态资源"]
    LOG["结构化日志"]
  end

  UI --> API --> SESS --> LOOP
  LOOP --> PLAN
  LOOP --> INS
  LOOP --> COMP --> GUARD --> DUCK
  LOOP --> VAL
  LOOP --> TEL --> DB
  COMP --> KB
  CHART --> SSE --> CARD
  DUCK --> TPL
  UPL --> UP
  DUCK --> DRW
  CARD --> BRD
  API --> MON
  RUN --- LOOP
```

**一条数据流**：用户在 ① 选数据集或拖 CSV → ② 建会话（内置走模板库只读打开；上传走会话库）→ ⑤ profile 出预览与字段概览 → ③ 阶段机把口语问题编译成 `QuerySpec`（借助 ⑤ 语义层 + ④ 模型）→ ⑤ 编译器生成 SQL → 守卫 → 只读执行 → 校验/修复 → ChartSpec 经 SSE 推 ① 渲染 → ④ 写洞察 + 接地 → ⑥ 落库（轮次/看板/遥测/审计）。**全程无写库、无外网读取。**

### 4.2 一次提问的 5 个阶段

| 阶段 | UI 文案 | 实际动作 | 调模型 | 实测耗时（离线模式） |
|---|---|---|---|---|
| plan | 拆解指标口径 | 生成 QuerySpec + 口径假设 | 1 次 | 130~200ms（含规则引擎） |
| compile | 生成查询 | 校验 → 编译 SQL → 守卫 | 0 | 0~2ms |
| exec | 执行查询 | DuckDB 只读，限额/超时 | 0 | 12~35ms（100 万行聚合） |
| verify | 校验计算 | 空结果/比率/末月/过滤重叠 | 0 | 0~1ms |
| present | 产出洞察 | 写结论 + 数字接地 | 1 次 | 0（mock）/ ~2s（DeepSeek） |

正常路径 **2 次模型调用**；软诊断最多再调用一次 router；失败才追加 `repair_spec`（≤3 次）。前端进度由阶段事件驱动。

### 4.3 能力接口（工具清单）

> v1 的模型**不直接调用工具**：它只产出 spec，权限与副作用由代码路径承担。因此每个能力都标注了副作用与权限。

| 能力 | 输入 | 输出 | 副作用 | 权限 |
|---|---|---|---|---|
| `list_datasets` | — | 数据集目录（行数/锚点/能力/问题） | 无 | 免 |
| `load_dataset` | `dataset_id` | 数据集元信息 + profile | 打开只读连接 | 只读 |
| `profile_dataset` | meta | 字段概览（类型/null 比/基数/样例） | 无 | 免 |
| `suggest_questions` | meta | 推荐问题（含预设 spec） | 无（加载时试跑一次） | 免 |
| `compile_sql` | QuerySpec | SQL + 列名 | 无（纯函数） | 强制前置 |
| `guard_sql` | SQL | 通过/拒绝原因 | 无（纯函数） | 强制前置 |
| `run_sql` | SQL | 结果集（≤2000 行） | 只读执行 + 审计 | 只读 + 限额 |
| `repair_spec` | 错误 + 上版 spec | 新 spec | 无 | 同编译 |
| `build_chart` | spec + 结果 | ChartSpec | 无 | 免 |
| `write_insight` | spec + 结果摘要 | 洞察 JSON | 无 | 免 |
| `get_detail_rows` | `turn_id` | 分页明细 | 无 | 只读 |
| `ingest_upload` | 文件 | upload_id + 通用数据集 meta | 写会话目录 | 白名单 + 限额 |
| `pin_to_dashboard` | `turn_id` | card_id | 写 SQLite | 审计 |
| `export_brief` | `card_id` / `report_id` | HTML（内嵌 PNG） | 生成文件 | 审计 |
| `create_report` | `card_ids/images` | `report_id/status` | 持久化任务 | 审计/轮询 |
| `monitor_summary` | 天数 | 聚合指标 | 无 | 免 |

### 4.4 语义层与指标

```
knowledge/datasets/customer_personality/{schema,metrics,questions}.yaml
knowledge/datasets/online_retail_ii/{schema,metrics,questions}.yaml
```

`schema.yaml`：字段（规范名/业务名/类型/同义词）、`capabilities`、`traps`、视图说明、时间字段与单位。
`metrics.yaml`：`id / name / synonyms / source / kind(simple|ratio) / expr 或 numerator+denominator / required_where / format / default_chart / caveats`。
`questions.yaml`：策划问题 + **预设 QuerySpec**（点击即出图，0 模型调用且保证可执行）。

**两个数据集**

| | 客户画像（A） | 电商交易（B） |
|---|---|---|
| 表/视图 | `customers` / `campaign_responses`、`category_spend` | `order_items` / `customer_rfm`、`customer_segments` |
| 规模 | 2,240 行 × 36 列 | 1,033,036 行 × 13 列（去重 34,335 行） |
| 粒度 | 一行一个客户（快照） | 一行一条订单明细 |
| 锚点 | 2014-06-29（注册日） | 2011-12-09（下单时间） |
| 指标数 | 12 | 10 |
| 能力 | 客群/品类/活动；**无交易时间序列** | 交易序列/退货/RFM；**无品类字段** |

**口径示例（`if` 里最值钱的部分）**

```yaml
- id: avg_income
  source: customers
  kind: simple
  expr: AVG(income)
  required_where: ['income IS NOT NULL']     # 24 条缺失被结构性排除
- id: gmv
  source: order_items
  expr: SUM(line_revenue)
  required_where: ['quantity > 0', 'NOT is_cancelled', 'is_product']
```

### 4.5 系统提示词草案（实际生效）

**规划器（PLANNER_SYSTEM）**

```
你是「运营分析助手」的查询规划器。你不会写 SQL，只输出结构化查询计划（QuerySpec）。
1. 只能使用列出的指标 id 与字段名；不得自造字段、不得臆造品类/渠道。
2. 一次只查一个数据源。
3. 相对时间用 relative（如「近12个月」），系统会用数据锚点解析，禁止使用当前日期。
4. 比率类指标用指标 id，不要自己写计算式。
5. 超出数据集能力时，在 assumptions 说明并给最接近的替代口径。
6. 只输出 JSON。
```

运行时再注入：数据集 schema、指标目录（含 `required_while`）、`traps`、数据锚点、上一轮 spec（多轮追问时）。

**洞察（INSIGHT_SYSTEM）**

```
每个数字都必须来自结果集；headline 一句话结论；bullets 2-3 条；
caveats 写口径与局限；只输出 JSON。
```

### 4.6 上下文与记忆

| 内容 | 进上下文吗 | 策略 |
|---|---|---|
| 系统提示 + 数据集 schema/指标目录 | 常驻 | 每次请求重建，约 1.5k tokens |
| 查询结果 | **不进**（除洞察） | 只把列名 + 前 60 行 + 行数交给洞察调用 |
| 明细数据 | 不进 | 前端按 `turn_id` 取 |
| 历史轮次 | 仅上一版 spec | 多轮只带 previous spec，由模型做增量修改 |
| 跨会话 | 看板 | 卡片存 spec + SQL + 结果快照，可随时重算 |

### 4.7 权限与安全

| 等级 | 动作 | 处置 |
|---|---|---|
| **L4 硬禁止** | DDL/DML、`ATTACH`/`COPY`/`INSTALL`/`LOAD`、多语句、文件函数、系统表、`CURRENT_DATE/NOW` | 引擎级 + AST 双重拒绝，失败关闭 |
| **L3 外发** | 导出含数据简报 | 仅本地文件下载 |
| **L2 写入** | 固定看板、反馈、上传入库 | 放行 + 审计 |
| **L1 只读查询** | `run_sql` | 表白名单 + 限额 + 10s 超时 + 审计 |
| **L0 元数据** | profile / 目录 / 推荐问题 | 免审 |

实现要点：
1. DuckDB 以 `read_only=True` + `enable_external_access=false` 打开模板库；实测 `FROM 'x.csv'`、`read_csv_auto`、`ATTACH` 全部被引擎拒绝。
2. `sqlglot` AST 守卫：单条 SELECT/UNION、表 ∈ 白名单（CTE 名剔除）、函数黑名单、必须 LIMIT、禁墙钟函数。
3. 上传：仅 `.csv/.tsv/.txt/.xlsx`，≤50MB/200 万行，落本地会话目录。
4. 每条执行的 SQL 写 `audit` 表，可在监控页追溯。

### 4.8 降级矩阵

| 故障 | 用户看到 | 降级路径 |
|---|---|---|
| 模型超时/限流 | "服务异常，已保留上一次结果" | 重试 1 次 → 报错并给推荐问题 |
| spec 校验失败 | "自动修正（1/3）：字段不存在" | `repair_spec` ≤3 次 → 交还问题 + 可选项 |
| 结果为空 | "当前条件下没有数据" | 提示放宽时间/去过滤/换维度 |
| 比率越界/负金额 | 图正常 + 黄色口径条 | 标注不阻断 |
| 末月不完整 | 黄色口径条 | 明确提示末段趋势与环比谨慎解读 |
| 过滤与口径重叠 | 黄色口径条 | 提示结果可能退化为 0%/100% |
| 洞察数字无法回溯 | 移除该条断言并标注 | 保留图表与其余结论 |
| 数据集未准备 | 卡片置灰 + 原因 | 提示运行 fetch/prepare 脚本 |
| 上传解析失败 | 400 + 具体原因 | 支持 UTF-8/GBK、分隔符嗅探 |

### 4.9 可观测性与监控面板

`s04` 钩子在每阶段结束写一行 `turn_stage(session_id, turn_id, stage, attempt, latency_ms, tokens_in/out, model, outcome, error_code)`。`GET /api/monitor/summary?days=7` 聚合出：

- 单轮 p50/p95/最大值
- Token 消耗（按天、按模型）
- **SQL 首次通过率**（无修复轮次占比）与 **自愈率**（首次失败后修正成功占比）
- 阶段 p95 堆叠（拆口径/生成查询/执行/校验/洞察）
- 错误分布 Top + 最近失败轮次

前端「监控」页以 4 张卡 + 阶段条形 + 每日 Token 柱状 + 错误列表呈现。

### 4.10 技术栈与部署

| 层 | 选型 | 说明 |
|---|---|---|
| 前端 | Next.js 16 App Router + React 19 + TypeScript strict + Tailwind CSS 4 + Lucide + ECharts 5（按需，`next/dynamic` 懒加载） | 三路由：`/workbench` /board /monitor；语义 token 走 `@theme`；SSE 用 fetch streaming + AbortController；任务状态机与 URL 恢复在 `lib/state` |
| 图表 | **前端 `ChartSpec → ECharts option`** | 切图型 0 请求；主题统一在前端；纯函数有单测 |
| 后端 | Python 3.12 + FastAPI 0.116 + Starlette 0.48 + SSE（手写，无 sse-starlette） | 单进程；`StreamingResponse` 推事件 |
| 模型 | DeepSeek `deepseek-flash`（OpenAI SDK，`/chat/completions` + JSON 模式 + 关 thinking） | 无 Key 时自动切离线规则引擎 |
| 查询 | DuckDB 2.0.1（嵌入式，只读模板库） | 100 万行聚合 12~35ms |
| 数据准备 | polars 2.2 + fastexcel（xlsx）+ PyYAML | 一次性离线 |
| 存储 | SQLite（会话/轮次/看板/审计/遥测）+ 文件 | 无外部服务 |
| 部署 | 两个应用：`node .next/standalone/server.js`（3000，standalone + 静态资源复制）+ `uvicorn`（8000，纯 API）；Next `rewrites` 把 `/api/*` 同源代理到后端 | `BACKEND_URL` 在构建时注入；`run.ps1` 一键起两个 |

### 4.11 核心契约

```jsonc
// QuerySpec —— 可执行的语义单元
{ "dataset_id": "online_retail_ii", "source": "order_items",
  "intent": "trend", "metrics": ["gmv"], "dimensions": [],
  "time": { "field": null, "range": {"start":"2011-01-01","end":"2011-12-09"},
            "grain": "month", "anchor": "2011-12-09", "relative": "近12个月" },
  "filters": [], "compare": false, "limit": 24, "sort": "metric_desc",
  "chart": "line", "title": "近 12 个月 GMV 月度趋势", "assumptions": [] }

// ChartSpec —— 只说"表达什么"
{ "type":"line", "x":"period", "y":["gmv"], "series":null,
  "number_format":{"gmv":"currency"}, "labels":{"period":"期间","gmv":"GMV（销售额）"},
  "unit":"英镑", "note":"区间 2011-01-01 ~ 2011-12-09",
  "annotations":[{"kind":"avg_line","value":...}] }

// SSE 事件
event: stage   {"stage":"plan","label":"拆解指标口径","status":"done","latency_ms":180}
event: chart   {"turn_id":"...","chart":{...},"columns":[...],"rows":[...],"sql":"SELECT ..."}
event: insight {"headline":"...","bullets":[{"text":"..."}],"caveats":[...]}
event: notice  {"level":"warning","text":"..."}
event: done    {"turn_id":"...","status":"ok","repairs":0,"latency_ms":198}
```

### 4.12 多轮下钻

不做"历史全塞回去重写"，而是 **spec 增量 patch**：追问 → 模型基于上一版 spec 只改用户提到的部分（时间/过滤/维度）→ 重新编译 → 刷新图表。

| 追问 | 判定 | 成本 |
|---|---|---|
| 换图型 | 规则改 ChartSpec | 0 调用，瞬时 |
| 加过滤/改时间 | patch | 1 次（可走快配置） |
| 新问题 | 新 spec | 2 次 |
| 重跑 | 同 spec | 命中缓存（v1.5） |

### 4.13 图表选型

| 意图 | 图型 |
|---|---|
| 趋势 | 折线（单序列带面积） |
| 对比/拆解 | 柱状（含均值参考线） |
| 构成 | 饼图（≤8 类，spec 显式指定） |
| 单值 | 指标卡（多指标并列） |
| 明细 | 表格 |
| 分层 | 柱状（segment 维度） |

模型/编译器只给 `ChartSpec`；ECharts option 由前端 `option.ts` 生成，用户可切换图型（v1.5 开放交互切换 UI）。

### 4.14 校验规则（18 条）

| # | 规则 | 触发点 | 处置 |
|---|---|---|---|
| 1 | 单语句、仅 SELECT/UNION | AST | 拒绝 |
| 2 | 表 ∈ 白名单 | AST | 拒绝 |
| 3 | 函数 ∉ 黑名单（文件/DDL/墙钟） | AST | 拒绝 |
| 4 | 必须带 LIMIT | AST | 拒绝 |
| 5 | 执行超时 | 运行时 | 中断 |
| 6 | 结果为空 | 结果 | 提示放宽，不出洞察 |
| 7 | 比率 ∈ [0,1] | 结果 | caveat |
| 8 | 金额非负 | 结果 | caveat |
| 9 | 指标列全空 | 结果 | caveat |
| 10 | 维度基数 >60 | 结果 | 建议 Top N |
| 11 | 末周期不完整 | 结果（锚点） | caveat |
| 12 | 过滤字段已含在指标口径中 | 结果 | caveat（防退化） |
| 13 | 指标 `required_where` 缺失 | 编译 | 强制注入 |
| 14 | 字段/能力不存在 | 编译 | 拒绝并提示可用项 |
| 15 | 时间字段不可用于该数据源 | 编译 | 拒绝（RFM 视图自动降级为 `r_days`） |
| 16 | 相对时间未锚定/墙钟函数 | 编译 + 守卫 | 拒绝 |
| 17 | 洞察数字无法回溯 | 洞察 | 移除该条断言 |
| 18 | 客群指标含空 customer_id / 退货行 | 编译 | 强制过滤 |

### 4.15 前端信息架构

```
┌ 数据集卡（行×列 / 锚点 / 能力 / 推荐问题） + 拖拽上传 ┐
├ 左栏：当前数据集 / 口径提醒 / 推荐问题 / 字段概览（缺失率） ┤
├ 对话：问题气泡 → 阶段条（真实事件）→ 图表 → 洞察 → 口径条 ┤
├ 动作：查看 SQL 与明细 / 固定看板 / 导出简报 / 👍👎 / 耗时 ┤
└ 底部：输入框（Enter 发送） + "数据截至 X" 提示            ┘
```

---

## 5. 实施状态与验收

### 5.1 目录

```
ops-bi-agent/
  backend/{app,api,agent,compile,charts,validate,llm,metadata,models,duck,sqlguard,store,uploads,prepare,timeanchor,config}.py
  knowledge/datasets/{customer_personality,online_retail_ii}/{schema,metrics,questions}.yaml
  scripts/{fetch_datasets,prepare_datasets,smoke,e2e}.py
  frontend/
    app/{layout,page,error,loading,not-found}.tsx · workbench/page.tsx · board/page.tsx · monitor/page.tsx
    components/{ui,layout,charts}/ · features/{workbench,board,monitor}/
    lib/{api,stream,state,charts,format} · styles/globals.css
    tests/{turn-machine,errors,option,components}.test.ts(x) · e2e/core.spec.ts
  tests/{test_core,test_contract,test_upload_api}.py
  data/{raw,prepared,sessions,uploads,app.sqlite3}
```

### 5.2 里程碑完成情况

| 层 | 内容 | 状态 |
|---|---|---|
| M1 | 两数据集预处理 + 编译器 + 阶段机 + 图表 + Next.js 工作台 | ✅ 跑通 D1/D4 |
| M2 | 守卫 + 18 条校验 + 修复循环 + 监控页 + 降级 | ✅ |
| M3 | 上传、推荐问题、多轮 patch、看板、导出、测试、README | ✅ |

### 5.3 BLUEPRINT 六条验收

| 标准 | 落点 |
|---|---|
| 可运行 | `pip install -r requirements.txt` → `fetch → prepare → uvicorn`，一条命令起 |
| 可容错 | §4.8 降级矩阵 + 上传/空结果/修复失败路径 |
| 可观测 | `turn_stage` + 监控页（耗时/Token/自愈率/错误） |
| 可测试 | 122 项 pytest + 55 项前端 vitest（状态机/错误/图表/组件/报告）+ 7 条 Playwright E2E |
| 可部署 | 双应用（Next standalone + FastAPI）+ `.env` 外置 |
| 可度量 | 监控页与 `manifest` 提供 TTFV/时延/通过率/自愈率 |

### 5.4 已验证项

- 内置数据集：A 2,240 行 / B 1,033,036 行，锚点与口径过滤生效。
- 9 个查询用例 + 2 个越权/混口径拒绝用例通过。
- HTTP + SSE 全链路、看板固定/重算/导出、上传（UTF-8/GBK/分号 CSV）、监控聚合。
- 浏览器实测（Chrome headless）：无 console 错误，趋势/ KPI / 多轮 / SQL 抽屉 / 看板 / 监控均正常渲染。

---

## 6. 风险

| # | 风险 | 影响 | 缓解 |
|---|---|---|---|
| R1 | 业务口径与团队定义不一致 | 高 | 指标 `traps` + 口径可见 + SQL 可展开 + 后续支持管理员改口径 |
| R2 | 客户画像的快照口径被误当窗口口径 | 高 | 能力声明 + 拒绝"近 N 天复购" + caveat |
| R3 | 模型把不支持的问题硬答 | 中 | 能力校验 + 建议替代问法 |
| R4 | 上传数据被当作有业务口径 | 中 | 通用指标明确标注 + traps |
| R5 | 100 万行 × 并发内存 | 中 | 只读共享模板 + 512MB/会话 + 2 线程 |
| R6 | 无 DeepSeek Key 时体验受限 | 中 | 离线规则模式 + UI 明示，Key 配好即切换 |
| R7 | 一次性只查一个数据源 | 低 | 明确报错并建议拆问 |

## 7. 决策记录（相对 v0.2）

| 编号 | 决策 | 状态 |
|---|---|---|
| D1 | 模型不写 SQL，改由编译器从 QuerySpec 生成 | ✅ 已实施（口径过滤 100% 生效） |
| D2 | 前端负责 `ChartSpec → option`，后端只发声明式 spec | ✅ 已实施 |
| D3 | 相对时间锚定数据最大日期（B 为 2011-12-09） | ✅ 已实施并测试 |
| D4 | 内置数据集改为 A 客户画像 + B 交易流水，不做跨表 | ✅ 已实施 |
| D5 | 无 Key 时自动进入离线规则模式 | ✅ 已实施（演示与测试均可用） |
| D6 | 手写 SSE，不引 sse-starlette（避免 Starlette 版本冲突） | ✅ 已实施 |
| D7 | 上传数据只给通用指标，不臆造业务口径 | ✅ 已实施 |
| D8 | 监控面板内建，不接 Prometheus | ✅ 已实施 |
| D9 | 图表切换 UI、偏好记忆、子 Agent 隔离修复 | ⏳ v1.5 |
| D10 | 外部数仓 DataSource、每日自动日报、团队共享 | ⏳ v2 |
