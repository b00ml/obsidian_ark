# AstrBot 验收清单

在 QQ + AstrBot 上手动验收 M1 的 AstrBot 接入，由人执行。**尚未验收**，没有人实际跑过之前，不要在 README 或 `docs/design.md` §10.2 里写"已支持"。结果记在 `.scratch/m1-continue-and-collect/issues/11-astrbot-integration.md` 的 Comments 末尾，不改票的 Status。

## 规则

- 对知识库的读写只能经 AstrBot 里的 `ark-core` 工具，不手动改验收知识库里的文件；`git log`、`git status`、`ls` 只读核对。
- 某一步失败就如实记下现象和报错原文，继续做不依赖它的步骤，不要重试到成功。
- 示例文件 `examples/astrbot/mcp_server.json` 只复制不改；填了 token 的配置只留在 AstrBot 里。

## 准备

1. 验收知识库：`ark init`，`.env` 里按需放 B 站登录态（`BILI_SESSDATA`、`BILI_JCT`、`BILI_BUVID3`）。有字幕和没有字幕的 B 站视频链接各一条，公众号文章链接一条，都准备好。
2. 在普通终端里启动 Core 并保持运行：`ark serve --config <知识库>/ark.toml`。
3. AstrBot 与 Core 在同一台机器、源码部署，Computer Use 保持关闭。按 [examples/astrbot/README.md](../examples/astrbot/README.md) 添加 `ark-core` 这一个 MCP server、新建人格并填入 `persona.md`。
4. 记录版本：AstrBot 版本（WebUI 的关于页或源码的版本号）、模型、`uv --version`。

## 预检

- [ ] `ark-core` 在 AstrBot 里显示已连接（`ark serve` 日志里两个采集扩展都已 started），工具列表含 `search`、`resume`、`checkpoint`、`bili_meta`、`bili_transcript`、`article_fetch`。HTTP 连不上时记下报错原文（`mcp` 客户端版本较旧，是核对过的风险点）。
- [ ] 核对当时 AstrBot 版本的 MCP 配置字段（`transport`、`url`、`headers`）、`session_read_timeout` 和 `tool_call_timeout` 默认值、Skill 加载方式，与 `examples/astrbot/README.md` 的"核对记录"不同的，写进示例并记入 Comments。
- [ ] `computer_use_runtime` 为默认的 `none`，机器人没有 shell 或文件读取工具。

## 步骤

- [ ] A1 问答：在 QQ 里问一个笔记里有答案的问题，回答里每个结论带真实存在的笔记路径。
- [ ] A2 采集 B 站链接：发一条有字幕的 B 站视频链接，生成 `收件箱/采集/` 下的一篇笔记，路径和提交号回到 QQ；`git log` 里提交信息为 `ark(astrbot): write 收件箱/采集/...`（`host` 为 `astrbot`）。
- [ ] A3 采集公众号链接：发一条公众号文章链接，同样生成笔记，路径和提交号回到 QQ。
- [ ] A4 恢复线程：先在 Claude Code 里保存一个线程（`checkpoint`），再在 QQ 里恢复它，看到的断点内容与保存的一致；在 QQ 里接着讨论后再保存一次（`checkpoint` 返回 `saved`），回到 Claude Code 能恢复到新的断点。
- [ ] A5 没有字幕的视频（可选）：`bili_transcribe_start` 之后该次回复结束，没有在一次回复里等待；稍后问进度，调 `bili_transcribe_status`。
- [ ] 结果与 AstrBot 版本、模型名已记入票 11 的 Comments。

## 记录

```markdown
### <日期> AstrBot 验收
- 版本：AstrBot <版本>，模型 <模型名>，uv <版本>
- 预检：`ark-core` 连接 <通过/失败>，配置字段/超时/Skill 加载与示例 <一致/不一致：差异>
- A1 带引用提问：<通过/失败>。<引用的路径>
- A2 B 站链接：<通过/失败>。笔记 <路径>，提交 <提交号>
- A3 公众号链接：<通过/失败>。笔记 <路径>，提交 <提交号>
- A4 恢复并再保存线程：<通过/失败>。线程 <名称>，rev <保存前> -> <保存后>
- A5 无字幕两步转写：<通过/失败/未做>
- 失败或异常：<现象，报错原文，相关日志>
```

全部通过后，由人决定是否在 README 的"接入 AstrBot"和 `docs/design.md` §10.2 里把 AstrBot 标为已支持，并写上通过的版本；设计 §10.2 关于 AstrBot Skill 加载方式的说明也在此时回写。
