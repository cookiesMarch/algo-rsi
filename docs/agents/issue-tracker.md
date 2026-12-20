# 工单：本地 Markdown

- 每项工作一个目录：`.scratch/<feature-slug>/`。
- 规格写在 `spec.md`；每张实现工单单独写在 `issues/<NN>-<slug>.md`，编号从 `01` 起。用 `Blocked by: NN, NN` 标明依赖；讨论记录追加到 `## Comments`。
- 技能要求「发布」时，在上述位置创建 Markdown 文件；要求「获取」时，按路径或编号读取。跨仓目标与进度入口见根目录的 `AGENTS.md`。

Wayfinder 使用同目录下的 `map.md`。工单用 `Type:`（`research`、`prototype`、`grilling`、`task`）记录类型；从未认领且依赖已解决的工单中按编号选取。先写 `Status: claimed` 再开始；完成时在 `## Answer` 记录结果，标记 `Status: resolved`，并在 `map.md` 补上决策摘要与链接。
