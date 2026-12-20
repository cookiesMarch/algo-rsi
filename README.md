# Algo RSI

在本机导入 Python 项目，先用自己的数据测基线，再决定是否授权 Codex 生成新代码。OpenEvolve 负责逐轮调度与选优。从「实验记录」可离线复算随附的[整仓十轮实验](docs/final-demo/projects.md#真实配送实验)和[双文件两轮实验](evidence/custom/README.md)，复算不调用模型。

## 在新电脑上启动

建议使用 macOS，整仓评测依赖系统的 `/usr/bin/sandbox-exec`。先安装 Git 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)，并使用有仓库读取权限的 GitHub 账号登录。前端无需单独构建。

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

首次验证时，打开[配送实验回放](http://127.0.0.1:8812/projects?run=32a8ed3cee64408787c85da44c5f2b09)，确认能看到历史版本和路线。回放无需 Codex 登录。要运行新的 AI 实验，需另行安装并登录 Codex CLI，在页面确认发送内容和预算。

打开[本机工作台](http://127.0.0.1:8812/)。如该地址已有工作台，直接使用，或选择其他空闲端口。默认数据目录为系统临时目录下的 `algo-rsi-workspace`，重启用相同目录可重载。需要长期保存时用 `--data-dir` 指向仓库外的专用持久目录。该目录包含原始数据、算法、评测器和模型请求，请妥善保管。

可在数据目录新增 UTF-8 文件 `run-labels.json`，以完整整仓实验 ID 为键、1–120 字符的单行显示名为值。重启工作台后，本机整仓实验列表与结果页显示该名称。

### 提案模型

整仓提案使用本机 Codex CLI。默认每次提案按 90% 选择 `gpt-6.1-terra`，按 10% 选择 `gpt-6.2-sol`。启动服务时可用环境变量 `ALGO_RSI_PROPOSAL_MODELS` [覆盖权重或固定单模型](docs/final-demo/strategy.md#提案模型)。预检冻结配置，失败计次，调用上限不变。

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

在「进化策略」选择搜索强度，展开高级配置可改停止条件、采样比例与岛间迁移。选择预设不会提高调用上限。超过 4 次请求时启动前须再次确认。详见[策略说明](docs/final-demo/strategy.md)。

打开[整仓工作台](http://127.0.0.1:8812/projects)，选择配送、需求预测、补货仿真或自己的可信文件夹。在文件树中核对入口、评测器和可修改范围，先测基线。支持模块、顶层函数和多个具名 EVOLVE-BLOCK。评测器可以控制训练窗口、跨期状态、指标聚合和独立测试的保护指标。详见[项目格式与执行限制](docs/final-demo/projects.md)。

[真实 VRPTW 十轮回放](http://127.0.0.1:8812/projects?run=32a8ed3cee64408787c85da44c5f2b09)可查看两组数据的结果、时间和统计。点击「探索概述」的 P08 对照父代代码和访问顺序，或从「程序」按时间、分数和分支筛选版本。两组各一个合成实例。

[PyVRP 单例实测](evidence/gh400/README.md)使用两次真实 Codex 提案。5 秒开发最佳 10388.3，未达到原版 15 秒的 10366.7。可查看[回放与下载](http://127.0.0.1:8812/projects?run=63f752bca03c453db3e0aac6a1aa9a8a)。

点击[SKU 进化树](http://127.0.0.1:8812/projects?run=fca3cf64a98b9ab99ad21557280a197b)，选择节点查看父代、迁移、分数和 Diff，可下载对应版本。旧版配送五轮、需求预测和补货回放使用受控响应和真实的本地执行。新实验只走 Codex，失败会记录在实验中。运行整仓评测需要 macOS，支持标准库与项目内模块。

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
- [示例项目](http://127.0.0.1:8812/#examples)保留单机排程和 VRPTW 示例。该页可用固定样例做工程验证，[实验记录](http://127.0.0.1:8812/#history)另有[配送真实记录](evidence/demo/README.md)。
- [本地项目接入](docs/final-demo/platform.md) · [操作说明](docs/final-demo/workspace.md)

提交前运行 `sh scripts/check.sh`。迁移专项对照另运行 `uv run --frozen pytest -qs tests/test_baseline/legacy_parity.py`。
