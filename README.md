# Algo RSI

在本机导入 Python 项目，先用自己的数据测基线，再决定是否授权所选模型生成新代码。OpenEvolve 负责逐轮调度与选优。从「实验记录」可离线复算随附的[整仓十轮实验](docs/final-demo/projects.md#真实配送实验)和[双文件两轮实验](evidence/custom/README.md)，复算不调用模型。

## 在新电脑上启动

建议使用 macOS，整仓评测依赖系统的 `/usr/bin/sandbox-exec`。先安装 Git 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。前端无需单独构建。

```sh
git clone https://github.com/cookiesMarch/algo-rsi.git
cd algo-rsi
uv python install 3.12
```

在仓库根目录安装锁定依赖并启动本机工作台。

```sh
uv sync --frozen
uv run --frozen python -m algo_rsi.server --port 8812
```

打开[实验记录](http://127.0.0.1:8812/#history)即可查看两份真实实验，无需模型账号或本地历史。

- [26 圆填充](http://127.0.0.1:8812/projects?run=874af9a4775b4f4589d805552bf53d9b)从随机贪心出发，单线程 NumPy，每次求解最多 200 秒。开发最佳 P06 的半径和为 2.6359830849170796，略低于实验参考值 2.635983084919。保存布局复核通过。单实例没有独立复评，推荐字段仍为 P00。
- [GH1000 配送](http://127.0.0.1:8812/projects?run=69669424caa248d19a80af7c6ba2b256)每例 5 秒，逐例车次不超过原始算法。P40 在开发集的总距离从 271303.0 降至 241291.6，独立测试集从 257112.8 降至 227623.4。两组各 6 例，客户相同、时间窗不同，测试集此前已使用。结果仅说明此次对照的表现。

点击版本查看父代差异，在「最终结果」下载算法模块与保存解。公开 ZIP 仅含获准展示的算法源码，运行外壳与实验数据不在压缩包中。公开回放省略原始输入和模型回执，不提供完整复算或一键复用。已有同一实验的本机保留原记录与原有功能。配送独立测试集使用仓内已有的公开基准，搜索期间与开发集分离，不能视为保密盲测。配送基准来源为 [PyVRP Instances](https://github.com/PyVRP/Instances/tree/7474b068a8effa7f39448b241314b615c9271525/VRPTW)，见[许可](examples/gh400-study/LICENSE.txt)。

### 从相同的初始算法开始

打开[新建实验](http://127.0.0.1:8812/projects)，点击「导入项目文件夹」并选择下表中的一个目录。工作台会填入对应的原实验预算。核对可修改模块、依赖和预算，确认信任文件后点击「预检并评测基线」。

| 项目文件夹 | 导入时的搜索上限 | 历史实际请求 | 求解条件 |
| --- | --- | --- | --- |
| [examples/quickstart/circle-packing](examples/quickstart/circle-packing/) | [2700 秒、60 次](examples/budgets/circle.json) | 12 次 | 仅 NumPy，单线程，每次最多 200 秒 |
| [examples/quickstart/vrptw](examples/quickstart/vrptw/) | [1200 秒、40 次](examples/budgets/vrptw.json) | 40 次 | 六例并行，每例最多 5 秒 |

工作台导入完整目录时采用 `rsi-budget.json`，其中的配送预算优先于原版项目 `strategy.json` 的 900 秒试运行预设。可调整运行时长与模型调用上限（含失败）。有效迭代上限默认随调用上限调整，高级配置可单独指定。每次新实验从原版 P00 重新评测，使用当前引擎，需要重新确认发送范围和预算。历史成绩仅供对照。

展开「求解器与数据」可填写已知最佳值 BKS。项目可在 `rsi-budget.json` 顶层声明数值 `bks`，或在评测器中用单一的模块级 `BKS` 常量声明。两处数值冲突时需先核对。清空参考值会隐藏对照，仍可查看和下载圆形布局。停止目标独立设置，留空时可点击「用作停止目标值」复制当前 BKS。参考值只在本机使用，请勿把答案写入问题描述、代码选区或讨论。

查看回放及预检基线无需模型登录。预检和基线需要 macOS 隔离环境、Python 3.12 和 uv，登记的 NumPy 环境使用 macOS 14 或更高版本的 Apple Silicon 机器，首次准备数值依赖需要网络。要运行新的 AI 实验，需安装并配置所选 CLI，在页面确认发送内容和预算。

打开[本机工作台](http://127.0.0.1:8812/)。如该地址已有工作台，直接使用，或选择其他空闲端口。默认数据目录为系统临时目录下的 `algo-rsi-workspace`，重启用相同目录可重载。需要长期保存时用 `--data-dir` 指向仓库外的专用持久目录。该目录包含原始数据、算法、评测器和模型请求，请妥善保管。

可在数据目录新增 UTF-8 文件 `run-labels.json`，以完整整仓实验 ID 为键、1–120 字符的单行显示名为值。重启工作台后，本机整仓实验列表与结果页显示该名称。

## 全局切换模型供应商

在仓库根目录运行 `./rsi model status`。选择对新任务生效，工作台无需重启。以下命令也可用 `uv run --frozen python -m algo_rsi.model_cli` 代替 `./rsi`。

```sh
./rsi model status
./rsi model use qoder
./rsi model use codex
```

实验设计师、OpenEvolve 提案和技术总结共用一个供应商。设计师从首次发送预览起保持同一供应商，避免把已有讨论转发给另一家。进化在预检时冻结模型权重。要使用新供应商，请重新开讨论或重新预检。技术总结单独授权，预览后切换供应商需重新确认。调用失败计次，系统不会改用另一家。旧版固定 Codex 的 Git 演示在选择 Qoder 后禁止启动，仍可离线回放。

本地文件 `~/.algo-rsi/config.toml` 缺省使用 Codex。配置示例使用默认值。可在 `[llm.qoder]` 中填写相同字段，模型名必须来自该账户实际可用的目录。`model` 供设计师和报告使用，`weights` 用于提案。仅填 `model` 时也用于全部提案。仅 Codex 提案可通过 `ALGO_RSI_PROPOSAL_MODELS` [覆盖权重](docs/final-demo/strategy.md#提案模型)。

```toml
[llm]
provider = "codex"

[llm.codex]
model = "gpt-6.2-sol"
weights = { "gpt-6.1-terra" = 90, "gpt-6.2-sol" = 10 }
```

使用 Qoder 时，命令和工作台进程都需找到 `qodercli`，并在各自环境中具备隔离进程可用的认证。对使用私有登录目录的 CLI，可将 `QODER_CONFIG_DIR` 指向登录配置根目录，隔离进程只挂接当前用户私有的 `.auth` 子目录。环境认证优先，可通过 `QODER_PERSONAL_ACCESS_TOKEN` 或 `QODER_SERVICE_ACCOUNT_KEY` 提供，请勿写入配置文件或项目。适配器使用临时工作区与临时 HOME，禁用工具、MCP、会话持久化和自动重试。切换时先读取模型目录，接受以 `MODEL` 为表头的单列目录，或 JSON 数组、带有 `models` 数组的 JSON 对象，元素为型号字符串或含 `id` 的对象。Qoder 默认使用 DeepSeek-Flash 90% 和 Qwen4-Max 10%，设计与报告用 DeepSeek-Flash。可在 `[llm.qoder]` 配置 `model` 和 `weights`，只设 `model` 时固定单模型，只设权重时由最高权重模型承担设计与报告。目录不可用、指定型号缺失或输出无法识别都会报错，快捷命令保留上次配置。查看状态只核对配置和命令可用性，不能证明付费额度或实际请求一定成功。

一次提案占用一次平台请求额度，失败也计次。Qoder 使用原生内部轮次，每次 CLI 调用限时 90 秒，最终只接受一个结构化结果。回执中的 `cliTurns` 是 CLI 报告的轮数，不能据此确定服务商底层请求量。连续四次提案格式错误或超时后停止新派发。认证、额度或工具越权异常会直接阻止后续请求。

## 只用一份数据

导入的项目可直接用单个开发实例开始。如果已填入示例，移除独立测试集即可只用开发集。结果页可查看和下载「实验最佳」，同时标注「泛化未验证」。

需要独立验证时，另选一份数据，或在多例数据上选「从开发集划分独立测试集」，留出末尾若干例。启动前可撤销划分。按业务时序或实体分组的项目，请先确认两组没有信息重叠。

## AI 实验设计师

整仓可以从[接入规范](web/project-guide.md)和[项目模板](examples/project-template)开始。AI 实验设计师 在本机检查导入内容，评测器自测使用开发集。

[整仓配送](http://127.0.0.1:8812/projects?source=vrptw)可以只勾选 `next_stop` 并清空问题描述，点「AI 实验设计师」核对摘要和来源。

1. 检查问题、目标、硬约束、偏好、独立复评的保护指标和可改范围。已有评测器默认复用。信息齐全时点「确认并预检」，在当前入口查看基线，无需模型。
2. 需要帮助时，可补充信息或请求生成规则。每次发送都要核对请求并授权。追加检查可以保留原评分，改动评测代码前可查看差异。详见[助手的发送范围和限制](docs/final-demo/projects.md#ai-实验设计师)。
3. 核对基线及业务检查后，单独授权进化。选中树或曲线中的版本可看父代、指标和代码变化。根据独立复评决定下载推荐版本或开发最佳。整仓交付项目 ZIP。

## 整仓实验

在「停止条件」设置运行时长、模型调用上限、可选目标值和连续未改善轮数，任一条件满足即停。连续未改善只计有效迭代，填 0 关闭。高级配置可设独立迭代上限、采样比例与岛间迁移。在实验定义页核对供应商、预算与发送范围。预检只在本机运行。确认基线后，点击「开始进化」即授权本次计划调用模型。详见[策略说明](docs/final-demo/strategy.md)。

打开[整仓工作台](http://127.0.0.1:8812/projects)，选择配送、需求预测、补货仿真或自己的可信文件夹。在文件树中核对入口、评测器和可修改范围，先测基线。支持模块、顶层函数和多个具名 EVOLVE-BLOCK。评测器可以控制训练窗口、跨期状态、指标聚合和独立测试的保护指标。详见[项目格式与执行限制](docs/final-demo/projects.md)。

[真实 VRPTW 十轮回放](http://127.0.0.1:8812/projects?run=32a8ed3cee64408787c85da44c5f2b09)可查看两组数据的结果、时间和统计。点击「探索概述」的 P08 对照父代代码和访问顺序，或从「程序」按时间、分数和分支筛选版本。两组各一个合成实例。

[PyVRP 单例实测](evidence/gh400/README.md)使用两次真实 Codex 提案。5 秒开发最佳 10388.3，未达到原版 15 秒的 10366.7。可查看[回放与下载](http://127.0.0.1:8812/projects?run=63f752bca03c453db3e0aac6a1aa9a8a)。

点击[SKU 进化树](http://127.0.0.1:8812/projects?run=fca3cf64a98b9ab99ad21557280a197b)，选择节点查看父代、迁移、分数和 Diff，可下载对应版本。旧版配送五轮、需求预测和补货回放使用受控响应和真实的本地执行。新实验只使用已选供应商，失败会记录在实验中。运行整仓评测需要 macOS，支持标准库与项目内模块。

### GH1000 · PyVRP 实验 B

在 macOS 上，从[整仓工作台](http://127.0.0.1:8812/projects)导入登记的 [GH1000 实验 B 项目](examples/gh1000-b-distance)。在平台仓库根目录准备独立的 Python 3.12 环境，再从同一终端启动服务。

```sh
uv sync --frozen --python 3.12 --project examples/gh1000-b-distance
RSI_GH1000_PYTHON="$PWD/examples/gh1000-b-distance/.venv/bin/python" uv run --frozen python -m algo_rsi.server --port 8812 --project-root "$PWD/examples/gh1000-b-distance"
```

预检只为登记原版起点复用已保存并复算的 PyVRP 0.14.0 基线。搜索评测六例并行，每例限时 5 秒。新版 B 最小化六例配送总距离（DIMACS），逐例车次不得超过原版对应实例。平均逐例距离改善率是辅助指标。登记原版每次启动需确认模型调用上限。3600 秒、600 次有效迭代和 2000 次真实请求（含失败）先到即停，冻结开发最佳后开启独立测试集，并按相同口径配对复评。旧 B 使用平均逐例距离改善率作为主分，历史记录保留该口径。

### GH1000 · ALNS 实验 C

实验 B 结束后，在 macOS 的平台仓库根目录启动独立工作台。使用已冻结的 [ALNS 实验项目](examples/gh1000-c-distance) 和单独的记录目录。

```sh
uv run --frozen python -m algo_rsi.server --port 8813 \
  --project-root "$PWD/examples/gh1000-c-distance" --data-dir "$PWD/../rsi-gh1000-c-runs"
```

打开[整仓工作台](http://127.0.0.1:8813/projects)，选择已登记的「GH1000 · ALNS 5 秒实验 C · 总距离」。预检使用原版 ALNS 并行实测六个开发实例，每例 5 秒（含初始化与预处理），固定种子 42。该基线随实验记录保存。候选最小化六例配送总距离（DIMACS），任一实例车次超过该例原版时淘汰。平均逐例距离改善率是辅助指标。

启动前单独确认 C 的 2000 次模型请求上限，失败也计次。搜索在 3600 秒、600 次有效迭代或调用上限先到时停止。模型只接收七个策略块、必要的公开接口语义和精简开发评测反馈。C 在冻结开发最佳后对同一批独立测试实例配对重测 ALNS 原版和冻结版。此测试集与 B 共用。两次实验分别查看版本、得分、逐例路线和下载，离线复算读取当次保存的路线证据。

### GH1000 · ALNS V2 完整算法进化（实验 E）

在 macOS 的平台仓库根目录启动服务，登记 [ALNS V2 项目](examples/gh1000-e)。保留实验 C 的 V1 记录，V2 重新实测基线。

```sh
uv run --frozen python -m algo_rsi.server --port 8815 \
  --project-root "$PWD/examples/gh1000-e" --data-dir "$PWD/../rsi-gh1000-e-runs"
```

打开[实验 E 项目](http://127.0.0.1:8815/projects?source=local-1)，核对文件并勾选信任，点击「预检并评测基线」。六例并行，每例 5 秒含初始化。预检不调用模型。展开「首轮发送预览」，确认可进化的主循环、算子和策略模块，以及只读接口。评测器、原始数据、路线与独立测试集不发送给模型。启动进化须另行授权。默认搜索 900 秒、40 次有效迭代或 60 次请求先到即止，失败计次。

在「AI 概述」点版本号，查看直接父代、参考程序、假设、实测变化与 Diff。概述使用已有记录生成，不另发请求。在「最终结果」切换实例和版本，查看外部复核轨迹与下载当次解。算子统计由算法自报，仅供诊断。搜索和独立复评均按逐例不增车的最短合规解计算总距离。同族实例共用客户坐标与需求，只验证时间窗变化。

## 历史双文件实验

从「实验记录」打开已保存的[双文件实验](evidence/custom/README.md)，可查看基线、提案、代码差异和复评结果，并下载对应版本的 Python 源码。新建实验从导入项目开始。

## 复核

- [五分钟演示与故障预案](docs/final-demo/demo.md) · [十个技术问答](docs/final-demo/demo-qa.md) · [系统架构](docs/final-demo/architecture.md)
- [新建实验](http://127.0.0.1:8812/projects)集中展示示例。「查看实验」打开已有结果，不会调用模型。示例与[实验记录](http://127.0.0.1:8812/#history)可用行末菜单重命名、删除和恢复。操作只改变本机工作台列表，保留原文件与历史链接。
- [本地项目接入](docs/final-demo/platform.md) · [操作说明](docs/final-demo/workspace.md)

提交前运行 `sh scripts/check.sh`。迁移专项对照另运行 `uv run --frozen pytest -qs tests/test_baseline/legacy_parity.py`。
