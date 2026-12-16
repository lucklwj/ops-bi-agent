# 运行与数据加固（2026-12-16）

本阶段处理增长型性能问题、测试隔离、后台任务竞争、更新失败残留以及启动安全。

## 数据与列表

- `GET /api/datasets` 只读取数据库索引：`uploads` 列表支持 `upload_limit` / `upload_offset`，
  响应新增 `uploads_total`、`uploads_offset`、`uploads_limit`、`uploads_has_more`。
- 首页不再遍历 `data/uploads/`；本地历史目录通过
  `scripts/reconcile_uploads.py --apply` 一次性补登记。
- 失败的数据更新会清理 `_updates/{update_id}` staging，归档 zip 不包含 `_updates/`。
- `scripts/maintenance.py` 默认 dry-run，可清理过期导出临时目录、旧迁移备份；
  `--test-artifacts` 和 `--orphan-uploads` 需要显式启用，不自动删除业务数据。
- 导出临时目录集中到 `data/tmp/exports/`，并对中断下载留下的旧目录做 TTL 清理。

## 测试隔离

- `tests/conftest.py` 在导入后端前把 `DATA_DIR` 指向临时目录，只复制 `data/prepared`，
  测试不再向仓库 `data/` 写上传目录、测试库或迁移备份。
- 后台 upload/project/update、report、inspection 任务都有 in-flight 计数；每个用例结束后
  等待任务清空并重置 API 缓存、限流桶、dataset lock 和 inspection 状态。
- 新增强制单测超时（`pytest-timeout`）与 `pytest.ini`；超时会输出线程栈。

## 并发与崩溃恢复

- upload / project / dataset-update 的 `pending → processing` 使用条件更新 CAS；竞争失败的
  请求得到 409，只提交一个后台任务。
- `Store.transaction()` 将多步数据库写合并为一个事务；`increment_data_version` 改为原子
  `UPDATE ... RETURNING`。
- 数据更新在替换文件前写恢复清单并备份旧文件；启动时 `recover_dataset_updates()` 回滚
  未完成的替换。SQLite 和文件系统无法组成单一事务，因此采用恢复协议而不是虚假的跨存储原子性。

## 安全与模型

- `run.sh` 默认只监听 `127.0.0.1`；非 loopback 地址必须显式启用 `AUTH_REQUIRED=true` 或
  `ENV=prod`。`--forwarded-allow-ips` 默认只信任 loopback，禁止默认 `*`。
- DeepSeek 启动时用短超时鉴权探活；401/403 回退 Mock 并在 health 中说明降级原因。运行中
  鉴权失败由 `ResilientLLM` 对当前调用兜底。
- 报告图片 presign 创建 draft；创建报告必须携带 `image_draft_id`，key 必须精确等于
  `report-images/{owner}/{draft_id}/{card_id}.png`，不能引用同 owner 的其他对象。

## 语义与契约

- 数据更新同时清除 `last_spec` 和 `analysis_context`；缓存会话按 `data_version` 失效并重建
  DuckDB 句柄。
- 编译层的表别名和 cohort/RFM/category 角色移至数据集 schema 元数据。
- `QuerySpec` 对未知 op/intent/sort/chart 抛出校验错误，不再静默回落。
- SQLGuard 要求顶层结果分支（含 UNION 各分支）带 LIMIT；CTE/中间子查询不强制 LIMIT，
  继续受只读沙箱、超时和行数预算保护；新增 `exp.Pragma` 拒绝。
- 旧 prompt 移入 `backend/prompts/archive/`，README 移除不存在的 `screens/` 链接。
- 前端依赖固定到 lock 版本，lint 使用 `--max-warnings=0`。

## 运维顺序

1. 启动时迁移 schema v13 并运行更新恢复。
2. 执行 `python scripts/reconcile_uploads.py` 查看待补登记数量，再加 `--apply`。
3. 执行 `python scripts/maintenance.py` dry-run，审阅后再决定是否 `--apply`。
4. 本地无效 DeepSeek key 应替换或设置 `LLM_PROVIDER=mock`；`.env` 不提交。
