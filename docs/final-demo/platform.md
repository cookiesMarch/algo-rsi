# 接入本地 Python 算法

本文适用于「示例项目」。默认入口可直接[上传自己的 Python 算法与评测函数](python-inputs.md)。登记入口只加载已审核的项目。每个项目绑定一份起始代码、一个可改函数和一个评测器。问题描述写入本地实验和确认摘要，最多 1000 字。修改描述、目标、预算或项目需重新确认。模型上下文只含登记指令、亲本函数、开发反馈、经过检查的建议和剩余预算。请勿填写敏感信息。

## 先体验一次

在已包含单机排程的干净 Git 工作树根目录运行以下命令。工作台可直接选择「单机排程」，填写描述并核对目标。命令行使用同一套接口。

```sh
uv run --frozen python -m algo_rsi.cli plan --scenario scheduling --description '单机加工，优先照顾高权重订单'
```

核对输出中的 `project.target`、`plan.goal`、指标、预算和自检，确认 `plan.valid` 为真。把下方占位符替换为这次输出的 `token`。实验目录必须在工作树外，且此前不存在。

```sh
uv run --frozen python -m algo_rsi.cli run /tmp/rsi-first-run --scenario scheduling --description '单机加工，优先照顾高权重订单' --confirm '<token>'
uv run --frozen python -m algo_rsi.cli verify /tmp/rsi-first-run
```

默认 `fixture` 使用预先写好的提案，真实执行 OpenEvolve、隔离 Git 试写、测试、求解和评分。只在两次有效评测后有严格胜出的候选时冻结并开启配对复评。固定样例的留出种子可预知，仅验证工程流程。历史真实模型记录用 `uv run --frozen python -m algo_rsi.cli verify evidence/demo` 复算。省略项目参数的 CLI 延续旧版配送默认值。网页不开放工程样例评审。受控 CLI 测试可在通过裁决后，核对并确认补丁摘要，创建本地评审分支。

## 用自己的输入数据

单机排程可上传 UTF-8 的 [JSON](scheduling.json) 或 [CSV](scheduling.csv)，文件上限 64 KiB。每份数据包含 1 至 6 个实例，每个实例包含 1 至 50 个作业。CSV 按名称归组，列顺序为 `name,id,duration,weight,due`，同组作业 ID 从 1 起连续递增。工时、权重和交期均为正整数，上限分别为 1000、100、1000000。

CLI 从标准输入读取。下面的 JSON 与 CSV 示例内容等价，使用同一个确认摘要。切换数据后需重新执行计划命令并确认。

```sh
uv run --frozen python -m algo_rsi.cli plan --scenario scheduling --dataset-format json < docs/final-demo/scheduling.json
uv run --frozen python -m algo_rsi.cli run /tmp/rsi-upload --scenario scheduling --dataset-format csv --confirm '<token>' < docs/final-demo/scheduling.csv
uv run --frozen python -m algo_rsi.cli verify /tmp/rsi-upload
```

实验包以 `dataset` 保存规范化数据，`datasetSha256` 记录内容摘要。实例名和作业原文留在本机，提案只使用开发案例编号和受控指标反馈。基线与候选共同使用这批开发实例。单独的 12 例复评仍为合成数据，无法推断在未见用户数据上的表现。缺省使用内置开发实例。当前不支持配送上传、Excel 或自动清洗。

## 登记自己的代码

由本地维护者审阅源码和测试，在开发分支操作。例子沿用排程的输入和指标，换成自己的优先级函数和评测器。

1. 复制 `scheduling/` 内的 Python 文件到新包 `my_jobs/`，复制 `tests/test_scheduling.py` 到 `tests/test_my_jobs.py`。将新包和新测试中的包名、路径、场景 ID 和必需测试名一并更新。仅使用包目录下一层的标准库 Python 模块。禁止符号链接。保留 `__main__.py` 从标准输入读取种子，调用本包 `adapter.evaluate` 并输出 JSON。
2. 将算法中要调整的部分提取为独立文件内的单函数。举例，将 `my_jobs/priority.py` 改为下方全文并将 `my_jobs/adapter.py` 的 `BASELINE_RULE` 改为 `["+", "duration", "due"]`。若改了签名或调用方，同时修改 `project.py` 的 `SIGNATURE`、`locate` 和经审核的调用方摘要。用 `shasum -a 256 my_jobs/solver.py` 核对。保留一个明确的直接调用点。
3. 在 `my_jobs/judge.py` 实现独立约束检查与计分，在 `adapter.evaluate(seeds)` 中调用求解器和该评测函数。测试用手算实例和故意违规输出核对裁判。提案、说明和测试也要适合新基线，尤其不要在候选回归中断言分数始终等于起始算法。
4. 在 `algo_rsi/problems.py` 的导入区增加 `from my_jobs import adapter as my_jobs`，在 `_TRUSTED` 生成前添加下方登记代码。变更指标时同步更新反馈允许的类型。项目 ID 必须等于包名。
5. 运行 `sh scripts/check.sh`，审核通过后正常提交并重启工作台。按上面的命令用 `--scenario my_jobs` 计划、运行和复算。换评测版本时保留原包和历史版本，另用新 ID 登记，防止旧记录失去匹配的评测器。

```python
def priority(duration: int, weight: int, due: int) -> float:
    return duration + due
```

```python
_REGISTRY["my_jobs"] = Problem(
    "my_jobs", "我的排程", "用自己的优先级给作业排序。",
    my_jobs, {"weightedCompletion": (int,)},
)
```

## 适配器约定

完整接口见 [Adapter](../../algo_rsi/problems.py)。[原配送兼容层](../../algo_rsi/adapters/vrptw.py) 保持旧记录的指令和裁决。

| 接口 | 约定 |
| --- | --- |
| `project`、`locate` | 返回提交、模块原文、目标和调用方及测试清单。起始文件须与受限树渲染结果逐字相同。 |
| `SIGNATURE`、`BASELINE_RULE`、`FIXTURE_RULES`、`INSTRUCTIONS` | 叶节点用形参名或绝对值至多 100 的有限数，运算限加、减、乘、min 和 max。树最多 15 节点、5 层。使用 LF 和文件尾换行。 |
| `GOAL`、`plan`、`DEV_SEEDS` | 核验目标、探针、指标、预算和版本。开发案例编号从 dev-01 起。固定开发种子，留出集互斥。 |
| `evaluate` | 从 `{"seeds":[...]}` 按序返回 `cases`，记录每例实例、求解种子、实际解、可行性和指标。汇总要有 `valid`、指标和正整数 `calls`。 |
| `compare`、`feedback_for`、`first_change` | 比较返回 -1、0、1 表示更好、持平、更差。反馈只含开发集的规则、原因码、案例和成对数值。指标限制在 0 到 10 亿内。 |
| `assess` | 冻结后核对基线与候选的实例、求解预算、回归检查和领域退化条件，返回裁决及配对明细。 |

平台依赖人工审核的本地包、Git 配置、测试和运行环境。浏览器不接收路径或任意 Python 源码。自动理解陌生仓库、自动生成裁判和托管不受信任代码均未提供。
