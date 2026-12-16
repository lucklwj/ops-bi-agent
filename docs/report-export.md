# 导出简报与综合报告：实现与手册审计

> 2026-12-13　对应《AI Agent 产品 Vibe Coding 通用技术栈手册 V2.1》与《通用前端技术栈手册 V1.0》

## 1. 功能

### 1.1 单卡片简报
- 工作台：ECharts 画布 → PNG → `buildBriefHtml` 自包含 HTML（图片内嵌 base64）；
- 看板：客户端截图 → `POST /api/boards/{card_id}/export` → 服务端校验 PNG、生成同风格 HTML；
- 表格/KPI 不使用截图，直接用 HTML 表格/指标卡；图表截图失败时显示“图表截图未生成，请查看数据明细”，不再静默缺图。

### 1.2 看板综合报告
- 看板提供数据集筛选标签，卡片头显示所属数据集；卡片始终按两列排列，避免分组区块在奇数卡片时留下空位；选择写入 URL `?cards=`，刷新可恢复；
- 报告弹窗支持两种模式：合并报告（按数据集分章节）和按数据集分别导出（每个数据集一份报告，逐个下载）；
- 弹窗可勾选数据集范围；合并报告中的章节按数据集分组，组内保持勾选顺序；
- 单份报告最多选择 20 张卡片；按数据集导出时，每份报告只包含该数据集已选卡片；
- 提交时按顺序抓取 PNG（缩放到最大 1200px 宽），`client_request_id` 幂等；
- 后端创建持久化报告任务（`reports` 表），线程池生成：AI 综合撰写 → 数字接地 → HTML 渲染 → 落盘；
- 前端轮询状态（queued/running/ok/error/cancelled/interrupted），完成后自动下载，也可在弹窗内重新下载；
- 报告含封面、章节、数据集分组标题、图注、数据表、口径预警、建议、SQL 附录，支持浏览器打印 PDF；
- 看板顶部不再保留独立的“生成综合报告”入口；“刷新并配置本周周报”会刷新所选看板并打开“配置本周周报”弹窗，用户选择数据集和导出方式后点击“生成综合报告”即可生成。

## 2. 手册审计与修复

| 问题 | 处理 |
|---|---|
| 同步报告请求最长 90s，无任务 ID/恢复/取消（后端 §9.1 `[A]`/`[C]`） | 改为持久化任务：`POST /api/boards/reports` → 202；`GET` 轮询；`cancel`；`download`；重启标记 interrupted |
| LLM 调用散落在 API 路由（后端 §9.3 `[B]`） | 收到 `backend/report_service.py`；路由只做校验/提交/查询 |
| `DATA_EGRESS=strict` 仍发送 insight 数值 | strict 直接本地 Mock 合成，不调用远端；`report_payload` 同步清空 facts/headline |
| 无服务端幂等/并发/请求体上限（后端 §9.4 `[A]`、前端 §18.4） | `client_request_id` 唯一索引；线程池 2；每 owner 6 次/分钟；图片单张/总量/尺寸上限 |
| 无 token/耗时/错误记录（后端 §9.3 `[A]`） | `reports` 表记录 model/tokens/latency/error，审计事件 `report_queued/report_ok/report_error` |
| 前端只有 `reporting` 布尔（前端 §9） | queued/running/ok/error/cancelled 状态、轮询、取消、重试/重新下载 |
| 图片截图失败静默丢弃（前端 §14.2） | 可见占位/内容表兜底；报告 warnings 统计缺失截图 |
| 选择可超过 20、刷新丢失（前端 §7.2/§12.2） | 选择上限 20；URL `?cards=` 恢复；服务端再次校验 |
| 报告 Prompt 无正反例；输出无归一化 | `report.v2` 加正例；`normalize_report_payload` 宽容解析；失败有限降级 |
| 两份 HTML 渲染器易漂移 | 保留服务端单卡片渲染作为权威；工作台客户端简报仅用于轻量预览，字段转义规则保持一致（后续可统一到服务端 turn 导出） |
| 文档仍写 Markdown | README/前端适配/阶段文档改为 HTML + 图片 + 报告任务；旧 `/export.md` 仅保留兼容 |
| `next-env.d.ts` dev 路径漂移 | 重新构建生成 `.next/types` 版本；不提交 dev 路径 |

## 3. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/boards/reports` | 创建报告任务，返回 202 + ReportJob |
| GET | `/api/boards/reports/{id}` | 状态、进度、下载地址、错误、token/耗时 |
| POST | `/api/boards/reports/{id}/cancel` | 取消 queued/running 任务 |
| GET | `/api/boards/reports/{id}/download` | 下载完成的 HTML；未完成 409 |
| POST | `/api/boards/{card_id}/export` | 单卡片 HTML（可选 PNG） |
| GET | `/api/boards/{card_id}/export.md` | 兼容旧 Markdown 接口 |

## 4. 边界

- 报告产物为 HTML，PDF 由浏览器打印；不引入服务端 PDF 库。
- 表格/KPI 卡片没有 ECharts 画布，报告用 HTML 呈现，不伪装成图片。
- 报告文件保留 7 天；服务重启后未完成任务标 interrupted，可重新生成。
- 本地单用户 MVP 未做登录；以幂等、并发、频率和请求体上限控制高成本操作。
- 截图只取 ECharts 画布，不含页面标题；报告标题/图注在 HTML 中单独渲染。

## 5. 验证

- 后端 122 项、前端 55 项、Playwright 7 条通过；
- 报告 E2E：工作台简报含 PNG；看板多选 → 生成 → 自动下载 HTML，含封面/章节/图注/图片；
- 真实 DeepSeek 报告已通过 E2E 冒烟；严格模式本地合成单测通过。
