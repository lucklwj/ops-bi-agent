# 运营对话式自助 BI 助手

一句话：**打开页面就能用**的对话式分析工作台——点内置真实数据集或拖入 CSV，用日常话提问，几秒内拿到可核对的图表与洞察，并能固定到看板 / 导出简报。

- 无需任何数据库配置（DuckDB 嵌入式，会话级只读沙箱）
- 提问会被**编译成结构化 `QuerySpec`**，再由代码生成只读 SQL；模型不写 SQL
- 每个阶段真实可见：拆解口径 → 生成查询 → 校验计算（异常自动修正）→ 产出洞察
- 每张图都能展开 **SQL 与数据明细**，口径可逐行核对
- 多轮追问基于 spec 增量修改；刷新页面可恢复会话与最近结果
- 看板支持按数据集筛选，卡片标明所属数据集；周报支持合并报告（按数据集分章节）或按数据集分别生成独立报告
- 左侧历史支持置顶、取消置顶和删除；当前会话删除后回到首页，运行中的会话拒绝删除
- 洞察区分“数据事实”与“归因推测（待验证）”；会话内维护结构化口径/锚点记忆
- 诊断类问题（“为什么最近下跌”）自动走 2 步：整体趋势 → 异常月按国家拆解，过程可见
- 首购/新客/留存问题走 cohort 视图：按首购月给出首购规模与第 1–12 个月回访人数
- 导出为自包含 HTML（内嵌图表 PNG）；看板可多选生成综合报告，异步任务可轮询/取消/下载
- 多文件上传项目：自动探测同名关联键，用户确认主表与 join 后生成只读 VIEW，再进入同一套分析链路
- 同构数据原地更新：覆盖/追加/按主键 upsert，保留术语、自定义口径、示例、看板和关系；看板的“刷新并配置本周周报”内置报告生成，配置后点击“生成综合报告”，支持合并或按数据集分别导出
- 删除上传数据集：在“管理上传数据”中删除上传数据集及其上传源文件、关联会话、看板卡片、术语、自定义口径与更新记录；运行中的分析/更新/巡检会拦截删除，内置数据集不可删，已导出的 HTML 报告保留
- 完整结果导出：任意 turn 或看板卡片可下载安全受限的 CSV / XLSX，绕开 500 行图表展示上限
- 运营分析原语：留存热力、事件漏斗、帕累托 CR80、标准同环比表；同一 `ChartSpec` 摘要驱动前端、简报、综合报告和 AI 诊断；原语洞察支持模型基于代码摘要输出业务解释与追问建议
- Planner 值域感知：低基数维度可附带 Top 10 实际样本；严格出境模式默认不发真实枚举，原语 AI 洞察复用摘要候选接地
- 上下文策略：Planner 显式输出 `inherit/override/reset`；省略主语的追问也能承接，`reset` 会丢弃旧历史；严格模式不新增历史数据出境
- 空结果取值纠偏：未知字符串过滤/漏斗步骤转为本地 2–3 个真实值选项；合法空结果保持不变；宽 schema 按词法保留高相关字段/术语
- 负向 Planner 记忆：低分反馈与自动修复问题生成待审核提醒；只有批准后才在相似问题中注入，按 owner/dataset 隔离，严格出境模式不注入
- 评测覆盖：Benchmark 支持上传单表、多表项目、funnel、负向记忆与 Value Linking fixture；报告输出 false clarify/refusal 与幻觉接地违规率
- 可选混合检索：`RETRIEVAL_SCORER=hybrid` 使用 OpenAI-compatible embedding 与词法分数混合，批量缓存、失败/未配置自动回退；strict 模式强制本地词法
- 自适应 Step-2：明显的下跌诊断继续确定性自动下钻；非显式时间的原因类问题由 `router` 判断是否值得第二步，失败/严格模式/无有效维度时保守跳过
- 内置可观测性面板：耗时 / Token / **自愈率**
- 47 道离线 Benchmark：按执行结果集对比独立参考 SQL，量化首次通过率、最终准确率、自愈率、p50/p95 和成本
- 业务术语 / 上传数据自定义口径（受限公式 AST，不存 SQL）；点赞生成待审核 Planner 示例，按 owner + dataset 检索 Top 2
- 歧义问题返回 2–3 个可点击口径选项；打开数据集自动执行确定性数据体检（不调用模型）

## 技术栈

| 层 | 选型 |
|---|---|
| 前端 | **Next.js 16 App Router + React 19 + TypeScript strict + Tailwind CSS 4 + Lucide**，ECharts 按需懒加载 |
| 后端 | Python 3.12 + FastAPI，SSE（手写），DuckDB 2.0.1（只读沙箱），SQLite |
| 模型 | DeepSeek `deepseek-flash`（JSON 模式）；无 Key 自动切离线规则引擎 |
| 测试 | pytest 219 · Vitest + RTL 82 · Playwright 12（系统 Chrome） |

## 快速开始

```powershell
# 1) 后端依赖与数据（首次）
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env        # 填 DEEPSEEK_API_KEY；不填则离线规则模式
.venv\Scripts\python scripts/fetch_datasets.py
.venv\Scripts\python scripts/prepare_datasets.py

# 2) 一键起前后端（首次会自动 npm install + next build）
.\run.ps1
# 若双击、或从 cmd 里运行，请用 run.cmd（Windows 默认把 .ps1 关联到记事本）
# .\run.cmd
# 前端 http://127.0.0.1:3000/workbench
# API  http://127.0.0.1:8000/api/health（:8000 根路径会 307 到前端）
```

分开启动：

```powershell
# 终端 A：API
.venv\Scripts\python -m uvicorn backend.app:app --port 8000

# 终端 B：前端
cd frontend
npm install
npm run dev            # http://localhost:3000，/api 由 Next rewrites 代理到 8000
```

生产构建：

```powershell
cd frontend
$env:BACKEND_URL="http://127.0.0.1:8000"   # rewrites 在构建时固化
npm run build
npm run start          # 3000（standalone）
```

## 部署

生产环境按 [`docs/deployment-volcengine.md`](docs/deployment-volcengine.md) 部署到火山引擎 veFaaS（后端 + 前端两个函数）与 API 网关，数据文件走 TOS 预签名直传，登录用邀请码换 HttpOnly Cookie。关键点：

- 后端入口 `./run.sh`（端口 8000），前端入口 `sh ./run.sh`（端口 3000），前端构建时设 `NEXT_DISABLE_REWRITES=1`，由网关按 `/api` 与 `/` 分流。
- 生产环境变量见 [`.env.example`](.env.example)，模型 Key、`AUTH_SECRET`、`INVITE_CODES` 与 TOS 凭据只通过平台环境变量或 Secret 注入，不进仓库。
- 本地开发不需要登录，上传文件落在 `data/uploads/`；生产使用 TOS 对象存储，SQLite 定期备份到 TOS。

## 文档

按《AI Agent 产品 Vibe Coding 通用技术栈手册 V2.1》与《通用前端技术栈手册 V1.0》补齐的过程产物都在 [`docs/`](docs/)：

| 文件 | 内容 |
|---|---|
| [`docs/prd.md`](docs/prd.md) | 产品 PRD |
| [`docs/handbook-v2.1.md`](docs/handbook-v2.1.md) | 后端技术栈手册副本 |
| [`docs/adaptation-statement.md`](docs/adaptation-statement.md) | 技术适配声明（默认项 / 按需模块 / 偏离与恢复条件 / 底线检查） |
| [`docs/frontend-adaptation.md`](docs/frontend-adaptation.md) | 前端技术适配声明（V1.0 §23） |
| [`docs/stage-01.md`](docs/stage-01.md) | 第 1 阶段技术开发文档（含真实冒烟 S1–S6） |
| [`docs/stage-02-frontend.md`](docs/stage-02-frontend.md) | 第 2 阶段前端开发文档（§24 状态矩阵 / 验收结果） |
| [`docs/audit-2026-12-11.md`](docs/audit-2026-12-11.md) | 两份手册的符合性审计与整改记录 |
| [`docs/audit-fix-2026-12-12.md`](docs/audit-fix-2026-12-12.md) | 二次缺陷核实与修复记录（18 项 + 回归测试） |
| [`docs/analysis-v2.md`](docs/analysis-v2.md) | 分析闭环 v2：路线意见 + M1（事实/推测、会话记忆） |
| [`docs/cohort-retention.md`](docs/cohort-retention.md) | 首购 cohort 留存：口径、视图、指标与验证 |
| [`docs/report-export.md`](docs/report-export.md) | 导出简报（图片）与看板综合报告：实现与手册审计 |
| [`docs/deployment-volcengine.md`](docs/deployment-volcengine.md) | 火山引擎 veFaaS 上线：TOS、登录隔离、备份与部署命令 |
| [`benchmarks/README.md`](benchmarks/README.md) | 离线评测题库、指标定义、运行方式与诚实性边界 |
| [`docs/phase1-semantics-benchmark.md`](docs/phase1-semantics-benchmark.md) | P1：Benchmark、业务口径、示例飞轮、澄清协议与数据体检 |
| [`docs/phase2-multi-table.md`](docs/phase2-multi-table.md) | P2：多文件上传、关系确认、只读 VIEW 与防锁/防冲突设计 |
| [`docs/p3-updates-exports-primitives.md`](docs/p3-updates-exports-primitives.md) | P3：数据更新、完整结果导出、运营分析原语与报告语义 |
| [`docs/ai-phase1-insight-values-eval.md`](docs/ai-phase1-insight-values-eval.md) | AI Phase 1：原语 AI 洞察、值域样本与评测基线 |
| [`docs/ai-phase2-context-values-retrieval.md`](docs/ai-phase2-context-values-retrieval.md) | AI Phase 2：上下文策略、空结果纠偏、负向记忆与评测覆盖 |
| [`docs/ai-phase3-embedding-hybrid.md`](docs/ai-phase3-embedding-hybrid.md) | AI Phase 3：可选 Embedding / 混合检索与自适应 Step-2 |
| [`docs/hardening-2026-12-16.md`](docs/hardening-2026-12-16.md) | 数据列表分页、测试隔离、任务一致性、更新恢复与启动安全 |
| [`docs/frontend-redesign-wren-chatgpt.md`](docs/frontend-redesign-wren-chatgpt.md) | Wren 式视觉系统、ChatGPT 式对话壳层、会话历史与首页提问 |
| [`docs/smoke-real-2026-12-11.json`](docs/smoke-real-2026-12-11.json) | 真实模型冒烟原始记录（S1–S6，不含密钥） |
| [`docs/architecture.md`](docs/architecture.md) | 架构方案 v0.6 |

## 离线评测摘要

`deepseek-flash` · planner v13 / insight v8 / router v1 · 2026-12-16（UTC）· 47 题（40 可回答 + 2 能力缺口 + 5 模糊澄清）· 100% 结果集等价 · false clarify/refusal 0% · 接地删除 4/40

| 指标 | 结果 |
|---|---:|
| 首次通过率 | **100.0%**（40/40） |
| 最终准确率 | **100.0%**（40/40） |
| 自愈率 | 0.0%（本轮无需修复） |
| 能力缺口处理 | **100.0%**（2/2，拒答或明确说明后的替代口径） |
| 澄清准确率 | **100.0%**（5/5） |
| 延迟 p50 / p95 | **4,991 / 9,822 ms** |
| 估算成本 | **$0.1228**（约 $0.00261/题） |

判分是**执行结果集等价**，不是 SQL 文本相似度；模型输出的是 `QuerySpec`，SQL 由代码编译。
这是 47 道工程回归题的单次运行结果，不是统计意义上的准确率；完整方法、题库、限制和原始结果见
[`benchmarks/README.md`](benchmarks/README.md)。复跑会受模型采样影响。

## 内置数据集

| 数据集 | 规模 | 粒度 | 用途 |
|---|---|---|---|
| **客户画像与活动响应**（Customer Personality Analysis） | 2,240 行 × 36 列 | 一行一个客户（快照） | 客群画像、活动响应、品类消费、流失风险 |
| **电商交易流水**（Online Retail II, UCI #502） | 1,033,036 行 × 13 列 | 一行一条订单明细 | GMV 趋势、商品/国家结构、复购、RFM 分层、退货率 |

数据均不提交进仓库：`fetch_datasets.py` 负责获取，`prepare_datasets.py` 做规范化与派生列。

**已内置的口径护栏（结构性保证，不靠提示词自觉）**

- 客户画像：涉及收入的指标强制 `income IS NOT NULL`；异常出生年份（1893/1899/1900）的 age 置空；常量列 `z_*` 在概览中隐藏。
- 交易流水：金额类指标强制排除取消单（`invoice_no` 以 `C` 开头）、退货行（`quantity < 0`）与非商品行；客群类指标强制排除无 `customer_id` 的游客订单。
- **时间锚点**：交易数据止于 2011-12-09，「近 12 个月」一律解析为 2010-12 ~ 2011-12-09，不使用当前日期。
- RFM 视图（`customer_rfm` / `customer_segments`）用 `NTILE(5)` 纯 SQL 实现，不引入聚类模型。

## 架构

```
Next.js 16 (3000)  ──/api/* 同源代理──▶  FastAPI (8000)
  App Router / RSC 壳                      ├─ agent/  计划 → 编译 → 执行 → 校验 → 呈现
  Tailwind + Lucide                        ├─ compile/  QuerySpec → 只读 SQL（代码生成）
  fetch streaming + AbortController        ├─ sandbox/  只读 DuckDB（外部文件访问关闭）
  URL ?session= 恢复                       ├─ knowledge/ 数据集语义层与指标口径（YAML）
                                           └─ SQLite   会话 / 看板 / 审计 / turn_stage
```

一次提问的正常路径只调用模型 **2 次**（生成 QuerySpec、写洞察），失败才追加修复调用；四个进度阶段由真实事件驱动。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 模型模式 + 数据集就绪状态 |
| GET | `/api/datasets?upload_limit=24&upload_offset=0` | 内置数据集 + 当前 owner 按页返回的上传卡片、字段概览、指标口径、推荐问题；不再扫描上传目录 |
| POST | `/api/auth/login` | 邀请码换短期 HttpOnly Cookie；生产 `/api/*` 需登录 |
| POST | `/api/auth/logout` | 清除登录 Cookie |
| GET | `/api/auth/me` | 当前用户 |
| POST | `/api/uploads` | 直接上传 CSV/TSV/XLSX（本地开发 / 小文件） |
| POST | `/api/uploads/presign` | 生产环境 TOS 预签名直传 |
| POST | `/api/uploads/{id}/complete` | 完成 TOS 上传，返回 202 并异步解析 |
| GET | `/api/uploads/{id}` | 上传任务状态与数据集 |
| GET | `/api/upload-projects?scope=unconfirmed` | 当前 owner 的待确认/失败多表项目 |
| POST | `/api/upload-projects` | 创建多文件项目与各文件上传目标 |
| POST | `/api/upload-projects/{id}/files/{file_id}` | 本地模式项目文件直传（流式大小限制） |
| POST | `/api/upload-projects/{id}/complete` | 项目文件齐全后异步解析（202） |
| GET | `/api/upload-projects/{id}` | 项目与文件状态 |
| DELETE | `/api/upload-projects/{id}` | 清理未确认项目及其 TOS 源文件/归档 |
| GET | `/api/upload-projects/{id}/relations?primary=...` | 候选关联键、列元数据与右侧键诊断 |
| POST | `/api/upload-projects/{id}/relations/preview` | 对任意左右列做只读关联预览校验 |
| POST | `/api/upload-projects/{id}/relations` | 确认主表/关联/join 并构建 VIEW |
| GET | `/api/datasets/{id}/update-targets` | 查询可原地更新的表与字段 |
| POST | `/api/datasets/{id}/updates` | 创建同构数据更新任务 |
| POST | `/api/datasets/{id}/updates/{update_id}/complete` | 异步校验、合并并重建数据库（202） |
| GET | `/api/datasets/{id}/updates/{update_id}` | 更新状态与数据版本 |
| POST | `/api/boards/refresh-all` | 刷新选定/全部看板卡片 |
| GET | `/api/turns/{turn_id}/export?format=csv|xlsx` | 导出完整 turn 结果 |
| GET | `/api/boards/{card_id}/export?format=csv|xlsx` | 导出完整看板卡片结果 |
| POST | `/api/boards/reports/images/presign` | 报告图表图片 TOS 直传 |
| POST | `/api/sessions` | 按 dataset_id 开会话 |
| GET | `/api/sessions/{id}` | 会话详情（数据集 + 模型模式） |
| GET | `/api/sessions/{id}/turns` | 轮次摘要列表（刷新恢复用） |
| POST | `/api/chat/stream` | SSE：stage / chart / insight / notice / error / done |
| GET | `/api/turns/{id}` | 单轮详情（SQL、结果、洞察） |
| POST | `/api/turns/{id}/feedback` | 👍/👎 反馈；点赞会生成待审核示例候选 |
| GET/POST/DELETE | `/api/datasets/{id}/semantics`、`/terms`、`/custom-metrics` | owner 业务术语和受限自定义口径 |
| GET/POST | `/api/examples`、`/api/examples/{id}/approve|reject` | 审核 Planner 示例（owner + dataset 隔离） |
| GET/POST | `/api/datasets/{id}/inspection`、`/refresh` | 确定性数据体检（无模型调用） |
| POST/GET/DELETE | `/api/boards` | 看板卡片（固定、列表、删除） |
| POST | `/api/boards/{id}/refresh` | 按最新口径重算 |
| POST | `/api/boards/{id}/export` | 导出单卡片 HTML 简报（可选 PNG 截图） |
| GET | `/api/boards/{id}/export.md` | 兼容旧 Markdown 简报 |
| POST | `/api/boards/reports` | 创建综合报告任务（202，返回 report_id/status） |
| GET | `/api/boards/reports/{id}` | 查询报告任务状态、下载地址、Token/耗时 |
| POST | `/api/boards/reports/{id}/cancel` | 取消排队/生成中的报告 |
| GET | `/api/boards/reports/{id}/download` | 下载完成的 HTML 综合报告 |
| GET | `/api/monitor/summary?days=7` | 耗时 / Token / 自愈率 / 错误分布 |

所有 JSON 接口都声明了响应模型（`backend/schemas.py`）与错误响应；HTML 下载接口声明 `text/html` 与统一错误结构。OpenAPI 在 `http://127.0.0.1:8000/docs` 可查。

## 离线规则模式

没有 `DEEPSEEK_API_KEY` 时自动进入 `mock` 模式：推荐问题、固定问法与常见自由提问仍可跑通（规则引擎把问题映射到 QuerySpec），页面顶部会明确标注「离线规则模式」。若 Key 存在但客户端初始化失败，服务不会崩溃，而是回退到离线模式并在 `/api/health` 的 `llm.fallback_reason` 说明原因。

## 测试

```powershell
# 后端
.venv\Scripts\python -m pytest tests -q      # 219 项

# 前端
cd frontend
npm run lint        # ESLint
npm run typecheck   # tsc --noEmit
npm test            # Vitest + RTL，82 项
npm run build       # Next 生产构建
npm run verify      # lint + typecheck + test + build

# 真实浏览器（先起 8000 + 3000；使用系统 Chrome）
npm run e2e         # 12 条：核心闭环 / 刷新恢复 / 移动端 / 2 步诊断 / cohort 留存 / 报告 / 监控 / 项目 / 首页提问 / 历史抽屉 / 置顶删除
node scripts/screenshots.mjs   # 1440/1280/768/390 截图 + 溢出检查
```

重启恢复验证（后端）：

```powershell
.venv\Scripts\python scripts/verify_recovery.py before
# 重启 uvicorn
.venv\Scripts\python scripts/verify_recovery.py after
```

`data/samples/渠道日报_样例.csv` 是一份可直接拖入体验上传路径的样例数据。

## 运行契约

- **统一错误结构**：所有非 2xx 响应为 `{"error":{"code","message","details"}}`（含 422）；堆栈只进服务端日志。
- **SSE 事件**：常规 `stage* → chart → insight →（notice 可选）→ done | error`；歧义时 `stage* → clarify → done`，`done.status=needs_clarification`，没有 `chart/insight`，用户点击选项后携带该 option 的 `spec` 重新请求，不再次调用 planner。`error` 使用同一结构。
- **会话可恢复**：会话与上一版 `QuerySpec` 落 SQLite；前端用 `?session=` + `/turns` 重建设对话。
- **状态受控**：`turns.status ∈ {running, ok, error, empty, interrupted, needs_clarification}`；客户端断开时标记 `interrupted`。
- **时间锚点**：相对时间一律以数据集最大日期为准，禁止 `CURRENT_DATE/NOW`。

## 界面

界面截图由本地 Playwright 会话生成到 `screens/`；该目录在 `.gitignore` 中，不随仓库分发，避免 README 引用不存在的图片。

当前界面采用 Wren 式平静工作区与 ChatGPT 式对话结构：顶栏保留全局导航，工作台左侧按“置顶 / 今天 / 本周 / 更早”展示最近对话，支持三点菜单置顶/删除；首页不再重复展示中央最近对话，只保留提问框与内置数据源，上传数据集通过“管理上传数据”对话框集中打开、更新；会话页取消常驻数据集侧栏，改为顶部上下文条与“数据集与推荐问题”对话框。视觉上使用 Geist 字体、近白背景、细边线、统一语义色与克制的进度轨迹。设计说明见 [`docs/frontend-redesign-wren-chatgpt.md`](docs/frontend-redesign-wren-chatgpt.md)。

## 安全边界

- 只允许单条 `SELECT`；表名白名单；禁用 `read_csv/read_parquet/attach/install/copy/pragma` 等函数；顶层结果分支（含 UNION 各分支）必须带 `LIMIT`；解析失败即拒绝（fail closed）。CTE/中间子查询作为计算层保留，由只读沙箱、超时和行数预算约束。
- 会话以**只读**方式打开模板库，并关闭 DuckDB 外部文件访问：`FROM 'x.csv'` 与 `ATTACH` 都会被引擎拒绝。
- 上传文件仅存本地 `data/uploads/`（或 TOS），单文件限制 50MB / 200 万行；多文件项目最多 5 个文件、总计 100MB、最多 2 个单列一跳关联；每轮 SQL 均写审计。
- 多表项目只暴露只读 VIEW `upload`；基础表不进入 SQL guard 的表白名单，右侧关联键必须唯一且非空。
- 洞察中的数字做**接地校验**：无法回溯到结果集的断言会被移除，而不是照发。
- 前端不持有任何 API Key；Next 只做同源代理。

## 已知限制

- **真实时延**：DeepSeek 模式单轮 p50 ≈ 4.2s、p95 ≈ 9.2s（含首轮冷启动）；离线规则模式 0.1~0.2s。要压到 3s 内需洞察流式或缓存，列入 v1.5。
- **接地会移除部分断言**：模型偶尔写结果集之外的派生数字，系统会删掉该条并加提示（刻意取舍）。
- **生产鉴权**：生产使用邀请码换 HttpOnly Cookie，数据按 owner 隔离；本地 dev 默认无登录。多个团队成员共用一个邀请码时共享同一工作区。
- **示例只做人工审核后生效**：点赞只代表洞察准确，不能直接证明 QuerySpec 正确；示例库中的 `pending` 示例不会进入 Prompt。`DATA_EGRESS=strict` 时禁用示例注入。
- **自定义口径仅限上传数据集**：内置数据集只能加术语别名；上传数据集（包括多表项目生成的 VIEW 字段）支持 sum/avg/count 的受限加减乘除公式，不支持任意 SQL；关联变更会锁定术语、自定义口径、示例和看板卡片。
- **数据体检不调用模型**：只识别月度明显突变、高缺失字段、低基数维度头部集中度；不构成因果判断。
- **Benchmark 是小型工程回归集**：47 题、内置 + 上传/多表 fixture、结果集等价，含 3 条多轮 follow-up、funnel、负向记忆和 Value Linking 澄清 case，不是统计意义上的学术评测，也不与 Dataherald/WrenAI 直接比较。
- **多表 v1 的边界**：最多 5 个文件、主表 + 最多 2 个一跳关联、仅单列关联键、仅 one-to-one / many-to-one、`left`/`inner` join；不做复合键、多对多、自关联、多跳或自动启用关联。确认关联前不能创建会话；关联变更会关闭空闲会话并清空追问上下文，详见 [`docs/phase2-multi-table.md`](docs/phase2-multi-table.md)。
- **数据更新**：要求目标表列集合与类型族完全一致；不做自动 schema 迁移，不提供回滚 UI，只有更新历史与原子失败保护。当前只支持上传数据集，内置数据集不可原地更新。单表更新会保留初始 `uploads.object_key`，归档排除并清理被替换的 `raw.*` 源文件。
- **完整导出**：默认最多 100000 行 / 50MB，超过明确返回 413；导出不等于无限制下载，仍受 SQL guard 与只读沙箱约束。
- **分析原语**：留存/漏斗依赖明确的实体、时间字段；漏斗必须提供事件步骤，内置交易数据没有访问/加购事件，不虚构漏斗。`period_compare` 需要明确时间范围，v1 单指标、零或一个维度；某周期缺失维度按 0 显示，Pareto CR80 对象占比使用全量对象数。Planner 当前为 v13。离线 Mock 仅在标准表信号或可解析时间存在时优先选择 `period_compare`，趋势词优先；构造失败会回落普通查询。
- **TOS 上传目录**：数据源列表与管理上传数据对话框只读取数据库分页后的上传记录；本地缓存缺失时返回轻量占位卡，不在列表请求中扫描目录或逐个下载解压；进入会话或更新弹框时按需恢复。
- **环比对比**：`compare` 查询会同时算本期与等长的上一期；有维度时按“本期/上期”分组柱状，无维度时用两行表格，不做涨跌 KPI 卡。标准四列表请使用 `period_compare`。
- **会话缓存**：内存里最多 32 个会话、空闲 30 分钟自动关闭 DuckDB 句柄（`SESSION_MAX` / `SESSION_TTL_SECONDS` 可调）；同一会话同时只允许一个分析轮次。
- 一次只查一个数据源（跨源指标混用会被拒绝并提示拆开问）。
- 客户画像是快照数据，不能做「近 N 天复购」这类窗口口径，只能用累计购买次数近似（会显式标注）。
- 交易数据没有品类字段，商品维度只能用 `description` / `stock_code`。
- 上传数据集默认提供通用指标（行数、数值列求和/均值）；可在“业务术语与口径”中为上传数据（单表或多表 VIEW 暴露的字段）定义受限自定义口径，业务含义仍由 owner 确认。

## Git 分支

- `main`：主分支，当前开发在 `fix/correctness-audit` 上继续（已包含最新修复与删除数据集功能）
- `feature/mvp-v1`：早期 Vite 版本（含标签 `v1.0-mvp`，可回退）
- `feature/frontend-nextjs`：前端迁移到 Next.js 时的分支
- `.gitignore` 已覆盖 `.env`、`data/`、`screens/`、`node_modules/`、`.venv/`、`frontend/.next/`

## 数据来源与许可

- Online Retail II：Daqing Chen, 2012, UCI Machine Learning Repository #502，CC BY 4.0。
- Customer Personality Analysis：Kaggle 数据集（imakash3011），按其页面条款使用，仓库不分发。
