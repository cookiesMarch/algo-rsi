# 配送场景

Python 3.12，运行依赖仅标准库。在仓库根目录用 uv 执行。可将 `UV_PROJECT_ENVIRONMENT`、`UV_CACHE_DIR` 指向工作树外独立目录，并设置 `PYTHONDONTWRITEBYTECODE=1`。

```sh
uv run --frozen pytest -q tests/test_baseline.py
sh scripts/check.sh
```

## 迁移对照

仅在保留原始 `second - cost` 的基线运行下列验收。需要 Node.js 24。测试校验[历史归档](../../.scratch/final-demo/archive/README.md)摘要，在临时目录读取原版求解器和裁判，逐例比对实例、客户编号及顺序、整组原始路线、可行性、车次和距离。更改优先级后路线可以不同，日常回归不收集这份对照。

```sh
uv run --frozen pytest -qs tests/test_baseline/legacy_parity.py
```

## 实验接入

从 `vrptw.adapter` 导入以下接口。控制器选择已登记项目，不能接收浏览器传入的任意路径或源码。

- `project(root)` 读取干净提交，返回 `sha`、按相对路径索引的 `files`、测试路径 `tests`、`testCommand` 及 `target`。目标包含 `path`、`symbol`、`signature`、`source`、`sha256`、`inputs`、`caller`。候选应另用受限树生成器逐字节核准后才可执行。定位时核对已登记的 `solver.py` 摘要以锁定实际调用方。若升级求解器，须复核绑定并重新登记。源码、测试以及 `.python-version`、`uv.lock`、`pyproject.toml` 和 `scripts/check.sh` 有未提交变更时拒绝登记。
- `plan(GOAL)` 将“准时送完，先少用车，再少跑路”匹配到固定模板。返回硬约束、指标、预算、数据与裁判版本、开发种子和 10 个探针。未知目标或自检失败时 `valid` 为假，控制器禁止启动。`plan(GOAL, check_depot=False)` 只用于模拟缺陷，回仓 23、截止 22 的路线将被误收。真实评测始终检查回仓。
- `evaluate(DEV_SEEDS)` 生成 2026121901 至 2026121906 六个实例，每例 24 名客户、容量 30。求解种子为实例种子加 111，按无符号 32 位取模。初解按最早到期插入，随后 20 轮各移除 7 个相关客户。平局保留原顺序。没有次优车辆时跳过可改函数，优先回插。留出种子由实验层冻结后提供。
- `score(instance, routes)` 只按原始客户序列重算。路线不含仓库编号 0，出仓与回仓均计距离。无效成绩的车次与距离均为 null。`compare(a,b)` 负数表示 a 更优，先判可行，再比较总车次、总距离。距离差小于 1e-7 视为平局。
- `first_change(parent, child)` 按输入实例顺序定位首次不同的客户、车辆或插入位置。返回 `id`、`round`、`step`、`before`、`after`。相同选择返回 None。

## 运行候选

在每个已验证、无字节码缓存的隔离工作树根目录新开进程。可直接调用控制器的 Python 3.12 解释器和 `-B -m vrptw`，不复用已导入的模块。命令只从标准输入接收不重复的无符号 32 位种子列表。示例运行一例，正式开发评测传入完整开发集。

```sh
printf '%s\n' '{"seeds":[2026121901]}' | uv run --frozen python -B -m vrptw
```

标准输出是一份 JSON。解析错误或异常按失败处理。顶层 `valid`、`vehicles`、`distance`、`calls` 为汇总值。`cases` 按输入顺序含 `id`、`seed`、`solverSeed`、`instance`、`routes`、分项成绩、`errors`、`calls` 和 `trace`。每条选择记录包含从 1 开始的轮次与步数、客户编号、从 0 开始的车辆与插入位置、输入字段和优先级。强制选择的 `second` 与 `priority` 均为 null。`calls` 统计所有实际调用，包含参与比较但未被选中的客户。
