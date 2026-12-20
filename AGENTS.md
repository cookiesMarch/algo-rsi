# Algo RSI

- 产品与架构见 [产品说明](PRODUCT.md) 和 [设计文档](DESIGN.md)。本地运行及离线回放见 [README](README.md)。
- 从最新 `main` 创建 `codex/<topic>` 功能分支。提交前核对仓库的 Git 身份，验证后再合并回 `main`。不合入旧仓库历史，不提交本地凭据、私有实验数据或临时工作记录。
- 在授权范围内使用本机计算。模型额度不足就停止，不跨池降级。客户数据、生产接入和托管任意代码不在原型范围内。
- 算法对比固定基线与预算，先冻结候选再做留出复评；记录失败和复跑所需证据，结论限于证据覆盖的范围。
- 验收先跑当前改动的最小检查，再在本仓工作树根目录运行 `sh scripts/check.sh`。脚本保留文档指引、开发配置及可选 `test/` 的 Node 检查，另运行 `uv lock --check`、`uv run --frozen pytest` 和 `uv run --frozen ruff check --no-cache`。
- Python 3.12 与环境、锁文件由 uv 管理。已登记项目、迁移对照与候选运行命令见[场景接口](docs/final-demo/adapter.md)。

## Agent skills

### Issue tracker

本仓使用 `.scratch/` 内的本地 Markdown 工单。见 [工单约定](docs/agents/issue-tracker.md)。

### Domain docs

本仓使用单一领域文档布局。见 [领域文档约定](docs/agents/domain.md)。
