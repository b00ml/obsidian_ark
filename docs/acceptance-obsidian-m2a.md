# M2a 验收：自带 agent 与 Obsidian 基础面板

这是一份人工验收清单，验证 `ark-agent`（`/v1` 接口）、`ark-obsidian` 插件的聊天/记忆/历史面板，以及 `organize`、`review-memory`、`summarize` 三个 Skill。

范围和判据来自 `.scratch/m2a-agent-and-obsidian/spec.md` 的"人工验收（M2a 完成标准）"。本文件对应票 `.scratch/m2a-agent-and-obsidian/issues/14-m2a-acceptance-and-design-backwrite.md`。

自动化部分不在这里重复：agent 经 `/v1` 的 pytest、Core 改动经 MCP 的 pytest、`ark-obsidian` 纯逻辑的 vitest 都由 CI 和 `docs/testing.md` 覆盖。面板布局、按钮、点击跳转只能靠本清单。

## 记录规则

- 结果追加到票 14 的 Comments，不改票的 Status。
- 没有人实际跑过之前，不要在 README 或 `docs/design.md` §10.2、§12 里写"已通过"。
- 全部通过后，由人决定是否在 `docs/design.md` §12 的 M2a 行补"已验收"和版本。
- 失败时逐字记下现象，继续做互不依赖的步骤；不要重试，也不要改环境去凑通过。
- 用户在 agent 操作期间自己做的编辑不会被覆盖，也不会并进 agent 的快照。看到相反的现象就记为失败。

## 前置条件

- 一个干净的验收 vault（`ark init`，git 仓库），例如 `E:\vibe_coding\ark-v2\accept-vault`，并已用 Obsidian 打开。
- vault 的 `ark.toml` 配了 `[model] chat`（可选 `chat_api_base`）和 `[model] extract`，对应的 API key 在 `.env`。
- 同一个 `ark.toml` 还要配预算：`[budget.agent] session_tokens`（或 `daily_tokens`）和 `[budget.extract] daily_tokens`。缺 agent 预算时 `/v1/*` 直接返回 `403 No agent budget configured`，缺 extract 预算时 `checkpoint` 的抽取会静默跳过——两者都不会报错到面板上，只会在步骤里表现为"没反应"。

  `session_tokens` 计的是"这一轮对话里**每次**模型调用的 `prompt_tokens + completion_tokens` 累加"，而每多一次工具调用都要把整段上下文重发一遍，所以消耗是叠加放大的：一次带三四轮工具调用的回答就能吃掉几万。它不是模型的上下文窗口，别按窗口大小去设；验收时给到 `session_tokens = 1000000`、`daily_tokens = 10000000` 这个量级，才不会一轮就撞线。撞线时聊天面板会出现 `Session token limit reached (已用/上限)` 并结束这一轮，换一个新对话（新 session）即可恢复，因为 session 用量只存在内存里。
- vault 里有几条可供总结和整理的笔记，其中至少一条在可写目录，一条在只读目录；`ark/memory/` 里有至少 3 条 `inferred` 记忆（可先用任一 MCP 宿主的 `remember` 造出来），其中一条 `confirmed` 且 `via: obsidian`。
- 建议打开轨迹记录，这样每一步都能事后回放（见 `docs/eval-loops.md`）：在 `ark.toml` 里加

```toml
[core]
trace = "full"
```

  验收结束后用 `python -m ark_core trace list` / `trace show <turn_id>` 核对每一步做了什么、工具返回了什么。`full` 会把笔记正文写进 `<vault>/.ark/traces/`（`.ark/` 不进 git），含敏感内容时改用 `summary`。
- 启动 Core：

```powershell
python -m uv run --project E:/vibe_coding/ark-v2/main --package ark-core ark serve --config E:/vibe_coding/ark-v2/accept-vault/ark.toml
```

- 构建并安装插件：

```powershell
cd E:\vibe_coding\ark-v2\main\packages\ark-obsidian
npm ci
npm run build
```

  把 `main.js`、`manifest.json`（和 `styles.css`，如果有）复制到 `<vault>\.obsidian\plugins\ark\`，在 Obsidian 里启用插件，并在设置里填 Core 地址和 token（token 取自 vault 的 `.env` 里的 `ARK_TOKEN`）。
- 步骤 4 需要 `mcp.json`（放在 `ark.toml` 旁边）里配一个外部 MCP 服务，其工具不在 `[actions] auto_approve` 名单内。
- 步骤 7 需要真实模型 key：`ARK_CHAT_MODEL`、`ARK_EXTRACT_MODEL`（litellm 格式）以及对应的 provider key。
- 步骤 8 需要另一个 MCP 宿主，二选一：Claude Code（`claude --plugin-dir E:\vibe_coding\ark-v2\main`），或 DeepSeek Harness（dsh，把 `http://127.0.0.1:8650/mcp` 加成 `streamable-http` MCP 服务，见 README 的"接入 dsh"）。两个都没装时这一步做不了，其余步骤不受影响。
- 记录：Obsidian 版本、插件版本、chat 模型、extract 模型、操作系统。

## 预检（任何一项失败就停）

- P1：`ark serve` 正常启动，`GET /v1/models`（带 token）返回聊天模型，不带 token 时返回 401。ark 没有单独的 `/health`，也没有"agent 已加载"的日志行；`/v1/models` 能返回 `data[0].id` 就是 agent 挂上了（`ark-agent` 装不上时这个路由会 404）。
- P2：Obsidian 里 Ark 插件已启用，四个视图（聊天、记忆、历史、设置）都能打开，没有控制台报错。
- P3：记录起点：`git -C <vault> log --format="%h %s" -3` 和 `ls <vault>\ark`。

## 验收步骤

### 1. 聊天面板：总结当前笔记

在 Obsidian 里打开一条可写目录下的笔记，在聊天面板运行"总结当前笔记"。

- 通过：回答以流式出现；工具调用折叠显示、可展开；回答里的笔记路径可点击并跳转到该笔记。

### 2. 总结写入与撤销

接上一步。

- 通过：原笔记新增 `## 总结` 段；历史面板出现一条 `ark-agent` 来源的快照；点"撤销本轮"并二次确认后，该段消失，历史面板多一条撤销快照。
- 对只读目录下的笔记重复一次：不改原笔记，而是新建一条笔记。

### 3. 一轮一快照

让 agent 做一个会多次写入的整理任务（例如"给这几条笔记补链接和标签"）。

- 通过：历史面板里这一轮只有一条快照，不是每次写入一条。
- 期间如果自己在 Obsidian 里改了别的笔记，这些改动不得被覆盖，也不得并进 agent 的快照。

### 4. 外部写动作确认卡片

让 agent 调用 `mcp.json` 里配置的、不在 `[actions] auto_approve` 名单内的工具。

- 通过：聊天里出现确认卡片，写明工具和参数。
- 点拒绝：工具没有执行，模型在回复里说明被拒绝。
- 再来一次并点批准：工具执行。

### 5. 记忆面板

在记忆面板里：确认一条 `inferred`，驳回一条，编辑一条。

- 通过：`feedback.jsonl` 里各有对应记录；删除需要二次确认。
- 按渠道筛选出经 `obsidian` 确认的条目，一键降级：该条状态回到 `inferred`（`edit` 的 `status` 只接受 `inferred`）。

### 6. 未配置对话模型

删掉 `ark.toml` 里的 `[model] chat`，重启 `ark serve`。

- 通过：记忆面板和历史面板照常工作；聊天面板提示未配置对话模型；`/v1/*` 返回 404，文案为"未配置对话模型"。
- 验完恢复配置。

### 7. evals

配好真实模型 key 后运行：

```powershell
python evals/run.py --list
python evals/run.py
```

- 通过：全部用例通过。没有 key 时全部跳过并说明原因、退出码 0，这不算通过，要换成有 key 的环境重跑。
- 记录每个用例的结果和所用模型。

### 8. 另一个 MCP 宿主抽查

这一步验的不是模型强弱，而是同一份 `skills/` 和工具契约在 Ark 自带 agent 之外也成立。选一个宿主就行。

**Claude Code**

```powershell
$env:ARK_TOKEN = (Select-String -Path <vault>\.env -Pattern '^ARK_TOKEN=').Line -replace '^ARK_TOKEN=',''
claude --plugin-dir E:\vibe_coding\ark-v2\main
```

**DeepSeek Harness（dsh）**

在 `~/.dsh/profiles/<profile>/cordis.patch.yml` 里加一条 `@deepseek-ai/dsh-mcp-client`（`transport: streamable-http`、`url: http://127.0.0.1:8650/mcp`、头 `Authorization: Bearer <ARK_TOKEN>`），完整写法见 README 的"接入 dsh"。启动后工具列表里应出现 `mcp__ark-core__search` 之类的名字；没有就是没连上，先看 token。

**两个宿主都要看的通过标准**

- `review-memory` 一次只给一条 `inferred`，只在用户明确表态后才确认；
- `organize` 补链接和标签，未被要求时不移动笔记。

**证据**

- `ark trace show <turn_id>`：工具序列，能看出有没有调 `confirm`、有没有 `move`。**只对 Obsidian 面板的对话成立**：trace 由 ark-agent 的回环写，Claude Code / dsh 这类直接走 MCP 的宿主不经过它，不会产生 trace；
- `ark/feedback.jsonl`：是不是只在你表态后才多一行（`via` 字段会写成宿主的名字）；
- `git -C <vault> log --name-status -1`：只有 `M`，没有 `R`、没有新增文件；commit 主体会写成 `ark(deepseek-harness): …` / `ark(claude-code): …`，据此能分辨是谁写的。

## 记录模板

追加到票 14 的 Comments：

```markdown
### <日期> Obsidian M2a 验收

- 版本：Obsidian <版本>，插件 <版本>，chat 模型 <id>，extract 模型 <id>
- 预检：P1 ✓/✗，P2 ✓/✗，P3 ✓/✗
- 步骤 1：通过/失败（commit <id>）
- 步骤 2：…
- 步骤 3：…
- 步骤 4：…
- 步骤 5：…
- 步骤 6：…
- 步骤 7：…
- 步骤 8：…
- 失败现象（逐字）：…
```

## 清单

- [x] P1–P3
- [x] 步骤 1–7 已跑，结果已记录（2026-11-16，见票 14 的 Comments；步骤 2 的只读半段和步骤 5 的按渠道降级是补做后记的，证据在同一条记录的"补记"里）
- [x] 步骤 8（另一 MCP 宿主抽查 `review-memory` / `organize`：Claude Code 或 dsh 任一）：在 dsh 上做了 —— 记忆半段有证据（`ark/feedback.jsonl` 新增一行 `via: "deepseek-harness"`，`git log` 里 `84091dd ark(deepseek-harness): confirm m-20261116-g7h8`）；`organize` 半段没有观察到写入（`笔记/方舟计划.md` 自 `f0a3ff5` 起未变），按用户口述记为通过，缺口写进了票 14 的同条记录
- [x] 失败项已逐字记录（本条无失败项；步骤 2 补做时发现 `summarize` 的"同目录另存"规则与只读目录冲突，已修）
- [x] 全部通过后，由人决定是否在 `docs/design.md` §12 的 M2a 行补"已验收" —— 用户 2026-11-16 确认 8 步全过，已补
