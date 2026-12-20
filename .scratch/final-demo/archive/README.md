# 历史材料索引

唯一活动方案见 [演示决策稿](../../../docs/final-demo/README.md)。档案保留原时点结论，旧路径和旧范围不再作为开发指令。旧分支及其他会话的工作树均未合并、清理或改写。

| 来源 | 保留用途 |
|---|---|
| [vrptw-legacy.zip](vrptw-legacy.zip) | 迁移前的 VRPTW 代码快照、原设计、测试、静态算子试验 run.json。排除含模型会话信息的 with-agent.json。可独立复算 |
| 本仓 `a2f100c:.scratch/algo-rsi/evolution.md` | 选亲、反馈、搜索预算对照 |
| 本仓 `5f4fd9a:.scratch/algo-rsi/evaluation.md` | 独立评测和验收方法 |
| 本仓 `35c09b3:.scratch/algo-rsi/reuse.md` | 可复用的求解器和先例 |
| 本仓 `b893a39:PRODUCT.md`、`b893a39:ml/README.md` | 旧调度与 ML 工作。后续候选 `27f1afe` 不作为已验收基线 |
| [调研汇总](../research.md) | 关键会话定位、Gallery、Google 六个 Skill 与框架取舍。旧页面不纳入当前产品 |

本地 Git 材料用 `git show <提交>:<路径>` 直接查看。压缩归档 SHA-256 为 `82c37743d93d43af9f180d1e7be8935b636bbc7bb0e9627394da7e3b611338e2`。从项目根用 Node.js 24 在临时目录复算历史材料。

```sh
out=$(mktemp -d)
unzip -q .scratch/final-demo/archive/vrptw-legacy.zip -d "$out"
cd "$out"
node --test vrptw/tests/*.test.js
node vrptw/cli.js verify vrptw/evidence/run.json
```

2026-12-19 用 Node v24.22.1 解压验证，23 项通过。旧留出集 P04 为 52 车次 / 5046.97，强基线为 50 / 5061.74。裁决保留强基线。旧包不含现行项目门禁，包中旧 README 的整仓指令仅作历史参考。
