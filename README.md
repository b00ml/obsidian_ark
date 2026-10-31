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
