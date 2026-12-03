# 配置参考

Ark 的配置分布在知识库（Vault）根目录的三份文件里：
- **`ark.toml`**：功能、模型、插件与安全策略（可参考 [`ark.toml.example`](../ark.toml.example)）；
- **`.env`**：所有密钥、API Key 与 `ARK_TOKEN`（可参考 [`.env.example`](../.env.example)，**严禁写进 `ark.toml`**）；
- **`mcp.json`**（可选）：挂载额外的外部 stdio MCP 服务器（可参考 [`mcp.json.example`](../mcp.json.example)）。

---

## 1. `ark.toml` 常用配置项

### 基础与服务监听（顶层 & `[core]`）

```toml
vault = "."
readonly = ["raw/"]

[core]
listen = "127.0.0.1:8650"
allowed_hosts = []
extensions = ["ark-bili", "ark-article"]
extension_start_timeout_seconds = 60.0
ai_exclude = []
trace = "summary"          # "off" | "summary" | "full"
trace_keep_last = 500
```

- `readonly`：禁止 AI 工具修改的目录前缀（默认 `["raw/"]`）。
- `ai_exclude`：AI 检索隐私阀门，命中的目录不进入索引（例如 `["私人", "日记/账本"]`）。
- `extensions`：随 `ark serve` 自动拉起的只读采集扩展子进程。若不需要某个扩展，从列表删掉即可。

### 模型与容灾（`[model]`）

```toml
[model]
chat = "deepseek/deepseek-chat"
# chat_api_base = "https://your-endpoint/v1"
# fast = "deepseek/deepseek-chat"
# deep = "deepseek/deepseek-reasoner"
# deep_reasoning_effort = "medium"
# extract = "deepseek/deepseek-chat"
# context_window = 64000
# fallbacks = ["openai/gpt-4o-mini", { model = "openai/gpt-4o", api_base = "https://..." }]
```

- `chat`：主对话模型（必填，否则 `/v1/*` 聊天端点返回 404）；
- `fast` / `deep`：可选档位，未配置时透明回退到 `chat`；
- `fallbacks`：流式前容灾候选链，主模型在发出任何业务分片前遇到 429/5xx/超时会按序切换。

### Ark 插件宿主（`[plugins]`）

```toml
[plugins]
enabled = ["tasks", "collect", "gardener"]
data_dir = "Ark 工作区"
```

- `enabled`：显式启用的内置 Ark 插件名单（修改后重启 `ark serve` 生效）；
- `data_dir`：插件在知识库内保存数据与模板的根目录（默认 `Ark 工作区`）。

### 用量预算（`[budget.agent]` / `[budget.extract]`，可选）

**默认不填 `[budget.agent]` 表示无限制**（系统仍会记录用量，但不做硬拦截）。如需限制单轮或单日消耗，可显式配置：

```toml
# [budget.agent]
# session_tokens = 200000
# daily_tokens = 2000000

# [budget.extract]
# daily_tokens = 50000
```

### 外部写确认与 Agent 护栏（`[actions]` & `[agent]`）

```toml
[actions]
auto_approve = []          # 例：["mcp__filesystem__read_file"]

[agent]
max_steps = 20
tool_timeout_seconds = 120
empty_search_threshold = 3
# compact_threshold_ratio = 0.75
```

- 外部 `mcp.json` 工具默认被归类为 `external_write`，每次调用都会在 Obsidian 面板弹出确认卡片；仅当你明确信任某个只读外部工具时，再把它加入 `auto_approve`。

---

## 2. `.env` 环境变量

`ark init` 会自动生成 `ARK_TOKEN`。模型密钥按 LiteLLM 约定放入 `.env`：

- DeepSeek：`DEEPSEEK_API_KEY=...`
- OpenAI / 兼容端点：`OPENAI_API_KEY=...`
- Anthropic：`ANTHROPIC_API_KEY=...`
- B 站采集登录态（可选）：`BILI_SESSDATA=...`、`BILI_JCT=...`、`BILI_BUVID3=...`

> **安全边界**：Core 仅把 `ARK_BILI_*` 与 `ARK_ARTICLE_*` 环境变量传递给对应采集子进程，模型密钥与 `ARK_TOKEN` 绝不会透传给扩展。

---

## 3. 可选本地转写依赖（`ark-bili`）

若需要转写没有自带字幕的 B 站视频，在仓库根目录安装 `transcribe` 可选依赖组：

```bash
uv sync --all-packages --extra transcribe
```

---

## 4. 常用 CLI 维护命令

```bash
ark doctor --config <vault>/ark.toml --probe   # 离线体检 + 实时模型探针
ark inspect tools --vault <vault>              # 查看活服务发布的全部工具与契约
ark trace list --vault <vault>                 # 列出最近运行轨迹
ark trace show <turn_id> --vault <vault>       # 回放单轮完整模型与工具轨迹
ark sessions list --vault <vault>              # 列出已保存的对话会话
```
