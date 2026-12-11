# 运营对话式自助 BI 助手

一句话：**打开页面就能用**的对话式分析工作台——点内置真实数据集或拖入 CSV，用日常话提问，几秒内拿到可核对的图表与洞察，并能固定到看板 / 导出简报。

- 无需任何数据库配置（DuckDB 嵌入式，会话级只读沙箱）
- 提问会被**编译成结构化 `QuerySpec`**，再由代码生成只读 SQL；模型不写 SQL
- 每张图都能展开 **SQL 与数据明细**，口径可逐行核对
- 多轮追问基于 spec 增量修改，图表即时刷新
- 内置可观测性面板：耗时 / Token / **自愈率**

## 快速开始

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock.txt   # 精确版本；或 requirements.txt

copy .env.example .env        # 在 .env 里填 DEEPSEEK_API_KEY；不填则进入离线规则模式
.venv\Scripts\python scripts/fetch_datasets.py     # 下载两个数据集到 data/raw
.venv\Scripts\python scripts/prepare_datasets.py   # 生成 parquet + DuckDB 模板 + manifest
.venv\Scripts\python -m uvicorn backend.app:app --port 8000
# 打开 http://127.0.0.1:8000
```

Windows 上也可以直接用脚本（自动优先 `.venv`，首次会顺带准备数据）：

```powershell
.\run.ps1              # 默认 8000 端口
```

前端开发（热更新，代理 /api 到 8000）：

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173
```

生产构建：`cd frontend && npm run build`（构建前自动跑 ESLint），之后 `uvicorn` 直接托管 `frontend/dist`。

## 文档

按《AI Agent 产品 Vibe Coding 通用技术栈手册 V2.1》补齐的过程产物都在 [`docs/`](docs/)：

| 文件 | 内容 |
|---|---|
| [`docs/prd.md`](docs/prd.md) | 产品 PRD |
| [`docs/handbook-v2.1.md`](docs/handbook-v2.1.md) | 技术栈手册副本 |
| [`docs/adaptation-statement.md`](docs/adaptation-statement.md) | 技术适配声明（默认项 / 按需模块 / 偏离与恢复条件 / 底线检查） |
| [`docs/stage-01.md`](docs/stage-01.md) | 第 1 阶段技术开发文档（含可勾选验收清单） |
| [`docs/audit-2026-12-11.md`](docs/audit-2026-12-11.md) | 手册符合性审计报告与整改记录 |
| [`docs/smoke-real-2026-12-11.json`](docs/smoke-real-2026-12-11.json) | 真实模型冒烟原始记录（S1–S6，不含密钥） |
| [`docs/architecture.md`](docs/architecture.md) | 架构方案 v0.5 |

## 内置数据集

| 数据集 | 规模 | 粒度 | 用途 |
|---|---|---|---|
| **客户画像与活动响应**（Customer Personality Analysis） | 2,240 行 × 36 列 | 一行一个客户（快照） | 客群画像、活动响应、品类消费、流失风险 |
| **电商交易流水**（Online Retail II, UCI #502） | 1,033,036 行 × 13 列 | 一行一条订单明细 | GMV 趋势、商品/国家结构、复购、RFM 分层、退货率 |

数据均不提交进仓库：`fetch_datasets.py` 负责获取，`prepare_datasets.py` 做规范化与派生列。

**已内置的口径护栏（结构性保证，不靠提示词自觉）**

- 客户画像：涉及收入的指标强制 `income IS NOT NULL`；异常出生年份（1893/1899/1900）的 age 置空；常量列 `z_*` 在概览中隐藏。
- 交易流水：金额类指标强制排除取消单（`invoice_no` 以 `C` 开头）与退货行（`quantity < 0`）及非商品行（`POST`/`BANK CHARGES`/`gift_*` 等）；客群类指标强制排除无 `customer_id` 的游客订单。
- **时间锚点**：交易数据止于 2011-12-09，「近 12 个月」一律解析为 2010-12 ~ 2011-12-09，不使用当前日期。
- RFM 视图（`customer_rfm` / `customer_segments`）用 `NTILE(5)` 纯 SQL 实现，不引入聚类模型。

## 架构

```
React (Vite + ECharts)  ──SSE──▶  FastAPI
                                    ├─ agent/  计划 → 编译 → 执行 → 校验 → 呈现
                                    ├─ compile/  QuerySpec → 只读 SQL（代码生成）
                                    ├─ sandbox/  只读 DuckDB（外部文件访问关闭）
                                    ├─ knowledge/ 数据集语义层与指标口径（YAML）
                                    └─ SQLite   会话 / 看板 / 审计 / turn_stage
```

一次提问的正常路径只调用模型 **2 次**（生成 QuerySpec、写洞察），失败才追加修复调用；四个进度阶段由真实事件驱动。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 模型模式 + 数据集就绪状态 |
| GET | `/api/datasets` | 数据集卡片、字段概览、指标口径、推荐问题 |
| POST | `/api/uploads` | 上传 CSV/TSV/XLSX，返回 upload_id 与通用数据集元信息 |
| POST | `/api/sessions` | 按 dataset_id 开会话 |
| POST | `/api/chat/stream` | SSE：stage / chart / insight / notice / error / done |
| GET | `/api/turns/{id}` | 单轮详情（SQL、结果、洞察） |
| POST | `/api/turns/{id}/feedback` | 👍/👎 反馈 |
| POST/GET/DELETE | `/api/boards` | 看板卡片（固定、列表、删除） |
| POST | `/api/boards/{id}/refresh` | 按最新口径重算 |
| GET | `/api/boards/{id}/export.md` | 导出 Markdown 简报 |
| GET | `/api/monitor/summary?days=7` | 耗时 / Token / 自愈率 / 错误分布 |

所有接口都声明了响应模型（`backend/schemas.py`）与错误响应，OpenAPI 在 `/docs` 可查。

## 离线规则模式

没有 `DEEPSEEK_API_KEY` 时自动进入 `mock` 模式：推荐问题、固定问法与常见自由提问仍可跑通（规则引擎把问题映射到 QuerySpec），页面顶部会明确标注「离线规则模式」。若 Key 存在但客户端初始化失败（例如凭证格式错误），服务不会崩溃，而是回退到离线模式并在 `/api/health` 的 `llm.fallback_reason` 说明原因。配置正确 Key 后自动切换到 DeepSeek，无需改代码。

## 测试

```bash
python -m pytest tests -q          # 后端 28 项：编译/守卫/锚点/契约/恢复/上传/HTTP/模型请求形状
cd frontend && npm run lint        # ESLint + TypeScript
cd frontend && npm test            # 前端：ChartSpec → ECharts option 映射
cd frontend && npm run verify      # lint + test + build 一次跑完
```

浏览器端快速走查（需要本机 Chrome，仅开发用）：

```bash
cd frontend && npm run e2e         # 首页 → 数据集 → 趋势 → KPI → 多轮 → SQL → 看板 → 监控 → 上传
cd frontend && npm run responsive  # 390 / 768 / 1440 三档截图 + 横向溢出检查
```

重启恢复验证（手册「重要状态可恢复」）：

```bash
python scripts/verify_recovery.py before   # 建会话 + 跑一轮 + 造一个 running 轮次
# 重启 uvicorn
python scripts/verify_recovery.py after    # 会话可续、running 变 interrupted、错误信封
```

`data/samples/渠道日报_样例.csv` 是一份可直接拖入体验上传路径的样例数据。

## 运行契约

- **统一错误结构**：所有非 2xx 响应为 `{"error":{"code","message","details"}}`（含 422 参数校验）；堆栈只进服务端日志。
- **SSE 事件**：`stage* → chart → insight →（notice 可选）→ done | error`，二者必居其一；`error` 使用同一错误结构。
- **会话可恢复**：会话与上一版 `QuerySpec` 落 SQLite，服务重启后同一 `session_id` 仍可继续追问；重启时遗留的 `running` 轮次会被标记为 `interrupted`。
- **状态受控**：`turns.status ∈ {running, ok, error, empty, interrupted}`，写库时校验。

## 界面

| 截图 | 说明 |
|---|---|
| `screens/01-home.png` | 数据集选择与上传 |
| `screens/03-trend.png` | GMV 月度趋势（1,033,036 行，12 个月） |
| `screens/04-kpi.png` | 指标卡 + 末月不完整口径提醒 |
| `screens/05-multiturn.png` | 多轮下钻（「只看近三个月有复购的用户」） |
| `screens/06-sql.png` | SQL 与明细抽屉 |
| `screens/07-board.png` | 固定看板 |
| `screens/08-monitor.png` | 耗时 / Token / 自愈率 |
| `screens/09-upload.png` | 上传 CSV 后的字段概览与推荐问题 |

## 安全边界

- 只允许单条 `SELECT`；表名白名单；禁用 `read_csv/read_parquet/attach/install/copy/pragma` 等函数；必须带 `LIMIT`；解析失败即拒绝（fail closed）。
- 会话以**只读**方式打开模板库，并关闭 DuckDB 外部文件访问：`FROM 'x.csv'` 与 `ATTACH` 都会被引擎拒绝。
- 上传文件仅存本地 `data/uploads/`，限制 50MB / 200 万行；每轮 SQL 均写审计。
- 洞察中的数字会做**接地校验**：无法回溯到结果集的断言会被移除，而不是照发。

## 已知限制

- **真实时延**：DeepSeek 模式下单轮 p50 ≈ 4.2s、p95 ≈ 9.2s（7 轮样本，含首轮冷启动；两次模型调用）；离线规则模式 0.1~0.2s。要压到 3s 内需做洞察流式或缓存，列入 v1.5。
- **接地会移除模型的部分断言**：模型偶尔写结果集之外的派生数字，系统会删掉该条并加统一提示，这是刻意的取舍（不给无法回溯的数字）。
- **Git 暂未初始化**：按你的要求暂缓提交；`.gitignore` 已覆盖 `.env`、`data/`、`screens/`、`node_modules/`、`.venv/`。
- 一次只查一个数据源（跨源指标混用会被拒绝并提示拆开问）。
- 客户画像是快照数据，不能做「近 N 天复购」这类窗口口径，只能用累计购买次数近似（会显式标注）。
- 交易数据没有品类字段，商品维度只能用 `description` / `stock_code`。
- 上传数据集只提供通用指标（行数、数值列求和/均值），业务口径需自行确认。

## 数据来源与许可

- Online Retail II：Daqing Chen, 2012, UCI Machine Learning Repository #502，CC BY 4.0。
- Customer Personality Analysis：Kaggle 数据集（imakash3011），按其页面条款使用，仓库不分发。
