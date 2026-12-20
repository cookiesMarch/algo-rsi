# 提案如何成为可审查函数

下面是固定样例，离线运行，不调用模型。

```python
import json
from algo_rsi.agent import build_prompt, decode_proposal
from algo_rsi.rules import BASELINE_RULE, apply_rule, render_rule

request = dict(
    parent="a" * 40, incumbent="a" * 40, parent_rule=BASELINE_RULE,
    remaining=2, suggestion="优先考虑大需求客户。",
    feedback=[
        dict(id="P01", rule=["-", 0, "due"], reason="extra_vehicle",
             case="dev-05", vehicles=[4, 5], distance=[152.7, 145.2]),
        dict(id="P02", error="invalid_response"),
    ],
)
prompt = build_prompt(**request)
assert json.loads(prompt.splitlines()[-1])["feedback"] == request["feedback"]
text = '{"rule":["max",["-","second","cost"],["*",2,"demand"]],"hypothesis":"大需求客户提前回插可能减少新增车次。"}'
answer = decode_proposal(text, seen=[request["feedback"][0]["rule"]])
source = apply_rule(render_rule(BASELINE_RULE), BASELINE_RULE, answer["rule"])
assert source.endswith("    return max(second - cost, 2 * demand)\n")
```

## 源码边界

`render_rule(rule)` 返回完整的 `vrptw/priority.py`。树的叶子只能是 cost、second、demand、due 或 [-100,100] 内的有限数。二元节点为 `[op,left,right]`，运算限加、减、乘、min、max。根深度 1，最多 5 层、15 个节点。模板固定，分组和负数显式加括号。模型文本没有执行入口。

`apply_rule(source, parent_rule, rule, *, seen=())` 校验亲本全文后返回完整新文件。真实试写应从固定提交读取字节并用 UTF-8 解码，保留 LF、CRLF 差异。控制器另行核对 SHA、目标路径和摘要。传入 `seen` 列出此前的规则树，基线和亲本默认排除。重复按树逐项比较，1 和 1.0 视作相同。不同写法可能行为相同，实际效果以求解记录为准。

## 真实调用与回放

控制器确认预算后才调用 `CodexAgent().propose(**request, seen=history)`。每次只启动一个进程，不重试、不换池。默认程序 codex，沿用本机 ChatGPT 登录，可指定 `model`，`timeout` 上限 90 秒。`executable` 仅供可信本地程序或测试替身使用。不要从页面或模型输入指定命令。请求构造或参数错误抛出 ValueError，不启动 CLI。

`build_prompt(**request)` 的末行是确定性 JSON。亲本和当时最佳使用 40 位 Git SHA，remaining 为含本次在内的剩余次数 1–4。反馈最多三条，编号 P01–P04，各有 reason 或 error 短码。可附 rule、开发实例 case（dev-01 至 dev-06）、vehicles、distance 和汇总 totals。数值对按对照、候选排列。回传最近一次评测及随后的失败。建议限 160 个单行字符。输入仅限脱敏内容，字符和常见敏感词检查不能代替人工去除隐私。控制器负责将反馈与裁判原始记录核对，并锁定实验协议。

执行器在仓外空临时目录使用 [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)，只向子进程传递 HOME、CODEX_HOME、PATH。启用 read-only、ephemeral、ignore-user-config，按[配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)限制登录方式，关闭命令工具、应用、联网搜索、子代理、图片查看与生成、浏览器、电脑操作、插件、记忆与技能说明。请求也明确禁止工具。标准输出及错误合计限 256 KiB。

用空的 HOME 和 CODEX_HOME，将适配器的 `-c` 与 `--disable` 参数送入 `codex features list`，可在不调用模型的情况下核对本机开关。当前 `shell_tool`、`view_image` 与 `image_generation` 均为 false。`unified_exec` 是命令执行后端，用户关闭该项的配置无效，仍显示 true。只读沙箱也可能向模型列出 `apply_patch`。这些开关无法证明模型看不到任何工具。

[Codex CLI 0.179.0](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/exec/src/event_processor_with_jsonl_output.rs#L597-L650) 将启动警告编码成 `item.completed` 中的 `error` 项。适配器只在 `turn.started` 前接受 `severity=warning` 且匹配固定文本的两条通知，分别提示跳过宿主技能发现和禁用 Code Mode 主机。其他错误和警告按额度、认证或 CLI 错误分类，立即停止，不重试。

逐行检查 JSONL，只接收一个完整轮次。推理和显式 commentary 不进入回执。若有 commentary，要求随后有唯一的 final_answer。没有中间消息时也接受单条省略 phase 的回答。出现任何工具启动、更新、完成事件，即使操作失败也丢弃整轮。成功回执表明观测到的事件流没有工具调用。此检查无法撤销已发生的动作，也无法观测未上报的操作和传输重试。

| 回执 | 离线核对 |
|---|---|
| prompt、prompt_sha256 | 精确 stdin 文本及其 UTF-8 SHA-256。和重建的请求逐字比较。不含 CLI 内部系统消息。 |
| status、elapsed_ms | ok 才能试写。失败也记录本次耗时，计入控制器预算。 |
| requested_model、model、usage | 显式请求的模型、事件中报告的模型和用量。缺失为 null。事件或消息项明确报告与请求不符的模型时，立即以 cli_error 停止，不保留提案。 |
| diagnostic | 仅失败时记录解析阶段 phase、最后观测的事件类别 event 和行号 line。尚未读到事件时为 none、0。未知名称只记 unknown，无法解析记 malformed。CLI 非零退出且末行损坏时，保留标准错误明确报告的额度或认证分类。 |
| response_text、response | 仅成功时保留经过规则和文本检查的最终 JSON 原文及解析对象。hypothesis 是预测。失败时两字段均为 null。 |

`decode_proposal(text, *, seen=())` 可离线重验最终原文，仅接受 rule 和 hypothesis。实际调用自动把亲本和反馈中的树加入排重范围。规则和回执校验失败抛出 `RuleError(ValueError)`，调用适配器时转换为 status。stderr、推理、会话标识、凭据和未通过检查的原文不写回执。

| 状态 | 处理 |
|---|---|
| invalid_rule、invalid_response、duplicate | 树或消息不合规、重复。记失败，禁止评测。 |
| source_drift | 试写前亲本原文不符，停止试写。 |
| auth、quota、unavailable | 登录、额度或本机环境阻塞，停止并保留现场。 |
| tool_use、invalid_events、output_limit、timeout、cli_error | 工具或未知项目、异常事件、超限、超时或 CLI 报错。拒绝本次，不采纳部分结果。 |

本票用固定回执和进程替身验收。另以空 HOME 和 CODEX_HOME、无凭据、本机回环固定响应验证 codex-cli 0.179.0 的实际 JSONL、输入和适配器回执。离线样本列出了 exec、wait 和消息工具，未发起工具调用。真实模型可用性和提案结果留给已授权实验验证。
