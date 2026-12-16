# 火山引擎 veFaaS 上线指南

> 对应《AI Agent 产品上线部署手册 V1.1》默认路线：veFaaS + API Gateway + TOS + SQLite（/tmp）+ 预留实例 + 定期备份。

## 1. 上线前必须知道的三件事

1. **veFaaS 只有 `/tmp` 可写**：数据库、上传、报告、DuckDB 都必须落到 `/tmp`；代码目录只读。
2. **API Gateway 全局请求体上限约 10MB**：本项目 50MB CSV 和报告图片走 **TOS 预签名直传**，API 只收小 JSON。
3. **正式上线必须登录并按用户隔离**：本项目使用邀请码换短期 Cookie，session/board/report/upload 均带 owner。

## 2. 代码改造清单

- 生产路径：`ENV`、`DATA_DIR`、`DATABASE_URL`；`/tmp` 启动校验。
- 启动恢复：数据库和内置数据集从 TOS 恢复；`scripts/publish_assets.py` 上传数据包。
- 数据持久化：SQLite 定期快照上传 TOS；启动自动恢复最新备份。
- 文件：上传数据集、报告 HTML、报告图表图片存 TOS。
- 认证：`POST /api/auth/login` 邀请码换 HttpOnly Cookie；所有 `/api`（health/login/logout 除外）需登录。
- 数据隔离：`sessions/boards/reports/uploads` 带 owner；跨用户资源返回 404。
- 大文件：CSV `presign -> TOS PUT -> complete(202) -> 轮询`；报告图片预签名直传后只提交 `image_keys`。
- 可观测：`X-Trace-ID`、JSON 日志、可选 Sentry。
- 打包：`.vefaasignore` 排除 `.env`、`.venv`、`data/`、`frontend/`、测试和文档。
- 依赖：`boto3==1.35.0` / `botocore==1.35.0` 固定；1.36+ 的 checksum 默认变化未验证，禁止自动升级。
- 入口：生产让 API 网关按 `/api/*` 直达后端、`/*` 到前端；前端关闭 Next rewrites，避免 SSE 双跳。

## 3. 你需要准备

| 项 | 说明 |
|---|---|
| 火山账号 | 个人实名即可走默认轻量方案；RDS PostgreSQL 需企业实名，本期不用 |
| AccessKey | AK/SK 只放在本地安全环境/CLI，不进仓库、不进聊天记录 |
| 权限 | veFaaS、TOS、API 网关、日志 TLS、VPC、镜像 CR 的 FullAccess |
| API 网关 | Serverless 网关，公网，与函数同地域（默认华北2 北京） |
| TOS 桶 | 桶名小写字母/数字/连字符；建议地域 `cn-beijing` |
| 模型 Key | `DEEPSEEK_API_KEY`，或火山方舟 OpenAI 兼容地址 + 模型名 |
| 邀请码 | 由你确定或由 AI 生成后线下分发 |
| 费用确认 | veFaaS 预留实例、API Gateway、TOS、模型调用；创建前确认 |

## 4. 创建 TOS 桶和配置

1. 控制台创建 TOS 桶，记录桶名、地域。
2. 配置 CORS（允许前端网关域名）：
   - 允许方法：`PUT`、`GET`、`HEAD`;
   - 允许 Header：`Content-Type`;
   - 允许来源：前端访问地址（或先 `*` 收紧）。
3. 配置生命周期：
   - `ops-bi/db/db-*` 建议保留 30 天；
   - `ops-bi/reports/*` 建议保留 7 天；
   - `ops-bi/report-images/*` 建议保留 1 天；
   - `ops-bi/uploads/*` 按业务保留策略。
4. TOS 的 S3 兼容 endpoint 为 `https://tos-s3-cn-beijing.volces.com`。

## 5. 上传内置数据集

在本地项目根目录，使用 TOS 环境变量执行：

```powershell
$env:STORAGE_PROVIDER='s3'
$env:S3_ENDPOINT='https://tos-s3-cn-beijing.volces.com'
$env:S3_REGION='cn-beijing'
$env:S3_BUCKET='<bucket>'
$env:S3_ACCESS_KEY='<AK>'
$env:S3_SECRET_KEY='<SK>'
$env:S3_PREFIX='ops-bi'
.\.venv\Scripts\python.exe scripts\publish_assets.py
```

输出 `sha256=...`；把 key 和 sha 填入线上环境变量。

## 6. 配置线上环境变量

必须发布前配置：

```text
ENV=prod
HOST=0.0.0.0
DATA_DIR=/tmp/ops-bi
DATABASE_URL=sqlite:////tmp/ops-bi/app.sqlite3
AUTH_SECRET=<32+ 随机字符>
INVITE_CODES=<CODE1,CODE2>
AUTH_COOKIE_SECURE=true
ALLOWED_ORIGINS=https://<前端网关域名>
FRONTEND_URL=https://<前端网关域名>

STORAGE_PROVIDER=s3
S3_ENDPOINT=https://tos-s3-cn-beijing.volces.com
S3_REGION=cn-beijing
S3_BUCKET=<bucket>
S3_ACCESS_KEY=<AK>
S3_SECRET_KEY=<SK>
S3_PREFIX=ops-bi
BACKUP_INTERVAL_SECONDS=300
DB_BACKUP_KEY=db/latest.sqlite3
DATA_BUNDLE_KEY=bootstrap/prepared-data-20261216.tar.gz
DATA_BUNDLE_SHA256=<publish_assets.py 输出>

DEEPSEEK_API_KEY=<model key>
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
DATA_EGRESS=strict
# Optional P1 switches (defaults shown):
FEWSHOT_ENABLED=true
FEWSHOT_MAX_EXAMPLES=2
CLARIFY_ENABLED=true
INSPECTION_ENABLED=true
# Optional P2 project limits (defaults shown):
MAX_UPLOAD_FILES=5
MAX_UPLOAD_PROJECT_MB=100
MAX_PROJECT_JOINS=2
PROJECT_VIEW_TIMEOUT_SECONDS=30
SENTRY_DSN=<可选>
LOG_JSON=true
```

当前代码使用 schema v14，包含会话置顶/删除、数据更新、项目上传和 planner notes 等
结构。旧库启动时会在同目录写 `.pre-v14.bak`，然后执行加法迁移；本次生产从 v7 升级
到 v14 前必须先在数据库副本上做迁移试跑，并保留 TOS 备份供回滚。
数据库快照由现有 TOS 备份自动覆盖；升级 `DATA_BUNDLE_KEY` 时必须同步更新
`DATA_BUNDLE_SHA256`。本次发布使用新的不可变数据包 key，旧的
`prepared-data-v1.tar.gz` 保留用于回滚。

导出接口默认上限：`MAX_EXPORT_ROWS=100000`、`MAX_EXPORT_BYTES=50000000`、
`EXPORT_TIMEOUT_SECONDS=60`。数据更新与看板刷新使用同一 dataset 锁；上线前请在
环境变量中显式配置这些上限和 `PROJECT_VIEW_TIMEOUT_SECONDS`。

多文件项目在 TOS 模式下会为每个文件生成独立预签名地址，上传完成后项目归档仍为
`uploads/{owner}/{project_id}.zip`；API Gateway 只接收小 JSON，不接收文件本体。
请确认函数环境已配置 `MAX_UPLOAD_PROJECT_MB`、`MAX_EXPORT_*` 等限制，并在重启后
保留迁移备份与数据库快照，以便回滚。

`DATA_EGRESS=strict` 时不会注入历史示例；生产如需启用示例飞轮，使用
`DATA_EGRESS=relaxed` 并确保业务允许将必要查询上下文发送给模型。

生成 `AUTH_SECRET`：

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```

不要使用 `.env` 文件上传到 veFaaS；用 `vefaas env set` 或控制台 Secret。

## 7. 部署后端

```bash
npm i -g @volcengine/vefaas-cli
vefaas --version
vefaas skills update
vefaas login --accessKey <AK> --secretKey <SK>
vefaas login --check
vefaas doctor
```

从项目根目录更新现有后端函数：

```bash
vefaas inspect
vefaas fn list --region cn-beijing
vefaas deploy \
  --func ops-bi-backend \
  --region cn-beijing \
  --command "./run.sh" \
  --port 8000 \
  --yes
```

当前生产使用独立函数，不要使用 `--newApp`；否则会创建一套新的应用和网关资源。
`run.sh` 通过 `HOST` 环境变量绑定地址；平台环境必须设置 `HOST=0.0.0.0`。
`--forwarded-allow-ips` 的默认值是 loopback，不能改成 `*`；需要真实客户端 IP 时
配置 API Gateway 的可信 CIDR 到 `FORWARDED_ALLOW_IPS`。

首次部署或函数不存在时再按当前 CLI 的 `vefaas fn create` / `vefaas deploy --newApp`
创建；创建前确认不会与现有 `ops-bi-backend` 冲突。

首次不要带 `--minInstance`；部署成功后：

```bash
vefaas fn scale --id <function-id> --min 1
```

用 `vefaas domains` 拿到后端 HTTPS 地址，并先验证：

```bash
curl https://<backend-gateway>/api/health
```

## 8. 部署前端

前端 `next.config.ts` 已 `output: "standalone"`；`npm run build` 会执行 `prepare-standalone.mjs` 复制静态资源。

**推荐：同一网关按路径分流**

- `/api/*` → 后端 veFaaS（**保留 `/api` 前缀**，后端路由本身是 `/api`）；
- `/*` → 前端 veFaaS。

这种模式浏览器 `/api` 直达后端，不经过 Next.js Node 代理，SSE 更稳。构建时设置：

```bash
cd frontend
NEXT_DISABLE_REWRITES=1 vefaas deploy \
  --func ops-bi-frontend \
  --region cn-beijing \
  --buildCommand "npm run build" \
  --outputPath ".next/standalone" \
  --command "sh ./run.sh" \
  --port 3000 \
  --yes
```

Windows PowerShell 下不要写 Unix 环境变量前缀，先设置 `$env:NEXT_DISABLE_REWRITES='1'`，
再运行 `vefaas deploy ... --buildCommand "npm run build"`；CLI 会在本地执行构建。
`prepare-standalone.mjs` 会把 `frontend/run.sh` 复制到输出目录。当前生产网关已经按
`/api` 路径分流，更新已有 `ops-bi-frontend` 函数时不要使用 `--newApp`。

**SSE 重要配置：** API Gateway `/api` 路由的 `AdvancedSetting.TimeoutSetting.Enable`
必须保持关闭。启用路由级超时（即使设为 300 秒）会让流式响应只返回第一个事件后被取消，
前端表现为“上次分析被中断”。执行时长由后端函数的 `RequestTimeout` 控制；本次生产
路由保持 `Enable=false`，并已在真实网关验证 SSE 完整流转。

**备选：Next rewrites 代理**

如果网关不能按路径分流，必须把 `BACKEND_URL` 配在 **veFaaS 平台构建环境**（不是只写在本地 CLI 命令前），并设置 `REQUIRE_BACKEND_URL=1`，构建会在缺失时直接失败，避免把 localhost 固化进产物：

```bash
cd frontend
vefaas deploy \
  --func ops-bi-frontend \
  --region cn-beijing \
  --buildCommand "BACKEND_URL=https://<backend-gateway> REQUIRE_BACKEND_URL=1 npm run build" \
  --outputPath ".next/standalone" \
  --command "sh ./run.sh" \
  --port 3000 \
  --yes
```

这条路径是 浏览器 → 前端网关 → Next rewrites → 后端网关 → FastAPI，SSE 多一跳，必须在云端实测；一旦发现缓冲/超时，改用上面的路径分流或 ECS/容器。

`BACKEND_URL` 必须在 build 时注入，部署后再 `vefaas env set` 不会改已固化的 rewrites。前端网关地址作为正式入口。

## 9. 上线验收

1. 打开前端 HTTPS 地址，未登录应跳 `/login`；真实提问能完整显示分析过程、图表和洞察，不能只收到首个 SSE 事件就中断。
2. 错误邀请码 401；同一 IP/邀请码连续失败会返回 429；正确邀请码登录后进入工作台。
3. 用户 A 登录，用户 B 不能读取 A 的 session/board/report/upload（返回 404）。
4. 上传 >10MB CSV：走 TOS 直传，前端轮询直到数据集就绪；实例重启时 processing 任务会转 error，前端提示重新上传。
5. 看板按数据集筛选、两列布局正常；会话置顶、取消置顶、删除接口（PATCH/DELETE）可用。
6. 看板选择最多 20 张卡片生成报告：图片直传 TOS，验证合并报告和按数据集分别导出，报告生成后自动下载。
7. 强制实例重启：数据库从备份恢复，历史会话/看板还在；上传数据集和报告能从 TOS 恢复。
8. 查看 TOS 最新数据库备份，确认 schema_version 为 v14；本次生产升级应从 v7 迁移。
9. TOS 中能看到：
   - `ops-bi/bootstrap/prepared-data-20261216.tar.gz`
   - `ops-bi/db/latest.sqlite3`
   - `ops-bi/uploads/...zip`
   - `ops-bi/reports/...html`
10. 日志有 trace_id；500 不返回堆栈；Sentry 能收错误。
11. 打包检查：`.env`、`.venv/`、`data/` 不在部署包。
12. API Gateway 的 `/api` 路由方法包含 PATCH；否则会话置顶/删除会返回 405。

## 10. 更新与回滚

1. 发布前确认并记录当前后端、前端函数 revision，保留 TOS `db/latest.sqlite3` 和版本化备份。
2. 先在数据库副本上执行 v7 → v14 迁移试跑，确认会话、turn、看板、上传和报告数量不变。
3. 更新 TOS 数据包后，只同步修改 `DATA_BUNDLE_KEY` / `DATA_BUNDLE_SHA256`；不要轮换认证密钥。
4. 先部署 `ops-bi-backend`，确认 `/api/health`、迁移日志和旧数据；再部署 `ops-bi-frontend`。
5. 若后端启动失败：回滚函数 revision；若数据库已迁移且旧版本不兼容，恢复发布前 SQLite 备份。
6. 若前端构建或路由异常：回滚前端函数 revision，并确认 API Gateway 仍按 `/api` 分流。

## 11. 已知边界

- 单实例 SQLite，不做多实例共享写；预留实例固定 1 个，后续升级 RDS PostgreSQL。
- SSE 和后台报告线程需要在 veFaaS 上实测；若网关缓冲 SSE 或实例冻结后台线程，后端改 ECS/容器部署，业务代码不变。
- 报告是 HTML，PDF 用浏览器打印；表格/KPI 用 HTML 而非截图。
- 单用户/小团队用邀请码工作区；同一邀请码共享数据，轮换邀请码等于换 owner。
- 不包含自有域名备案、企业 SSO、多地域、自动扩缩容。
