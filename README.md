# Ark v2

个人跨设备、多源知识沉淀与持续思考复用系统。轻内核 + MCP 开放协议 + Git 事后回滚。

- 以 Obsidian vault 为唯一真源
- 可以独立使用（自带 agent 和 Obsidian 插件），也可以作为 MCP 服务给 Claude Code、AstrBot 等外部 Agent 调用
- 多个宿主共用同一套记忆和思考断点，换设备、换宿主都能接着想

当前阶段：设计。见 [docs/design.md](docs/design.md)。

## 运行测试

依赖 Python 3.12 和 [uv](https://docs.astral.sh/uv/)、git。在仓库根目录：

```
uv sync --all-packages
uv run pytest
```

每个测试在临时目录建一个带 git 仓库的知识库，以子进程启动真实的 `ark serve`（随机端口），用 MCP 客户端经 Streamable HTTP 调工具。夹具是 `packages/ark-core/tests/conftest.py` 里的 `ark_server`。

手动启动：在含 `ark.toml` 的目录运行 `uv run ark serve`，默认监听 `127.0.0.1:8650/mcp`，可在 `ark.toml` 的 `[core] listen` 里改。

## 接入 Claude Code

**状态：待验收。** 下面的示例在手动验收（提问并核对引用、资料不足时回答"没找到"、按要求写一篇笔记、撤销这次写入）通过之前，不标记为"已支持"。

本仓库根目录本身就是一个 Claude Code 插件：`.claude-plugin/plugin.json` 是清单，`.mcp.json` 连接本机 Core，`skills/ask/SKILL.md` 是所有宿主共用的 `ask` Skill。

依赖就绪后（已 `uv sync --all-packages`，已装 Claude Code，已有一个知识库目录），五步：

1. 在知识库目录运行 `ark init`，生成 `ark.toml` 和 `.env`（内含 `ARK_TOKEN`）。`ark` 在本仓库 `.venv` 里，也可用 `uv run --project <本仓库路径> ark init`。
2. 在知识库目录启动 Core 并保持运行：`ark serve --config <知识库>/ark.toml`。要开机常驻见 [docs/autostart.md](docs/autostart.md)。
3. 让 `ARK_TOKEN` 在启动 Claude Code 的环境里可见。Git Bash：`export ARK_TOKEN=$(grep '^ARK_TOKEN=' .env | cut -d= -f2)`；PowerShell：`$env:ARK_TOKEN = (Get-Content .env | Where-Object { $_ -like 'ARK_TOKEN=*' }).Substring(10)`。没设置时，Claude Code 会把字面的 `${ARK_TOKEN}` 当 token 发出，连接返回 401。
4. 在同一个终端运行 `claude --plugin-dir <本仓库路径>`。
5. 输入 `/mcp`，确认 `ark-core` 已连接，然后直接提问；也可以用 `/ark:ask` 显式触发。

### 核对依据

2026-10-31 对照 Claude Code 官方文档核对，本机 Claude Code 2.1.263：

- 清单路径与必填项：`.claude-plugin/plugin.json`，清单本身可省略，`name` 是唯一必填项；`skills/`、`.mcp.json` 放在插件根目录而不是 `.claude-plugin/` 里。[plugins-reference](https://code.claude.com/docs/en/plugins-reference)
- 插件内 MCP：根目录 `.mcp.json`，顶层键 `mcpServers`，HTTP 服务用 `"type": "http"`、`url`、`headers`；`url`、`headers` 支持 `${VAR}` 和 `${VAR:-default}`，未设置且无默认值时原样保留文本。`ARK_TOKEN` 不在被读作空值的凭据名单里。[mcp](https://code.claude.com/docs/en/mcp)
- 插件 Skill 命名空间：`/<插件名>:<skill 名>`，即 `/ark:ask`；插件 MCP 工具全名形如 `mcp__plugin_ark_ark-core__search`。[skills](https://code.claude.com/docs/en/skills)、[mcp](https://code.claude.com/docs/en/mcp)
- 本地加载：`claude --plugin-dir <目录>`，只对当前会话生效，不写入设置。[plugins/create](https://code.claude.com/docs/en/plugins/create)
- 清单检查：`claude plugin validate .`（通过，只对缺少 version、description、author 给出警告，这些都是可选项）。
