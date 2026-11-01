# AstrBot 接入示例

让 QQ 里的 AstrBot 机器人使用同一个 Ark 知识库：问笔记、恢复和保存话题线程、发链接生成笔记。**状态：待验收**，没有人在真实的 AstrBot 上跑过，验收清单见 [docs/acceptance-astrbot.md](../../docs/acceptance-astrbot.md)。

本目录有三个文件：

- `mcp_server.json`：AstrBot 的 MCP 配置，三个 server。
- `persona.md`：人格提示词，由三个 Skill 的正文拼成。
- `build_persona.py`：重新生成 `persona.md`。

## 部署前提

- AstrBot 和 `ark serve` 在同一台机器上运行（同一台机器才能用 `127.0.0.1`，扩展也在这台机器上以子进程启动）。
- AstrBot 用源码部署，并且能在它的运行环境里执行 `uv`。
- 不开 Computer Use（`computer_use_runtime` 保持默认的 `none`）。QQ 机器人不应该拿到 shell 或文件读写工具，所以 Ark 的 Skill 不走 AstrBot 的原生 Skill（原生 Skill 只把名称、描述和路径放进提示词，模型要靠文件读取工具或 shell 才能读到正文，默认配置下读不到），而是把三个 Skill 的正文拼成人格提示词。

## 配置

1. 在知识库里 `ark init`，再在普通终端里启动 `ark serve --config <知识库>/ark.toml` 并保持运行（见仓库 README 的"接入 Claude Code"第 1、2 步）。
2. 在 AstrBot 的 MCP 服务器页面（WebUI）添加三个 server，内容取自 `mcp_server.json`：
   - `ark-core`：`transport` 为 `streamable_http`，`url` 为 `http://127.0.0.1:8650/mcp`，`headers` 里 `Authorization` 填 `Bearer ` 加知识库 `.env` 里 `ARK_TOKEN` 的值。AstrBot 的配置不会展开环境变量，token 只能直接填在 AstrBot 自己的配置里，不要把填了 token 的文件提交到仓库。
   - `ark-bili`、`ark-article`：stdio，`command` 为 `uv`，`args` 里的 `<本仓库>` 换成本仓库的绝对路径，`<知识库>` 换成知识库目录的绝对路径。B 站登录态（`BILI_SESSDATA`、`BILI_JCT`、`BILI_BUVID3`）只写在知识库的 `.env`，由 `--env-file` 读取，不要写进 AstrBot 配置。
3. 新建一个人格，系统提示词填 `persona.md` 的全文，并在它前面另起一行写明宿主名：`你的宿主名（所有写类调用的 host 参数）是 astrbot。`——Skill 正文里的示例宿主名是 `claude-code`，这一行不属于 `persona.md`，因为 `persona.md` 必须和 Skill 正文逐字一致。把这个人格设为 QQ 会话使用的人格。
4. 在 AstrBot 里确认三个 server 都已连接，工具列表里有 `ark-core` 的 `search`、`resume`、`checkpoint` 等，以及 `bili_meta`、`article_fetch` 等。

## 重新生成人格提示词

`persona.md` 是派生物，Skill 是唯一的真源。改了 `skills/ark-protocol`、`skills/ask`、`skills/summarize` 中任何一个的 `SKILL.md` 之后：

```
python examples/astrbot/build_persona.py
```

拼接规则：按 `ark-protocol`、`ask`、`summarize` 的顺序，各取去掉 frontmatter 的正文，之间空一行。`packages/ark-core/tests/test_host_examples.py` 检查 `persona.md` 与三份正文的拼接相同，任何一边单独改动时测试失败。然后把新的 `persona.md` 重新填进 AstrBot 的人格。

## 核对记录

2026-11 按 AstrBot master v4.29.4 源码核对（官方文档站点当时无法访问），实机验收时以当时的版本为准，不同的写进这里：

- MCP 客户端是 `mcp>=1.8,<2`，ark-core 是 `mcp>=2`；已实测用 `mcp` 1.x 的 `streamablehttp_client` 带 Bearer 头能连上 `ark serve`、列工具、调用 `search`。
- HTTP 配置支持 `headers`、`timeout`、`sse_read_timeout`、`session_read_timeout`（默认 60 秒）；工具调用超时 `tool_call_timeout` 默认 120 秒。`checkpoint` 单次调用 30 秒内完成，在这两个默认值以内；没有字幕的视频只启动转写、不在一次回复里等待。
- stdio 启动命令白名单：python、python3、py、node、npx、npm、pnpm、yarn、bun、bunx、deno、uv、uvx，可用环境变量 `ASTRBOT_MCP_STDIO_ALLOWED_COMMANDS` 覆盖；Python 不允许 `-c`。
- Skill 的加载方式见上面"部署前提"。
