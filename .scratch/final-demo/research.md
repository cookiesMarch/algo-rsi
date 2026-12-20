# 只保留影响这次决策的依据

1. [AlphaEvolve 论文第 2 节](https://arxiv.org/html/2506.13131v1)中的搜索循环包含选取程序、组织上下文、提出修改、执行评价及保存程序。这里保留可检验的反馈流。两次成功调用不足以比较整个搜索策略，也不能推出递归改进器成长。
2. [Google 的实际任务经验](https://arxiv.org/html/2605.05921v1)与[官方技能文档](https://docs.cloud.google.com/gemini/enterprise/docs/alphaevolve/developer-guide/use-alphaevolve)支持把实验设计、运行和运行后分析分开。公开的编码助手入口可以说明使用流程，不能用来断言闭源后端的部署结构。公开技能针对 Python，此次自行接入 JS。
3. [Gallery](https://alphaevolve-examples.web.app/ae/gallery)的示例探索适合看成绩和程序。保留一条按版本联动的曲线，加上原项目改动和最差实例。旧 Streamlit 样例只提供视图契约的设计启发，不用于实测。自主研究、多 Agent 协作及搜索器自改留在后续。
4. 指定 OpenCode 会话 `ses_d7623008effeqEkoK5K23YS4og` 已只读核对。用户消息 5746 / 5782 要求暂停并重想产品，5971 以具体业务帮助和自动进化可见为基础，6151 限一天半，6165 加 Git 与自动回写，6290 要统一输入和未来模型替换。最后答复 6425 提出的四种责任被保留。仓库位置以本次最新指示为准。未恢复或代发 OpenCode 对话。
5. [Codex 非交互调用](https://learn.chatgpt.com/docs/non-interactive-mode)用于只读提案。输出验证、试写和业务验收由控制器负责。本轮没有发起产品端模型实验。

## Google 公开了哪些职责

[Google Cloud 官方指南](https://docs.cloud.google.com/gemini/enterprise/docs/alphaevolve/developer-guide/use-alphaevolve) 列出六个面向编码助手的 Skill。四个阶段由编排器衔接，另有只读咨询。公开材料不能推断闭源后端的服务划分，也没有要求六个独立模型进程。当前官方 Skill 限 Python，支持多文件上下文，经过验证的修改范围是一次一个位置。多个修改区同时演化仍待验证。

| 官方模块 | 它做的决定 | 给 Algo RSI 的建议 |
|---|---|---|
| [Orchestrator](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_orchestrator/SKILL.md) | 按已有材料和状态选择入口，检查每个阶段是否完成 | 一个入口接收需求、代码、实验包、运行 ID 或已完成证据。只补缺项 |
| [Consultant](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_consultant/SKILL.md) | 只读答疑和判断任务适配性 | 内嵌“适合进化吗”，检查能否自动判分、有无强基线，必要时推荐直接调参 |
| [Experiment Design](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_experiment_design/SKILL.md) | 先明确实验说明，再生成初始程序、评测器、来源映射和两套测试 | 把用户意图和可执行文件分开版本化。已有人写的评测器也要测试 |
| [Runner](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_runner/SKILL.md) | 校验依赖、执行基线、核对预算、创建并启动实验 | 单独显示“试跑通过”和“开始消耗搜索预算”，基线无效不启动 |
| [Monitor](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_monitor/SKILL.md) | 在编排流程中驱动获取候选、评测和回传分数，并监测进度 | 后台执行，页面只订阅事件。显示最近成功评测时间、失败类型、有效候选和剩余预算 |
| [Post-Experiment](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud/blob/main/skills/alpha_evolve_post_experiment/SKILL.md) | 分析优胜版本和失败、检查是否利用评分漏洞、经确认后回写和验证 | 以本项目独立留出复评加一道验收，交付可复核的最小补丁。报告生成和写回源码分开授权 |


## OpenEvolve 0.4.1 源码核对

- 接 Codex 的一条待测路线是在 Python 中给 `LLMModelConfig.init_client` 绑定模块顶层工厂，实现 async `generate_with_context`，由工厂包装 `codex exec`。工作进程重建配置，所以避免闭包和进程内状态。`main` 仍有同一工厂入口。CLI 已登录的 ChatGPT 认证由 CLI 使用，工厂不读取登录令牌，也无须构造 OpenAI-compatible 本地 HTTP 桥。实际工厂跨 macOS 工作进程及模型调用未试跑，亦未确认有可直接复用的本机 0.4.1 安装。 [0.4.1 LLM ensemble](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/llm/ensemble.py#L44-L51) · [0.4.1 工作进程](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/process_parallel.py#L575-L639) · [main LLM ensemble](https://github.com/algorithmicsuperintelligence/openevolve/blob/main/openevolve/llm/ensemble.py#L69-L75)
- 0.4.1 的评估器可返回 `EvaluationResult(metrics, artifacts)`。已收录候选的 artifact 存入数据库。worker 按采样的 `parent_id` 取 artifact。启用 `include_artifacts` 且模板包含对应占位符时加进 prompt。并发提交会取已有数据库快照，上一轮生成或解析失败走错误分支，不产生可选亲本，因此仅开 artifact 配置无法保证上一轮反例进入下一次提案。若后续采用框架，需用串行轮次同步进度，显式注入最近有效评测及最近失败回执，由独立测试核对实际提示。 [评估结果结构](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/evaluation_result.py) · [父本反馈](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/process_parallel.py#L241-L292) · [结果与 artifact 入库](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/process_parallel.py#L847-L884) · [模板装配](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/prompt/sampler.py#L149-L172)
- OpenEvolve 可解析 JavaScript 全文候选，并把候选写临时文件交给用户的 Python evaluator。框架的格式解析不是执行隔离。后续若需要真正扩展评分语法，用带类型的 JSON AST、白名单运算和输入、有限深度/节点数及确定性解释器，禁用任意源码执行。本次由固定模板生成受限函数，保持评分器、目标、可行域和复评始终由可信代码控制。 [候选解析](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/utils/code_utils.py#L248-L275) · [候选评估器](https://github.com/algorithmicsuperintelligence/openevolve/blob/v0.4.1/openevolve/evaluator.py#L242-L275) · [Node.js VM 文档](https://nodejs.org/api/vm.html)

整仓导入、多块进化及谱系交互的依据见[项目协议](../../docs/final-demo/projects.md)。
