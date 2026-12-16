# Prompt versions

当前运行时只加载本目录下的四个文件，版本由 `backend/prompt_loader.py` 的
`PROMPT_VERSIONS` 固定：

- `planner.v13.md`
- `insight.v8.md`
- `report.v3.md`
- `router.v1.md`

历史版本统一放在 `archive/`，只供审计和对比，不会被 `load_prompt()` 加载。
升级时新增一个版本文件、更新 `PROMPT_VERSIONS`，旧文件移动到 `archive/`；
不要修改已归档版本。
