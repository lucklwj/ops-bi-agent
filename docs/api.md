# API 一览

所有接口以 `/api` 为前缀；本地默认 `http://127.0.0.1:8000`，前端同源代理 `http://127.0.0.1:3000/api`。
所有 JSON 接口都声明了响应模型（`backend/schemas.py`）与错误响应；HTML 下载接口声明 `text/html` 与统一错误结构。本地 `GET /docs` 可查看 OpenAPI。

## 健康检查与登录

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 + 模型模式 + 数据集就绪状态 |
| POST | `/api/auth/login` | 邀请码换短期 HttpOnly Cookie；生产 `/api/*` 需登录 |
| POST | `/api/auth/logout` | 清除登录 Cookie |
| GET | `/api/auth/me` | 当前用户 |

## 数据集、上传与更新

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/datasets?upload_limit=24&upload_offset=0` | 内置数据集 + 当前 owner 按页返回的上传卡片、字段概览、指标口径、推荐问题 |
| DELETE | `/api/datasets/{dataset_id}` | 删除上传数据集及其源文件、关联会话、看板卡片、术语、自定义口径与更新记录（内置数据集 403） |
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

## 分析、看板与导出

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/sessions` | 按 dataset_id 开会话 |
| GET | `/api/sessions/{id}` | 会话详情（数据集 + 模型模式） |
| GET | `/api/sessions/{id}/turns` | 轮次摘要列表（刷新恢复用） |
| POST | `/api/chat/stream` | SSE：stage / chart / insight / notice / error / done |
| GET | `/api/turns/{id}` | 单轮详情（SQL、结果、洞察） |
| POST | `/api/turns/{id}/feedback` | 👍/👎 反馈；点赞会生成待审核示例候选 |
| GET | `/api/turns/{turn_id}/export?format=csv\|xlsx` | 导出完整 turn 结果 |
| POST/GET/DELETE | `/api/boards` | 看板卡片（固定、列表、删除） |
| POST | `/api/boards/{id}/refresh` | 按最新口径重算 |
| POST | `/api/boards/refresh-all` | 刷新选定/全部看板卡片 |
| GET | `/api/boards/{card_id}/export?format=csv\|xlsx` | 导出完整看板卡片结果 |
| POST | `/api/boards/{id}/export` | 导出单卡片 HTML 简报（可选 PNG 截图） |
| GET | `/api/boards/{id}/export.md` | 兼容旧 Markdown 简报 |
| POST | `/api/boards/reports` | 创建综合报告任务（202，返回 report_id/status） |
| GET | `/api/boards/reports/{id}` | 查询报告任务状态、下载地址、Token/耗时 |
| POST | `/api/boards/reports/{id}/cancel` | 取消排队/生成中的报告 |
| GET | `/api/boards/reports/{id}/download` | 下载完成的 HTML 综合报告 |
| POST | `/api/boards/reports/images/presign` | 报告图表图片 TOS 直传 |
| GET | `/api/monitor/summary?days=7` | 耗时 / Token / 自愈率 / 错误分布 |

## 语义、示例与体检

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST/DELETE | `/api/datasets/{id}/semantics`、`/terms`、`/custom-metrics` | owner 业务术语和受限自定义口径 |
| GET/POST | `/api/examples`、`/api/examples/{id}/approve\|reject` | 审核 Planner 示例（owner + dataset 隔离） |
| GET/POST | `/api/datasets/{id}/inspection`、`/refresh` | 确定性数据体检（无模型调用） |
