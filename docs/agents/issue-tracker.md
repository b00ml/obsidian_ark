# Issue tracker: Local Markdown

任务和规格保存在本仓库的 `.scratch/`，该目录由 Git 忽略。

## 文件约定

- 每项功能一个目录：`.scratch/<feature-slug>/`。
- 功能规格：`.scratch/<feature-slug>/spec.md`。
- 实施任务：`.scratch/<feature-slug>/issues/<NN>-<slug>.md`，从 `01` 编号，每个任务一个文件。
- 任务顶部用 `Status:` 记录进度；讨论追加到 `## Comments`。
- 技能要求“发布到任务系统”时，在上述目录创建文件；要求获取任务时，读取对应文件。

## Wayfinder

- 探索地图：`.scratch/<effort>/map.md`，记录 Notes、Decisions-so-far 和 Fog。
- 子任务：`.scratch/<effort>/issues/<NN>-<slug>.md`。
- `Type:` 为 research、prototype、grilling 或 task；`Status:` 为 open、claimed 或 resolved。
- `Blocked by: NN, NN` 指定依赖；依赖全部 resolved 后才可开始。
- 按编号选择首个 open 且依赖已解决的任务，先保存 claimed，再开展工作。
- 完成后追加 `## Answer`，保存 resolved，并在地图中补充结论摘要和链接。
