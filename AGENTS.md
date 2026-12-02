# Ark v2

### Frontend design

**任何涉及前端样式、组件或界面的改动，先读根目录 `DESIGN.md`**（4px 栅格、90:10 配色、禁嵌套卡片、`button.` 选择器卫生、优先复用 `packages/ark-ui/` 原语、真实浏览器渲染验收；禁止安装外部通用 UI Skill）。

## Agent skills

### Issue tracker

任务和规格使用本地 Markdown；处理任务前读取 `docs/agents/issue-tracker.md`。

### Tests

运行、修改或新增测试前读取 `docs/testing.md`（命令、并行与耗时都在那里）。

### Live vault

真实 vault（如 `E:\vibe_coding\ark-v2\accept-vault`）是**用户的数据目录**，不是代码仓库：里面常有未提交的笔记编辑，没有任何备份。只删除你明确创建的路径；`git checkout -- .`、`reset --hard`、`clean` 一律不用，它们会静默丢掉用户的改动。需要清理时先 `git status` 逐条看清楚，再只针对自己的文件下手。

### Windows 文本编辑

读写任何文本或源码文件一律使用 `read` / `edit` / `write` 工具（UTF-8 无 BOM）；shell 仅用于 git / pytest / npm 等命令执行。控制台打印的中文乱码**不等于文件损坏**——用 `read` 工具或显式 UTF-8 解码确认后再判断。

### Evals

提交前读 `docs/eval-loops.md`。门禁一条命令：`python evals/gate.py`（缺模型 key 时打印 SKIP 并退出 0，`--strict` 才算失败）。`git push` 前由钩子跑升格用例，先 `python scripts/install-git-hooks.py` 装一次。

### Domain docs

采用 single-context；探索领域或调整设计前读取 `docs/agents/domain.md`。

### Deploy & review

部署到已部署服务或交付审查前：读 `docs/agents/deploy-checklist.md`（后端改动 ⇒ 必须重启服务并核对启动行代码哈希；前端 ⇒ dist 替换 + 重载）与 `docs/agents/review-checklist.md`（两轴审查之外的常见漏项：跨层合同完整性、jsdom 盲区、插件路径语言、文档回写）。
