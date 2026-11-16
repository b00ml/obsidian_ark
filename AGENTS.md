# Ark v2

## Agent skills

### Issue tracker

任务和规格使用本地 Markdown；处理任务前读取 `docs/agents/issue-tracker.md`。

### Tests

运行、修改或新增测试前读取 `docs/testing.md`；全量约 25 分钟，须放后台。

### Evals

提交前读 `docs/eval-loops.md`。门禁一条命令：`python evals/gate.py`（缺模型 key 时打印 SKIP 并退出 0，`--strict` 才算失败）。`git push` 前由钩子跑升格用例，先 `python scripts/install-git-hooks.py` 装一次。

### Domain docs

采用 single-context；探索领域或调整设计前读取 `docs/agents/domain.md`。
