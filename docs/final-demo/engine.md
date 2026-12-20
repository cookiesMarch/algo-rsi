# OpenEvolve 单步搜索与 Git 试写

以下示例使用命令行默认的配送适配器。单机排程、数据上传与自定义评测见[平台接入说明](platform.md)。

2026-12-19 06:18:50–06:24:21 UTC，在 macOS、uv 管理的 Python 3.12.15 上验证 [OpenEvolve 0.4.1 发布版](https://github.com/algorithmicsuperintelligence/openevolve/tree/v0.4.1)。基线提交为 `74881a8dad9656c409a737bd3d39e72d83d0fbb4`。固定提案，模型调用为零，未打开留出集。采用同一个 OpenEvolve 控制器逐轮运行。

## 为什么每次只放行一轮

单 worker 仍会提前取亲本。[初始批次](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/process_parallel.py#L754-L780)最多取 worker 数的两倍，[提交任务时](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/process_parallel.py#L1189-L1218)已固定亲本和数据库快照。固定三次提案和同一开发集，单次 `max_iterations=3` 时 P02 仍以基线为亲本。复用 `ProcessParallelController`，按顺序调用三次 `run_evolution(start_iteration=i, max_iterations=1)`，P02 与 P03 均取得 P01。每次使用同一进程池、数据库和单个精英席位。

| 固定样例 | 开发集总车次 | 总距离 | 结果 |
|---|---:|---:|---|
| 基线 `second - cost` | 26 | 2700.897877 | 初始亲本 |
| P01 `max(second - cost, demand)` | 26 | 2691.048450 | 晋级 |
| P02 不完整 JSON | — | — | 解析失败，消耗一次 |
| P03 `demand` | 27 | 2723.799957 | 淘汰，保留 P01 |

P03 的实际输入同时包含 P01 规则、实测汇总与反例，以及 P02 的 `invalid_response`。测试另用 P01 落败、P02 重复、P03 平局，验证亲本保持基线而反馈包含被拒绝的版本。以上数字只用于验证工程链路。

## 复跑

在该版本或兼容的干净基线提交运行。源码、测试、运行配置和提交必须保持一致，输出写工作树外。第二条命令在真实 Git 仓库创建临时分离工作树和候选提交，运行已配置的 Git 钩子。输出含原始路线、脱敏回执、两份补丁和回归摘要。

```sh
uv run --frozen pytest -q tests/test_engine.py tests/test_delivery.py
uv run --frozen python -m tools.engine_check > /tmp/algo-engine-fixture.json
sh scripts/check.sh
```

P02 在 OpenEvolve 的标准错误中报告该轮没有候选，预期退出码为 0。临时工作树会移除。提交对象可被 Git 后续垃圾回收，长期重放要保存基线和完整补丁。

## 实验层接口

`Trials(root, base)` 从 `algo_rsi.delivery` 导入。只传登记仓库与锁定提交。每次核对干净 HEAD、目标全文、调用方和相对基线的变更范围。

- `check()` 验证当前基线。`evaluate(sha, rule, seeds)` 在新的隔离副本中通过 Python CLI 独立求解与打分。冻结与留出授权归实验层。
- `trial(parent, parent_rule, rule, seen=...)` 只从受限树生成整个目标文件。返回 `sha`、`source`、`sha256`、亲本差异 `diff`、基线完整补丁 `patch`、`regression`（command、exit、log）及六例开发成绩 `evaluation`。不创建评审分支或自动合并。
- `algo_rsi.engine.search(trials=..., agent=..., baseline=..., emit=..., limit=4, suggestion=..., stop=...)` 同步返回最佳 Git SHA。基线传入完整开发成绩。应用入口使用 Python 主模块保护，Web 可从独立线程调用。Agent 需为可导入、可序列化的可信顶层类实例，不携带凭据或回调。只用工作进程本地的只读提案适配器。建议与停止为无参数回调，默认空建议和继续。
- 每轮先持久化 `emit(event)` 的 `started`，收到结果再记录 `finished`。共同字段为 phase、id、parent、incumbent、feedback、remaining、suggestion。终态增加 receipt、trial、verdict、best。旧协议两份有效补丁或达到上限即停。显式 attempts 策略按确认的尝试上限停止。额度、认证、执行环境和 CLI 错误直接停止。工作进程或回归故障记录失败并抛异常。中断后未完成的 started 仍占预算。
- `feedback_for(attempt_id, rule, before, after)` 从配对开发成绩生成摘要，按增车、增距依次找最差实例。生成失败用 `{"id": "P02", "error": "invalid_response"}`。下一次携带最近完整评测和此后全部失败。模型只收到 [提案协议](proposal.md) 允许的上下文。

OpenEvolve 负责选亲、调用生成接口、调度评测和精英替换。单岛、单格、精英档案大小 1、利用率 1。仅用场景的 `compare(候选, 亲本)` 判胜。传给框架的内部次序值为亲本次序值减去比较结果，胜加一、平不变、负减一。该值只供单个精英席位比较，不能跨轮展示为业务分数。控制器再次核对选中的源码与实测裁决，冲突即停。框架和评测器重试关闭。工作进程为每次尝试独占创建调用记录，框架传递的候选文本逐字匹配已验证模板后才可试写。
