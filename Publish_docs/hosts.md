# 多宿主接入指南

`ark serve` 通过单一 `/mcp`（Streamable HTTP + Bearer Token）入口向外部宿主暴露知识库读写、检索、记忆断点与 Ark 插件能力（含 `ark-bili` / `ark-article` 采集扩展）。所有外部宿主共享同一套知识库与记忆脉络，可随时切换设备或工具继续思考。

> 接入前请确保已完成 [人类安装指南](install-human.md) 第 1–3 步：`ark init` 已执行且 `ark serve` 正在运行。

---

## 接入 Claude Code

**状态：已支持（MCP 接入）。** 2026-11-01 已在 Claude Code 完成四步实机验收（提问并核对引用、资料不足时回答“没找到”、写笔记、撤销写入）。

本仓库根目录本身就是一个 Claude Code 插件（[`.claude-plugin/plugin.json`](../.claude-plugin/plugin.json) + [`.mcp.json`](../.mcp.json) + [`skills/`](../skills/)）：

1. 确保 `ark serve --config <知识库>/ark.toml` 正在运行。
2. 在启动 Claude Code 的终端导出 `ARK_TOKEN`（来自知识库 `.env`）：
   - **Bash / Git Bash**：`export ARK_TOKEN=$(grep '^ARK_TOKEN=' <知识库>/.env | cut -d= -f2)`
   - **PowerShell**：`$env:ARK_TOKEN = (Get-Content <知识库>\.env | Where-Object { $_ -like 'ARK_TOKEN=*' }).Substring(10)`
3. 在仓库根目录运行：`claude --plugin-dir <本仓库路径>`。
4. 在 Claude Code 中输入 `/mcp` 确认 `ark-core` 已连接，然后直接提问，或用 `/ark:ask` 显式触发。

---

## 接入 dsh

**状态：已支持（MCP 接入）。** 2026-11-01 经 dsh（DeepSeek Harness）完成四步实机验收。

示例配置位于 [`examples/dsh/cordis.patch.yml`](../examples/dsh/cordis.patch.yml)：

1. 保持 `ark serve` 运行，并在启动 dsh 的终端中导出 `ARK_TOKEN`。
2. 将 `examples/dsh/cordis.patch.yml` 中的 `mcp-ark-core` 条目并入 `$DSH_HOME/profiles/<profile>/cordis.patch.yml`（或启动时传入 `--patch examples/dsh/cordis.patch.yml`）。
   - **注意**：`reconnect` 必须是对象（`reconnect: { enabled: true }`），不能写成布尔值 `reconnect: true`，否则配置校验会直接失败导致插件装配不出来。
   - 可运行 `node examples/dsh/check-config.mjs` 校验示例格式。
3. 复制共享 Skill：将 `skills/ask`（以及可选的 `skills/summarize`）复制到 `~/.agents/skills/`。
4. 启动后工具名形如 `mcp__ark-core__search`。

---

## 接入 AstrBot

**状态：个人 QQ 私聊已通过实机验收（2026-11-23，AstrBot Desktop v4.29.4）。** 此结论限个人 QQ 私聊白名单隔离配置，不代表群聊或其他版本。

完整部署与安全隔离步骤见 [`examples/astrbot/README.md`](../examples/astrbot/README.md)：
- 同机 AstrBot 通过单个 Streamable HTTP MCP 连接直连 `http://127.0.0.1:8650/mcp`（示例配置见 [`examples/astrbot/mcp_server.json`](../examples/astrbot/mcp_server.json)）；
- 人格由共享 Skill 生成（[`examples/astrbot/persona.md`](../examples/astrbot/persona.md)），可在获准的 QQ 私聊中使用笔记问答、`collect` 采集（直接丢文章或 B 站链接）与 `tasks` 任务管理；
- **安全前提**：务必先完成白名单拦截预检，确保非白名单账号与群聊被彻底拦截后再连接个人 Vault。

---

## 接入 Codex

**状态：已跳过，未验收。** 作者暂无 Codex 实机环境，示例配置未做实机验证，暂不标记为“已支持”。欢迎社区按下方“Codex 与 dsh 的手动验收”流程跑通并反馈。

示例配置位于 [`examples/codex/config.toml`](../examples/codex/config.toml)：

1. 把示例中的 `[mcp_servers.ark-core]` 并入 `~/.codex/config.toml`，或执行：
   ```bash
   codex mcp add ark-core --url http://127.0.0.1:8650/mcp --bearer-token-env-var ARK_TOKEN
   ```
2. 在启动 Codex 的终端中导出 `ARK_TOKEN` 环境变量。
3. 将 `skills/ask` 复制到 `~/.agents/skills/ask`。
4. 在知识库目录运行 `codex`，通过 `/mcp` 与 `/skills` 确认就绪。

---

## Codex 与 dsh 的手动验收

Claude Code、dsh 两个宿主通过基础四步验收并记录版本，是首次公开发布的前提（两者已于 2026-11-01 通过）；Codex 尚待社区实机验证：

1. 提一个知识库里有答案的问题，回答中每个结论都标注真实存在的笔记路径；
2. 提一个知识库里没有答案的问题，回答“没找到”，不编造；
3. 让它写一篇新笔记，确认落盘并在 `git log` 留下提交 `ark(<host>): write <路径>`；
4. 让它撤销这次写入，确认笔记恢复原状且 `git log` 记录了撤销提交；
5. 验收记录需写明宿主版本、日期、四步结果与必要的 Comments。
