# 前端改版：Wren 式视觉 + ChatGPT 式对话

## 目标

这次改版把界面从“数据集卡片墙 + 常驻数据集侧栏”调整为更适合持续分析的对话工作区：

- 参考 Wren 新版界面的留白、顶栏、浅色侧栏、网格背景、Geist 字体和低饱和语义色。
- 借鉴 ChatGPT 的对话组织：最近对话、对话线程、底部提问框、从历史回到上次问题。
- 保持本项目已有的分析能力、查询协议和测试可访问名称不变。

不复制 Wren 的品牌、图标或素材；只使用其布局和设计原则。

## 不改变的行为

- 查询、SQL 校验、权限、数据版本、更新、上传、多表项目、报告任务和模型路由。
- 直接点击数据集仍可创建空白会话。
- `输入分析问题`、`发送`、`停止等待`、`查看 SQL 与数据明细`、`固定到看板`、`导出简报`、`我的看板`、`打开数据集信息与推荐问题`、`管理上传数据`、`更新数据` 等既有可访问名称。
- 现有 Playwright 流程全部保留；新增首页直问、历史抽屉、置顶/删除流程。

## 视觉系统

### 字体

- 使用本地 `geist` 包提供的 `GeistSans` 和 `GeistMono`，不依赖运行时网络字体。
- 中文回退为 `PingFang SC` / `Microsoft YaHei`；SQL 使用 Geist Mono。
- 主要字号收敛到 11 / 12 / 13 / 14 / 16 / 20 / 32。
- 指标与表格数字使用等宽数字（`tabular-nums`）。

### 色彩与形状

`frontend/styles/globals.css` 集中定义：

| 角色 | 值 |
|---|---|
| 页面背景 | `#FCFCFB` |
| 表面 / 侧栏 | `#FFFFFF` / `#F8F8F7` |
| 主文字 / 次级文字 | `#18181B` / `#71717A` |
| 边线 | `#E7E7E5` |
| 主色 | `#2F6BFF` |
| 成功 / 警告 / 错误 | 绿 / 金 / 红，均以 token 表达 |

- 蓝色只用于操作、选中、链接和聚焦。
- 归因推测从紫色改为中性虚线块；只有 caveat 使用警告金色。
- 卡片以细边线为主，只有提问框、浮层和抽屉使用明显阴影。
- 控件圆角 10px，卡片 14px，提问框 20px，Dialog 16px。
- 图表色板集中到 `frontend/lib/charts/palette.ts`；导出简报 HTML 同步新字体与配色。

## 页面结构

### 顶栏

- 保留全局导航：分析工作台 / 我的看板 / 监控。
- 品牌标记从渐变改为深色 `BI` 标记加蓝色圆点。
- 模型状态和退出登录放在右侧；登录页不渲染壳层。
- 顶栏高度 56px，下面一条细边线，不再使用大面积彩色背景。

### 工作台侧栏

- 只在 `/workbench` 展示，桌面宽度 248px，可折叠并写入 `localStorage`。
- “新建分析”回到首页。
- “最近对话”按“置顶 / 今天 / 本周 / 更早”分组，当前会话高亮。
- 每条会话的三点菜单提供“置顶 / 取消置顶”和“删除”；删除前使用确认对话框，并显示最后活跃时间和短会话号。
- 侧栏显示绝对最后活跃时间（如 `12-15 23:49`），避免首问相同的多条会话被误认为同一条。
- 删除当前会话会回到 `/workbench`；运行中的会话拒绝删除。
- 移动端侧栏变为从左侧打开的抽屉；顶栏保留“打开最近对话”入口，底部主导航保持原样。

### 首页

- 中心欢迎语和提问框；提问框内选择数据源。
- 问题会按 Enter 发送、Shift+Enter 换行，提交后进入会话并自动发起一次分析。
- 一次性问题通过 `sessionStorage` 传递；会话加载后消费并立即删除，刷新不会重复提问。
- 首页不再重复展示中央“最近对话”；历史统一由左侧工作区和移动端抽屉承载。
- 数据源区只展示内置数据源；上传数据集通过“管理上传数据”对话框集中打开、更新，上传卡片仍保留。
- 图片/项目相关的待确认项目保留，但改为中性表面，不再抢提问区视觉重量。

### 会话页

- 去掉常驻的 320px 数据集侧栏。
- 顶部是轻量上下文条：数据集名称、行数、截至日期、数据集信息、切换。
- 数据集摘要、推荐问题、字段概览、数据体检和术语/示例/更新操作集中到“数据集与推荐问题”对话框。
- 用户问题使用浅灰气泡；助手回答直接排版，不再有最外层大卡片。
- 进度改为低干扰轨迹：完成项为绿色小勾，当前项小旋转标记，失败才使用红色。
- 提问框固定在底部，保留输入标签、发送/停止按钮和 Enter 行为。

## 会话历史与操作 API

### 历史列表

```http
GET /api/sessions?limit=30
```

返回当前 owner 的会话摘要：

```json
{
  "sessions": [
    {
      "session_id": "...",
      "title": "近 12 个月 GMV 月度趋势",
      "dataset_id": "online_retail_ii",
      "dataset_name": "电商交易流水",
      "kind": "builtin",
      "turn_count": 2,
      "created_at": "...",
      "last_activity_at": "...",
      "pinned_at": null
    }
  ]
}
```

- `title` 取第一轮问题；只返回至少有一轮提问的会话。
- 置顶会话排在未置顶会话之前，置顶组按 `pinned_at` 倒序，其余按最后活动时间倒序。
- `limit` 默认 30、最大 100，按 owner 隔离。
- 侧栏在新建会话、一轮分析结束、置顶或删除后通过页面事件刷新，不轮询。
- 历史列表刷新使用请求序号，旧请求的响应不能覆盖较新的删除/置顶结果；删除成功后还会先本地移除该行，避免删除的会话短暂回到列表。

### 置顶与删除

```http
PATCH /api/sessions/{session_id}
{"pinned": true}

DELETE /api/sessions/{session_id}
```

- 置顶写入 `pinned_at`，取消置顶清空；不改变 `last_activity_at` 或日期分组中的时间。
- 删除成功返回 `{"status": "deleted"}`；不存在或不属于当前 owner 返回 404。
- 当前会话有运行中的 turn 时返回 409 `SESSION_BUSY`。
- 删除会清理 `sessions`、`turns`、`turn_stage`。
- 看板卡片、报告、上传数据、示例/负向记忆和审计记录保留。
- 数据库 schema 升到 v14，新增 `sessions.pinned_at`；旧库会生成 pre-v14 备份。

## 代码位置

- 设计 token / 字体：`frontend/styles/globals.css`、`frontend/app/layout.tsx`
- 壳层与历史：`frontend/components/layout/app-shell.tsx`、`session-sidebar.tsx`、`session-drawer.tsx`
- 首页：`frontend/features/workbench/components/home-ask.tsx`、`dataset-picker.tsx`、`dataset-row.tsx`、`uploaded-datasets-dialog.tsx`
- 会话：`workbench-page.tsx`、`composer.tsx`、`chat-turn.tsx`、`stage-timeline.tsx`、`insight-block.tsx`
- 接口：`frontend/lib/sessions.ts`、`frontend/lib/api/client.ts`、`backend/store.py`、`backend/api.py`、`backend/schemas.py`
- 图表/导出：`frontend/lib/charts/palette.ts`、`option.ts`、`frontend/features/workbench/export.ts`

## 验证

- 前端：`npm run lint`、`npm run typecheck`、`npm test`、`npm run build`。
- 后端：`pytest tests -q`。
- 浏览器：`npm run e2e`，包括首页直问、刷新不重复、移动端历史抽屉、置顶/删除和上传管理对话框。
- 已人工截图检查 1440px 首页/会话页和 390px 首页；390px 无横向滚动。

## 本轮边界

- 不做深色模式、会话重命名或设置页；已支持会话置顶和删除。
- 不改模型、SQL、分析原语、报告任务和权限模型。
- 不改服务端生成的综合报告模板；只同步前端生成的简报 HTML。
