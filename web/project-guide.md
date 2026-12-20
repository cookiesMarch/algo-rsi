# Python 项目接入规范 v1

在「完整代码库」下载项目模板并解压，选择包含 solver.py 的文件夹。
也可以直接选择自己的可信项目。AI 实验设计师先依据本地代码、配置和数据文件识别入口及规则。查看识别依据，
在右侧核对或修正，原目录不变。已明确的规则可直接复用并预检。
在平台仓库根目录可单独执行静态检查，命令返回非零时请查看 issues 或报错。

    uv run --frozen python -m algo_rsi.projects.intake examples/project-template

## 最小项目

- solver.py 提供 solve(payload)，返回可用 JSON 表示的解。
- 已有 judge.py 可以直接复用。它提供 evaluate(run, data)，按需调用 run(payload)。
  评测器负责检查业务约束、计算分数，可自行控制多次调用与聚合。
- 没有评测器时，可以先导入 solver.py 与 dev.json，再在「设计评测规则」中
  确认如何计分、什么输出必须拒绝。对有限字段的简单逐例评分，可以在本机生成；
  需要模型协助时先审阅发送预览并授权。应用前可核对规则与源码差异。
- dev.json 或 CSV 为开发集，单个实例也可用。test.json 为可选的独立测试集。
  仅用开发集自测、试跑和搜索。冻结开发赢家后按验收条件复评。
- README.md 建议写明业务目标、硬约束和评分方向。

有效结果示例

    {"valid":true,"score":2,"direction":"min","metrics":{},"feedback":""}

拒绝示例

    {"valid":false,"score":null,"direction":"min","metrics":{},"feedback":"越界"}

direction 为 min 或 max。主分须有限。可在 artifacts 中附上可复核的解。
仅能运行或拿到分数不足以证明业务可行。请用正反例检查规则覆盖。

## 导入与修改边界

rsi.json 可省略。有配置时优先使用，schemaVersion 可省略或填整数 1。
无配置时核对自动识别结果，尤其是方向、独立测试集和修改范围。
模板配置示例

    {
      "schemaVersion": 1,
      "title": "整数选点",
      "description": "在闭区间内选择整数",
      "goal": "最小化与目标的距离",
      "entry": "solver.py:solve",
      "evaluator": "judge.py:evaluate",
      "direction": "min",
      "development": "dev.json",
      "test": "test.json",
      "targets": ["solver.py#block:pick"],
      "searchGuards": {},
      "guards": {}
    }

在求解代码内标注可替换区域，保留原有缩进。

    def solve(payload):
        # EVOLVE-BLOCK-START: pick
        return payload["lo"]
        # EVOLVE-BLOCK-END: pick

也能在文件树中选择函数或模块。多个范围不得重叠。识别出的范围是建议，
启动前核对实际选区、只读上下文和发送预览。原仓库、评测器和数据保持不变。
searchGuards 用于搜索，guards 用于独立复评。例如 metrics 返回 vehicles 时，
仅设置 guards 为 {"vehicles":"min"}，允许中间探索，独立复评要求车辆数
不高于同一独立测试集上的原版。没有独立测试集时无法验证这项交付要求。

## 评测器自测

可在项目根目录放 rsi-checks.json，也可以在页面编辑。模板的测试片段

    [
      {"name":"合法选点","outputs":[6],"score":2},
      {"name":"超过上界","outputs":[11],"score":null}
    ]

outputs 按调用顺序替代 run 的返回值。score 为预期主分，null 要求评测器
明确拒绝。异常不算拒绝。最多 8 项。生成评测器后若有建议用例，请人工核对
输入与预期结果，再手动运行自测。自测只验证所列情形，不改变正式评分。

## 环境与预算

仅导入可信、无敏感信息的 UTF-8 文本项目。最多 256 个文件，非 Python 文件每份不超过 1 MiB，
合计 4 MiB。导出时会写入已确认的 rsi.json，须为它预留空间。
本机执行需要 macOS sandbox-exec、Python 3.12 和 uv。
可使用标准库和仓库内的 Python 模块。需要外部包时在 pyproject.toml 的
project.dependencies 中固定版本。已登记 idna==3.22 和 packaging==26.4。
在 macOS 14 及以上的 Apple 芯片设备上，另支持 numpy==2.5.5 和 scipy==1.18.1。
使用 SciPy 时一并声明上述 NumPy 版本。数值库采用已核对哈希的本机离线 wheel。
登记的长时求解项目由平台固定时限，普通项目使用数值库不会延长求解时限。
确认依赖后用本机离线缓存创建临时环境，不执行项目安装脚本。

单次求解时限约束一次求解。搜索总时长、调用上限、有效轮数和早停分别生效，
以先触发的条件为准。请求失败也计次。正式启动需要单独确认授权。
