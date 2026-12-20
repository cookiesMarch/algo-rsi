# 首次真实请求

2026-12-19 07:11:39–07:11:42 UTC，运行 `8e7b80818f854adc900c4daa5da69f02`。
基线 `c75eb4c0892f2b68309fe32d0160199735f4bbdf`。P01 请求
`gpt-6.2-sol`，回执耗时 1925 ms，实际模型和用量未报告。事件流解析失败
（`invalid_events`），控制器以 `blocked` 停止，首批四次提案额度已消耗一次。
该轮无候选、试写、求解、分数或冻结记录。强基线已完成开发集评测，留出集保持封存。

保留原始实验、开发基线、脱敏事件、裁决与摘要；不打包运行锁文件。
`decision.sha256` 校验裁决内容，裁决内摘要覆盖其他结构化记录。
从仓库根目录复核，在已同步 uv 环境下执行。

```sh
uv run --frozen --offline python -m algo_rsi.cli verify evidence/failed-01
```

复核通过时返回 `blocked`、`invalid_events` 和 `attempts: 1`。
此处的复核检查这条失败记录及开发基线，不重新请求模型。
