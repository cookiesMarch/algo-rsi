# 从确认到复算

以下示例使用命令行默认的配送适配器。单机排程、数据上传与自定义评测见[平台接入说明](platform.md)。

在登记项目的干净基线根目录运行，使用 Python 3.12、uv 锁文件和本机 Git。uv 环境与证据目录宜放在工作树外。以下命令默认只用固定工程样例。每次实验使用一个从未创建过的目录。

```sh
work=$(mktemp -d)
export UV_PROJECT_ENVIRONMENT="$work/venv" PYTHONDONTWRITEBYTECODE=1
uv run --frozen python -m algo_rsi.cli plan > "$work/plan.json"
uv run --frozen python -m json.tool "$work/plan.json"
```

核对项目 SHA、目标函数、原文、目标、约束、指标顺序、10 个探针、求解预算、模式、请求模型与次数。确认后填写上一步的 token。该值为计划内容的 SHA-256，源码、目标、模式或次数变化时必须重新确认。失败的自检不能通过确认。

```sh
run="$work/run"
uv run --frozen python -m algo_rsi.cli run "$run" --confirm "$TOKEN"
uv run --frozen python -m algo_rsi.cli snapshot "$run" > "$work/snapshot.json"
uv run --frozen --offline python -m algo_rsi.cli verify "$run"
```

真实实验要在 **plan 和 run 两处** 加上 `--mode codex --limit 4`。默认目标为“准时送完，先少用车，再少跑路”，若改用 `--goal`，两处传入相同文本。只允许在明确批准的新预算内启动。使用本机 Codex 登录，固定请求 gpt-6.2-sol，每次上限 90 秒，未报告的实际模型和用量保持 null。首批四次包括所有错误和重试。旧协议有两份实际评测的不同补丁立即停止。新登记项目网页的真实实验按确认次数运行。CLI 在 plan 与 run 同时加 `--policy attempts` 和相同的 `--limit` 可选用此规则，范围为 1–50 次。CLI 返回码 1 表示命令失败、计划无效或执行受阻。正常完成且拒绝采纳返回 0。新目录意味着新实验，调用方负责确保同一批授权不会重复启动。

## 工作台接入

从 `algo_rsi.experiment` 导入。root、folder 均为服务端指定的 Path，禁止让页面传任意文件路径、命令、模型或种子。

- `prepare(root, goal, mode="fixture", limit=4, check_depot=True)` 返回 draft，包含 [项目和计划](adapter.md)、mode、limit、requestedModel、timeoutSeconds、token。仅用 check_depot=False 演示回仓缺陷。
- 在后台线程调用 `run(root, folder, draft, confirm=draft["token"])`，仅在用户明确确认后调用。调用处加 Python 主模块保护。整个过程同步返回最终 snapshot。轮询等到 experiment.json 就绪。已有目录一律拒绝，禁止自动重跑。
- `snapshot(folder)` 返回 experiment、status、baseline、best、attempts、events、freeze、decision、review。准备时 baseline 为空，best 初始为基线 SHA。attempts 统计已授权的 started。事件结构见 [引擎](engine.md)，另有 seq、runId、at，finished 提供 firstChange、feedbackOut。用 receipt.prompt 核对实际输入，receipt.response.hypothesis 单列为预测。trial.evaluation 为实测，失败无 trial 时不能画成零分。
- `suggest(folder, text)` 和 `stop(folder)` 对应 CLI 的 `suggest "$run" '优先关注大需求客户。'`、`stop "$run"`。最后一条合规建议用于下一次尚未组装的请求。停止不撤销已经授权的尝试，禁止再授予下一次请求或打开留出。冻结后拒绝这两种操作。
- preparing、running、frozen 为在途。stopped 为用户停止。blocked 表示认证、额度、CLI、工具调用、事件流、输出上限或执行故障，立即停止。interrupted 表示没有完成裁决且写入进程已不持锁。started 在每次授权前原子落盘并同步，异常中断照计，不复用目录。rejected 保留原版，eligible 允许另行确认评审。

## 冻结与裁决

真实模式在首次求解前承诺 12 个不同的随机 32 位种子，排除开发种子。只将序列摘要写入 experiment.json，原序列只驻留控制器内存。固定工程样例用 1 至 12 演练通过路径。P01 晋级、P02 故意返回损坏 JSON、P03 落败。P02 的 OpenEvolve 错误日志符合预期。这组结果没有模型参与。

只有至少两份有效补丁且最佳严格胜过开发基线，才写 freeze.json 锁住唯一赢家。无赢家或有效次数不足时留出继续封存。冻结后按承诺对基线和赢家各跑一次，同实例、同求解种子、同预算。decision.holdout 包含 seeds、baseline、candidate、wins、ties、losses、worst（最差实例 ID）。全部可行、每例均未增车、汇总严格改善、候选回归通过才允许评审。比较按车次再距离，距离差小于 1e-7 留旧版。小样本只说明该次实验。

## 离线审计与保留

复制完整目录并保留原基线 Git 对象。在兼容的更新提交上可运行 `verify(root, folder)`，成功时返回同一 snapshot。它从基线与本机已登记场景文件重建隔离副本，重建请求、规则、每份补丁、开发成绩与反馈，按原种子复算已有留出裁决。无需模型、分离试写提交或联网。验证不会执行记录中的源码、重跑历史回归、重新选优或开封未使用的种子。执行故障和中断现场可 snapshot，材料不完整时 verify 拒绝。

保留 experiment.json、baseline.json、events.jsonl、candidates/Pxx/diff（相对亲本）、candidates/Pxx/patch（相对基线）、freeze.json、final.patch、decision.json 与 decision.sha256。未产生的文件无需补造。可另存 decision.sha256 作比对。摘要可检错，不能证明整套记录的作者身份。模型侧的认证、延迟和调用事实依赖原回执。

只有在原基线干净且确认完整补丁 SHA-256 后才调用 `review(root, folder, confirm=patchSha256)`。控制器重新验包，在分离副本应用补丁，运行 pytest、sh scripts/check.sh 和现有 Git 钩子，成功后新建 codex/review-加运行 ID 的本地分支。不会切换当前分支或合并。review.json 记录验证结果和新提交。撤回只针对明确确认、未被检出且未前移的该分支。

```sh
uv run --frozen python -m algo_rsi.cli review "$run" --confirm "$PATCH_SHA256"
uv run --frozen python -m algo_rsi.cli withdraw "$run" --confirm "$REVIEW_COMMIT"
```

自动化验收使用一次性项目与固定提案，避免在测试中递归调用正式门禁。评审应用与撤回另在一次性副本手动执行以上命令，核对分支父提交、完整 diff、撤回后分支消失、原 HEAD 和工作树不变。

```sh
uv run --frozen pytest -q tests/test_experiment.py tests/test_replay.py
sh scripts/check.sh
```
