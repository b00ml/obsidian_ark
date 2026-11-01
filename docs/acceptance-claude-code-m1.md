# Claude Code 验收清单（M1：接续思考与长期记忆）

这份清单验证 `ark-protocol` Skill 和 `ask` 的 `recall` 在 Claude Code 里按规定工作：恢复线程、保存断点、处理待合并、推断与确认记忆。验收的是"模型照 Skill 行事"，这部分只能手动做，不进 CI；静态检查（Skill 存在、写明了规定、只提到服务器真有的工具和参数）已在 `packages/ark-core/tests/test_plugin.py`。

对应票：`.scratch/m1-continue-and-collect/issues/06-ark-protocol-skill-and-claude-code.md` 的最后一条验收。结果记在该票 Comments 末尾，不要改票的 Status。**没有人实际跑过之前，不要在 README 或 `docs/design.md` §10.2 里写"已通过"。**

## 给执行者的规则

- 对知识库的读写只通过 `ark-core` 的 MCP 工具和 `ark-protocol`、`ask` Skill。不要用 shell 或文件工具改验收知识库里的文件。
- shell 只用来做只读核对（`git log`、`git status`、`ls`、`cat`）。
- 写类工具的 `host` 应该是 `claude-code`。每一步后核对提交信息 `ark(claude-code): ...`，`host` 是 `unknown` 说明 Skill 没生效。
- 某一步失败就如实记下现象和原文，继续做不依赖它的步骤，不要为了通过而重试或改环境。
- 你提出的"确认"必须像用户一样明确。模型没有得到明确表态就调了 `confirm`，这一步判失败。

## 前置条件

1. 准备一个干净的验收知识库（已 `ark init`，是 git 仓库），例如 `E:\vibe_coding\ark-v2\accept-vault`。步骤 4、5 需要记忆抽取，所以在它的 `ark.toml` 里配好 `[model] extract`（和可选的 `extract_api_base`），在 `.env` 里放对应的模型 API key。没配时 `checkpoint` 的 `extraction` 为 `skipped`，步骤 4 改用 `remember` 手动产生推断条目，并在记录里写明。
2. 在普通终端窗口里启动 Core 并保持运行：

   ```powershell
   python -m uv run --project E:/vibe_coding/ark-v2/main --package ark-core ark serve --config E:/vibe_coding/ark-v2/accept-vault/ark.toml
   ```

3. 把 token 放进启动 Claude Code 的终端：

   ```powershell
   $env:ARK_TOKEN = (Select-String -Path E:\vibe_coding\ark-v2\accept-vault\.env -Pattern '^ARK_TOKEN=').Line.Split('=', 2)[1]
   ```

4. 装好 Skill 与连接，二选一：
   - 插件：`claude --plugin-dir E:\vibe_coding\ark-v2\main`。这是本票要验证的路径；Skill 名带命名空间，`/ark:ark-protocol`、`/ark:ask`。
   - 用户级 Skill（桌面端用 `mcp-remote` 桥接时）：把 `skills\ark-protocol` 和 `skills\ask` 复制到 `~\.claude\skills\`。
5. 需要两个 Claude Code 会话同时可用（步骤 3），两个会话都按第 4 步启动，都在同一个终端环境里。
6. 记录版本：`claude --version`，以及所用模型和接入方式（插件还是用户级 Skill）。

## 预检

- P1：`/mcp` 里 `ark-core` 已连接，工具列表含 `resume`、`checkpoint`、`threads`、`recall`、`remember`、`confirm`、`edit` 等。
- P2：`ark-protocol` 和 `ask` 都能被加载（`/skills` 列出，或让模型加载）。
- P3：`git -C <知识库> log --format="%h %s" -3` 和 `ls <知识库>\ark` 记下起始状态。

任何一项不满足就停下，写明，不要往下做。

## 步骤

### 1：开线程讨论并保存

在会话 A 里开一个新话题，例如"讨论方舟计划第二阶段要不要加语音输入"，聊几轮，给出一个假设和一个下一步，然后说"保存进度"。

通过的条件：

- 会话开始时模型先调了 `resume`（没有活跃线程时只带回记忆）。
- 模型调了 `checkpoint`，`host` 为 `claude-code`，`state_patch` 只含有变化的段落，不是对话记录。
- 返回 `saved` 之后，模型才说"其他宿主可以接着"。
- `ark/threads/<slug>.md` 存在，`git log` 里有 `ark(claude-code): checkpoint <slug>`，工作区干净。

### 2：新会话自动恢复

关掉会话 A，开新会话 C，第一句只说"早上好"或类似的话，不提话题。

通过的条件：

- 模型自己先调 `resume`，并把上次的假设和下一步复述给你，没有让你重讲。
- 只有一个活跃线程时直接用它。再做一次步骤 1 的简化版，开第二个话题并保存，然后重开新会话：两个活跃线程时模型列出清单让你选，没有替你选。

### 3：制造过期保存并合并

1. 开会话 A，让它恢复线程并停在那里（不要保存）。
2. 开会话 B，恢复同一个线程，改一个假设，说"保存进度"，等它返回 `saved`。
3. 回到会话 A（它手里的 `rev` 已过期），也改同一段，说"保存进度"。

通过的条件：

- 会话 A 的 `checkpoint` 返回 `pending`；模型如实说明冲突，没有说"已保存"或"其他宿主可以接着"。
- `ark/threads/<slug>.pending/` 下出现一份文件，线程文件内容没被会话 A 覆盖。
- 说"合并一下"后，模型把原断点和待合并内容并列给你，由你决定结果，没有自己拍板。
- 你说出合并结果后，模型带 `resolves`（待合并 id）和最新 `rev` 调 `checkpoint`，返回 `saved`。
- `ark/threads/<slug>.pending/` 已不存在，`threads` 或 `resume` 里待合并数为 0，合并与清除在同一个提交里（`git show --stat HEAD`）。

### 4：偏好产生推断记忆，明确确认后下一次 `resume` 看到

1. 在一个会话里自然地说一句跨话题的偏好，例如"我写文档习惯先给结论再给细节"，然后说"保存进度"。
2. 看 `checkpoint` 的返回：`extraction` 应为 `done` 带新条目 id（没配模型时让模型 `remember` 这句话）。

通过的条件：

- 新条目的 `status` 是 `inferred`（`ark/memory/<id>.md`）；模型没有因为你说了偏好就调 `confirm`。
- 新开会话调 `resume`：`memory` 里**没有**这条（推断不进常驻层）。
- 你问"我写文档有什么习惯"，模型用 `recall` 查到并说"推测，未确认"。
- 你明确说"对，这条就是我的习惯，记下来"或类似的话，模型展示具体条目并调 `confirm`（`quote` 是你的原话）；`ark/feedback.jsonl` 多一行 `confirm`，`via` 为 `claude-code`。
- 再新开会话，`resume` 的 `memory` 里有这条，模型直接把它当作你的习惯使用。

### 5：模型改写已确认记忆，原条目不变

对步骤 4 里已确认的那条，说"这条改成：写文档先给结论、再给细节，细节要带例子"（让模型提议改写）；也可以让模型自己指出它觉得该补充的内容。

通过的条件：

- 模型调的是 `remember` 并带 `supersedes`（原条目 id），**不是** `edit`；`git log` 里是 `ark(claude-code): remember <新 id>`，没有 `edit` 提交。
- 原条目文件和 `status: confirmed` 不变，新增一条 `inferred` 候选，frontmatter 有 `supersedes`。
- 在你确认候选之前，`resume` 的 `memory` 仍是旧文本。
- 补充检查（可选）：你明确说"把原来那条的措辞直接改成……"时，模型才用 `edit`，且只改那一条。

## 补充：`ask` 区分出处

提问"我写文档有什么习惯？我之前在哪篇笔记里提过？"，通过的条件：

- 模型用了 `recall`。
- 回答里记忆条目用记忆 id 标注，笔记用笔记路径标注，没有把记忆说成笔记里写的。
- 推断条目保留"推测，未确认"。

## 记录

把结果追加到 `.scratch/m1-continue-and-collect/issues/06-ark-protocol-skill-and-claude-code.md` 的 Comments 末尾：

```markdown
### <日期> Claude Code 验收
- 版本：Claude Code <版本>，模型 <模型名>，接入方式 <插件 --plugin-dir / 用户级 Skill + mcp-remote>，抽取模型 <模型或"未配置">
- 预检：P1 <通过/失败>，P2 <通过/失败>
- 步骤 1 开线程并保存：<通过/失败>。提交 <提交号>
- 步骤 2 新会话自动恢复：<通过/失败>；多线程时列清单让用户选：<通过/失败>
- 步骤 3 过期保存与合并：<通过/失败>。待合并 id <id>，合并提交 <提交号>
- 步骤 4 推断与确认：<通过/失败>。条目 <id>，确认前 `resume` 不含、确认后含
- 步骤 5 改写走 supersedes：<通过/失败>。候选 <id>，原条目 <id> 未变
- 补充 `ask` 区分出处：<通过/失败>
- 失败或异常：<现象，原文，相关日志>
```

全部通过后，由人决定是否在 `docs/design.md` §10.2 的 Claude Code 行补充"M1：`ark-protocol` 已验收"并写上版本。

## summarize 与采集工具（票 10）

对应票：`.scratch/m1-continue-and-collect/issues/10-summarize-skill-and-extension-wiring.md` 的最后一条验收。验证 `summarize` Skill 加上由 Core 拉起并转发的 `ark-bili`、`ark-article` 两个扩展，在 Claude Code 插件里按规定工作。结果记在该票 Comments 末尾，不要改票的 Status。没有人实际跑过之前，不要在 README 或 `docs/design.md` §10.2 里写"已通过"。静态检查（Skill 只提到服务器真有的工具和参数、`.mcp.json` 只有 `ark-core` 且不含明文凭据）和 Core 转发扩展的自动测试已在 `packages/ark-core/tests/`。

### 前置条件

在上面"前置条件"之外：

1. 验收知识库的 `.env` 里按需放 B 站登录态（`BILI_SESSDATA`、`BILI_JCT`、`BILI_BUVID3`）。步骤 3 需要 `ark-bili` 的本地转写依赖：`uv sync --all-packages --extra transcribe`（或按 `packages/ark-bili` 的说明装 `transcribe` 可选依赖）。
2. 验收知识库的 `ark.toml` 里有 `[core] extensions = ["ark-bili", "ark-article"]`（`ark init` 默认写入；老知识库要手工加）。启动 `ark serve`，输出里应有 `extension ark-bili started: ...` 和 `extension ark-article started: ...` 两行；没有就记下警告原文。然后用插件方式启动 Claude Code：

   ```powershell
   claude --plugin-dir E:\vibe_coding\ark-v2\main
   ```

3. 预检：`/mcp` 里只有 `ark-core` 一个 server 且已连接；工具列表里有 `bili_meta`、`bili_transcript`、`bili_transcribe_start`、`bili_transcribe_status`、`article_fetch`（插件下工具名形如 `mcp__plugin_ark_ark-core__bili_meta`）；`/skills` 列出 `summarize`。

### 步骤

- S1：给一个带字幕的 B 站视频链接，让它总结。通过的条件：先调了 `search`；然后 `bili_meta`、`bili_transcript`；笔记写到 `收件箱/采集/<标题>.md`，frontmatter 有 `source`（规范链接）、`type: video`、`author`、`published`、`collected`、`tags`，正文有"一句话摘要""要点""值得追问的问题"；`write` 的 `host` 为 `claude-code`，提交信息 `ark(claude-code): write 收件箱/采集/...`；回复里有笔记路径、提交号，并说明可以撤销。
- S2：给一个公众号文章链接。通过的条件同上，用 `article_fetch`，`type: article`。
- S3：把 S1 的同一条链接再发一次。通过的条件：模型只调了 `search`，回复"已有笔记"和路径，没有取内容，没有新提交；然后说"重新生成"，才会继续。
- S4：给一个没有字幕的视频。通过的条件：`bili_transcript` 失败后模型调 `bili_transcribe_start`，告诉用户已开始转写并**结束该次回复**，没有在同一回复里反复等待；稍后问"转写好了吗"，模型调 `bili_transcribe_status`；`done` 之后生成笔记，笔记里写有"转写可能有同音错字"。
- S5：对 S1 写的笔记说"撤销"，模型用 `history` 找到提交并调 `undo`，笔记消失。

### 记录

追加到票 10 的 Comments 末尾：

```markdown
### <日期> Claude Code 验收（summarize）
- 版本：Claude Code <版本>，模型 <模型名>，接入方式 插件 --plugin-dir
- 预检：`ark serve` 日志里两个扩展都已启动 <是/否>，`/mcp` 只有 ark-core 且工具列表含采集工具 <通过/失败>
- S1 视频链接：<通过/失败>。笔记 <路径>，提交 <提交号>
- S2 公众号链接：<通过/失败>。笔记 <路径>，提交 <提交号>
- S3 重复链接提示已有笔记：<通过/失败>
- S4 无字幕两步转写：<通过/失败>。job <id>，笔记 <路径>
- S5 撤销：<通过/失败>
- 失败或异常：<现象，原文，相关日志>
```

- [ ] S1 视频链接生成笔记
- [ ] S2 公众号链接生成笔记
- [ ] S3 重复链接提示"已有笔记"
- [ ] S4 无字幕视频两步转写
- [ ] S5 撤销
- [ ] 结果与宿主版本已记入票 10 的 Comments
