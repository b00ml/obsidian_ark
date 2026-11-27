# Ark v2 使用指南

## 🚀 快速开始（无需命令行）

### 第一次使用（一次性准备）

#### 1. 构建插件
双击运行：
```
packages/ark-obsidian/build-plugin.bat
```
等待构建完成（会自动安装依赖并编译）。

#### 2. 安装插件到 Obsidian
- 复制整个 `packages/ark-obsidian` 文件夹
- 粘贴到你的 vault 的 `.obsidian/plugins/` 目录下
- 重命名为 `ark`（最终路径：`.obsidian/plugins/ark/`）
- 在 Obsidian 中：Settings → Community plugins → 启用 "Ark"

#### 3. 配置插件
在 Obsidian 的 Ark 插件设置中：
- **Server URL**: `http://127.0.0.1:8650`（默认值，不需要改）
- **Token**: 留空（本地使用不需要）
- **Model**: 在 `ark.toml` 中配置你的 LLM（见下方）

#### 4. 配置 LLM
编辑 vault 根目录的 `ark.toml`（如果没有就创建一个）：

```toml
[model]
# 使用 OpenAI
chat = "openai:gpt-4o"
api_key = "your-openai-api-key"

# 或者使用 Claude
# chat = "anthropic:claude-3-5-sonnet-20241022"
# api_key = "your-anthropic-api-key"

# 或者使用兼容 OpenAI API 的服务
# chat = "openai:model-name"
# chat_api_base = "https://your-api-endpoint.com/v1"
# api_key = "your-api-key"
```

### 每次使用

1. **启动服务器**：双击 `start-ark.bat`（保持窗口开着）
2. **使用 Obsidian**：打开 Obsidian，Ark 插件就能用了
3. **关闭**：用完后关闭服务器窗口

## 📚 功能说明

### Chat 面板
- 和 AI Agent 对话
- 实时流式响应
- Tool calls 自动折叠显示
- Confirmation cards（工具需要确认时）
- 点击笔记路径直接跳转

### Memory 面板
- 查看 vault 的记忆条目
- 确认/拒绝/编辑记忆
- 按 channel 过滤
- 批量降级（将 memory 转为 history）

### History 面板
- 查看 git 提交历史
- 按 channel 过滤

### 当前笔记命令
通过 Command Palette 或工具栏按钮：
- **Summarize current note**: 总结当前笔记（会在笔记末尾添加 `## 总结` section）
- **Organize current note**: 整理当前笔记（添加链接、调整结构）
- **Ask about current note**: 询问关于当前笔记的问题

## 🔧 高级配置

### 外部 MCP 服务器
如果需要额外的 MCP 工具，在 vault 根目录创建 `mcp.json`：

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/allowed/dir"]
    }
  }
}
```

### Budget 控制
在 `ark.toml` 中：

```toml
[budget.agent]
max_turns = 20           # 最多 20 轮对话
max_steps_per_turn = 20  # 每轮最多 20 个步骤
```

### Auto-approve 工具
某些工具可以自动批准，不需要确认：

```toml
[actions]
auto_approve = [
  "mcp__*__read_file",   # 所有 read_file 工具
  "mcp__*__list_*"       # 所有 list 开头的工具
]
```

### 单次工具调用超时
在 `ark.toml` 里限制单次工具调用能跑多久（秒，默认 120）：

```toml
[agent]
tool_timeout_seconds = 60
```

超时不等于失败：这次调用可能已经生效，也可能没有。只读工具可以放心用同样的参数重问；知识库写入会被记下已观测到的写入路径，并提示模型先用 `read` 核对真实文件，不会自动重放；外部写动作（外部 `mcp.json` 工具、经 Core 转发的外部写）一旦结果未知，本轮立即停止，请到目标系统人工核实后再决定是否重新发起。

一轮被打断（关闭面板、SSE 断连）时，这轮已经发生的库内写入仍会收束成一个可撤销快照。会话记录与运行轨迹里的 `stop_reason` 说明这轮为什么结束（`completed` / `cancelled` / `error` / `tool_indeterminate` / `max_steps_graceful` / `budget_exhausted`），`commit` 是那个快照；`ark trace show <turn_id>` 可以直接查到。

### 执行护栏（并发、防死循环与步数上限）
```toml
[agent]
max_steps = 12               # 一轮最多 12 步模型调用，默认 20
empty_search_threshold = 3   # 连续 3 次空检索后提示缩词/换标签，默认 3，设 0 关闭
```

- **只读并发**：一步里模型同时发出多个受信、免确认的 `read` 调用时（且工具组已挂载），它们会并发执行以缩短等待；事件与工具消息仍严格按模型给出的顺序回填。只要这一步里混入任何写入、需要确认的调用、外部 `mcp.json` 工具（即使命中 `auto_approve`）或本地元工具（加载 Skill、激活工具组），整批就退回严格串行。
- **重复只读短路**：同一轮里用完全相同的参数重复调用同一个只读工具，若旧结果仍在送模视图里可见、且期间没有发生写入，就直接返回纠偏提示而不重复执行。旧结果已失败、已被折叠成存根，或期间写入过时，重新读取是允许的。
- **空检索提示**：连续 `empty_search_threshold` 次检索零命中后，回执里会追加"把查询拆短、换标签或如实说明资料不足"的引导。
- **步数上限优雅收尾**：跑满 `max_steps` 时先查预算，允许就以无工具模式（不带任何工具 schema）再做一次流式生成，基于已获证据给出阶段性答复、标注出处与未核实项；预算不足时改为直接报告本轮已完成的阶段状态，不会丢弃已有记录。两种收尾都会写进 `stop_reason`。

## 🐛 故障排查

### 插件连接失败
- 检查 `start-ark.bat` 是否在运行
- 检查服务器地址是否是 `http://127.0.0.1:8650`
- 查看服务器窗口是否有错误信息

### Agent 不响应
- 检查 `ark.toml` 中的 API key 是否正确
- 检查是否配置了 `[model] chat`
- 查看服务器窗口的日志

### 工具调用失败
- 某些破坏性工具（如删除文件）需要用户确认
- 检查 vault 是否是 git 仓库（某些功能需要 git）
- 查看 Obsidian 控制台（Ctrl+Shift+I）的错误信息

## 📖 更多文档
- [完整设计文档](docs/design.md)
- [测试指南](docs/testing.md)
- [术语表](GLOSSARY.md)
