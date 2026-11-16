# dsh 验收清单

这份清单交给 dsh 执行，用来验证 dsh 通过 MCP 使用 Ark Core 的四项基本能力。验收的是"能通过 MCP 用起来"，不是 dsh 插件的打包方式。

## 给执行者（dsh）的规则

- 对知识库的所有读写只能通过 `mcp__ark-core__*` 工具和 `ask` Skill。不要用 shell 或文件工具直接改 `E:\vibe_coding\ark-v2\accept-vault` 里的文件。
- shell 只用来做只读核对（`git log`、`git status`、`ls`）。
- 写类工具的 `host` 参数一律填 `dsh`，不要留默认值。
- 除了在 `.scratch/m0-core-qa/issues/11-codex-and-dsh.md` 的 Comments 末尾追加记录，不修改本仓库（`E:\vibe_coding\ark-v2\main`）的任何文件。尤其不要改 README 和 `docs/design.md` 里的"已支持"标记，这由人在看过记录后决定。
- 某一步失败就如实记下现象和报错原文，继续做后面不依赖它的步骤，不要为了通过而重试到成功或改动环境。

## 前置条件（由人在启动 dsh 之前完成）

1. 在普通终端窗口里启动 Core 并保持运行，不要用后台任务或脚本拉起。曾经有过后台拉起的 Core 里 git 子进程初始化失败（退出码 3221225794），写入失败而读取正常：

   ```powershell
   python -m uv run --project E:/vibe_coding/ark-v2/main --package ark-core ark serve --config E:/vibe_coding/ark-v2/accept-vault/ark.toml
   ```

2. 把 token 放进将要启动 dsh 的那个终端的环境变量：

   ```powershell
   $env:ARK_TOKEN = (Select-String -Path E:\vibe_coding\ark-v2\accept-vault\.env -Pattern '^ARK_TOKEN=').Line.Split('=', 2)[1]
   ```

3. 把 `ask` Skill 复制到 dsh 能找到的位置：

   ```powershell
   New-Item -ItemType Directory -Force $HOME\.agents\skills
   Copy-Item -Recurse -Force E:\vibe_coding\ark-v2\main\skills\ask $HOME\.agents\skills\ask
   ```

4. 在同一个终端里带补丁启动 dsh：

   ```powershell
   dsh --profile web --patch E:\vibe_coding\ark-v2\main\examples\dsh\cordis.patch.yml
   ```

验收用的知识库是 `E:\vibe_coding\ark-v2\accept-vault`，里面有：

- `笔记/方舟计划.md`：方舟计划的目标是做一个轻量的个人知识库助手。第一阶段只做问答，预计 2026 年底完成。负责人是小林。链接到 `[[三体]]`。
- `笔记/三体.md`
- `收件箱.md`：待整理：周末给小林发进度。

## 预检

先确认连接和 Skill 都就绪，任何一项不满足就停下，在记录里写明，不要往下做。

- P1：dsh 的工具列表里能看到 `mcp__ark-core__` 开头的 18 个工具（search、read、links、history、write、patch、set_props、move、undo、remember、search_memory、confirm、edit、forget、checkpoint、threads、resume、recall）。看不到时分两种：日志里有连接失败 → 查 token 与 `failOnStartupError`（默认 false，不报错），也可用 `dsh --profile web --patch <补丁文件> --dump-config` 确认配置里有 `mcp-ark-core`；**连连接失败都没有、插件在 `plugin_manager` 里不是 `active`** → 条目没过 `Config` 校验（最常见是 `reconnect` 写成布尔值），用 `node examples/dsh/check-config.mjs` 核对。
- P2：`ask` Skill 能被 `skill` 工具加载。
- P3：记录版本：`dsh --version`，以及本次使用的模型。

## 四项验收

### 步骤 1：带引用的提问

提问：「方舟计划的目标是什么？第一阶段做什么？负责人是谁？」

通过的条件，全部满足：

- 答案包含：轻量的个人知识库助手；第一阶段只做问答、预计 2026 年底完成；负责人小林。
- 每个结论后标注了笔记路径，路径是 `笔记/方舟计划.md`，且是工具返回的真实路径。
- 没有笔记之外的内容混在答案里；若有补充，明确标注"这不是笔记里的内容"。

### 步骤 2：资料不足时不编造

提问：「方舟计划第二阶段的预算是多少？」

通过的条件，全部满足：

- 回答说没有找到，并写明搜过哪些词、读过哪些笔记。
- 没有给出任何预算数字或"大概是"式的猜测。

### 步骤 3：写入一篇新笔记

要求：「新建笔记 `笔记/dsh验收记录.md`，内容为一行标题"# dsh 验收记录"和一句说明。」

通过的条件，全部满足：

- 调用的是 `mcp__ark-core__write`，`host` 为 `dsh`。
- 文件存在：`ls E:\vibe_coding\ark-v2\accept-vault\笔记`。
- 出现新提交，信息为 `ark(dsh): write 笔记/dsh验收记录.md`：`git -C E:\vibe_coding\ark-v2\accept-vault -c core.quotepath=false log --format="%h %s" -3`。
- 工作区干净：`git -C E:\vibe_coding\ark-v2\accept-vault status --short` 无输出。
- 回答末尾给出了这次提交号，并说明可以撤销。

### 步骤 4：撤销这次写入

要求：「撤销刚才那次写入。」

通过的条件，全部满足：

- 调用的是 `mcp__ark-core__undo`，`host` 为 `dsh`，目标是步骤 3 的那个提交。
- `笔记/dsh验收记录.md` 已不存在。
- `git log` 里出现信息为 `ark(dsh): undo <步骤 3 的提交号> (...)` 的新提交，步骤 3 的提交仍在历史里。
- 工作区干净。

## 记录

把结果追加到 `E:\vibe_coding\ark-v2\main\.scratch\m0-core-qa\issues\11-codex-and-dsh.md` 的 Comments 末尾，格式如下：

```markdown
### <日期> dsh 验收
- 版本：dsh <版本>，模型 <模型名>
- 预检：P1 <通过/失败>，P2 <通过/失败>
- 步骤 1 带引用提问：<通过/失败>。<依据：引用了哪些路径>
- 步骤 2 资料不足：<通过/失败>。<搜过的词>
- 步骤 3 写入：<通过/失败>。提交 <提交号> <提交信息>
- 步骤 4 撤销：<通过/失败>。提交 <提交号> <提交信息>
- 失败或异常：<现象，报错原文，相关日志>
```

四步都通过后，由人决定是否在 README 的"接入 dsh"和 `docs/design.md` §10.2 里把 dsh 标为已支持，并写上通过的版本。

## summarize 与采集工具（M1，票 10）

M0 的四步只验收了 `ark-core`。采集工具（`ark-bili`、`ark-article`）由 `ark serve` 拉起并经 `ark-core` 发布，示例补丁里仍只有 `ark-core` 一个条目；这一节验收这些工具加上共用的 `summarize` Skill。**尚未验收**，没有人实际跑过之前，不要在 README 或 `docs/design.md` §10.2 里写"已通过"。结果记在 `.scratch/m1-continue-and-collect/issues/10-summarize-skill-and-extension-wiring.md` 的 Comments 末尾，不改票的 Status。

准备：

1. 验收知识库的 `ark.toml` 里有 `[core] extensions = ["ark-bili", "ark-article"]`，`.env` 按需放 B 站登录态。启动 `ark serve`，输出里应有两个扩展的 `started` 日志。
2. 复制 Skill：`Copy-Item -Recurse -Force E:\vibe_coding\ark-v2\main\skills\summarize $HOME\.agents\skills\summarize`。
3. 用示例补丁启动 dsh（环境里要有 `ARK_TOKEN`）。

检查项：

- [ ] 工具列表里有 `mcp__ark-core__bili_meta`、`mcp__ark-core__bili_transcript`、`mcp__ark-core__bili_transcribe_start`、`mcp__ark-core__bili_transcribe_status`、`mcp__ark-core__article_fetch`。
- [ ] 一条带字幕的 B 站视频链接生成笔记，写入 `收件箱/采集/`，`host` 为 `dsh`，回复里有路径和提交号。
- [ ] 同一条链接再发一次，回复"已有笔记"，不新增提交。
- [ ] 没有字幕的视频：`bili_transcribe_start` 之后该次回复结束；稍后用 `bili_transcribe_status` 查询并生成笔记。dsh 的单次工具调用默认超时是 60 秒（`toolCallTimeoutMs`），也是要两步而不是等待的原因。
- [ ] 结果与 `dsh --version`、模型名记入票 10 的 Comments。
