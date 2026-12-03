# INSTALL-FOR-AGENT — Ark v2 自动安装协议

> **一键触发 Prompt（直接复制发送给你的 Claude Code / Cursor / Codex / DSH）**：
> ```text
> 请阅读本仓库根目录的 INSTALL-FOR-AGENT.md，严格按其中的步骤与安全红线，帮我把 Ark 后端服务和 Obsidian 插件安装并配置到我的本地知识库，全部验收通过后汇报结果。
> ```

本文档是面向 AI 编程助手的**确定性安装 SOP**。执行时必须严格遵守以下顺序、安全红线与验收断言，**禁止跳过校验或编造结果**。

---

## 1. 角色与前置交互（只问用户一次）

在执行任何写入或安装操作之前，先向用户**一次性确认**以下信息（如果用户在初始指令中已全部提供，则无需重复询问）：

1. **目标 Obsidian 知识库（Vault）的绝对路径**（必填，例如 `D:\Notes\MyVault` 或 `~/Documents/MyVault`）。
2. **模型提供商与 API Key 写入方式**（必填）：
   - 推荐使用 DeepSeek（`deepseek/deepseek-chat`），也支持 OpenAI、Anthropic 或任意 OpenAI 兼容端点；
   - 询问用户是**直接提供 API Key 让你写入 `<vault>/.env`**，还是**先由你在 `.env` 留空占位，用户自行填写后再通知你继续验收**。
3. **是否将 `ark-core` MCP 写入当前宿主配置**（可选，默认仅在用户同意时修改宿主全局配置，如 `~/.claude.json`、`~/.codex/config.toml` 或 `~/.dsh/profiles/...`）。

---

## 2. 跨平台环境探测

先在当前系统探测以下前置依赖（不要静默猜测）：

### Windows (PowerShell)
```powershell
python --version          # 必须 >= 3.12
python -m uv --version    # 或 uv --version
git --version
Test-Path "<VAULT_PATH>\.obsidian"
Get-NetTCPConnection -LocalPort 8650 -State Listen -ErrorAction SilentlyContinue
```

### macOS / Linux (Bash)
```bash
python3 --version         # 必须 >= 3.12
uv --version
git --version
test -d "<VAULT_PATH>/.obsidian"
lsof -i :8650 || ss -tlnp | grep 8650
```

**阻塞规则**：
- 若 `python` < 3.12、`uv` 或 `git` 缺失：立即停止并给出官方安装指引（`uv`: `pip install uv` 或官方安装脚本），不要擅自安装系统级软件。
- 若 `<VAULT_PATH>` 不存在或其中没有 `.obsidian/`：向用户确认路径是否正确（避免误把普通目录当成 Obsidian Vault）。
- 若 `8650` 端口已被占用：检查是否为已有的 `ark serve` 实例，若是其他服务占用则向用户确认改用其他端口（如 `127.0.0.1:8651`）。

---

## 3. 安全红线（强制约束）

1. **严禁破坏用户知识库数据**：`<VAULT_PATH>` 是用户的真实个人笔记目录。**绝对禁止**在 Vault 内执行 `git checkout -- .`、`git reset --hard`、`git clean` 或修改/删除用户已有的 Markdown 笔记。
2. **凭据隔离**：`ARK_TOKEN` 与所有模型 API Key **只能写入 `<VAULT_PATH>/.env`**，严禁写入 `ark.toml`、Obsidian 插件目录外的文件或仓库源码。
3. **禁止回显明文密钥**：在命令输出、摘要和最终汇报中，**绝对禁止打印任何 API Key 或 `ARK_TOKEN` 的明文**。
4. **安全追加 `.gitignore`**：`ark init` 会自动向 `<VAULT_PATH>/.gitignore` 追加 `.ark/` 和 `.env`；若需手动编辑，只能追加缺失行，严禁覆盖用户原有 `.gitignore`。
5. **保留已有插件设置**：部署 Obsidian 插件时，若 `<VAULT_PATH>/.obsidian/plugins/ark/data.json` 已存在，必须保留它，不要覆盖用户的历史配置。

---

## 4. 确定性安装步骤

设 `<REPO_ROOT>` 为本仓库根目录，`<VAULT_PATH>` 为用户知识库根目录。

### Step 1：同步仓库 Python 环境
在 `<REPO_ROOT>` 执行：
```bash
uv sync --all-packages
```
> 若 `uv` 不在 PATH 但可通过 `python -m uv` 调用，统一使用 `python -m uv`（Windows 常见）。

### Step 2：初始化 Vault
在 `<VAULT_PATH>` 执行（幂等操作，不会覆盖已有文件）：
```bash
uv run --project "<REPO_ROOT>" ark init
```
确认 `<VAULT_PATH>` 下已生成 `ark.toml`、`.env`（含 `ARK_TOKEN`）和 `.gitignore`（包含 `.ark/` 与 `.env`）。

### Step 3：写入 `ark.toml` 与 `.env`
1. **配置 `<VAULT_PATH>/ark.toml`**（若用户已有自定义 `ark.toml`，保留其已有配置，仅补齐缺失字段）：
   - 设置 `[model] chat = "<用户选定的模型>"`（默认 `"deepseek/deepseek-chat"`；若用自定义端点，补上 `chat_api_base`）；
   - 设置 `[plugins] enabled = ["tasks", "collect", "gardener"]` 与 `data_dir = "Ark 工作区"`；
   - **默认不写 `[budget.agent]`**（表示无限制；仅在用户明确要求限额时添加）。
   - 完整参考见 `<REPO_ROOT>/ark.toml.example`。
   - **Windows 编码提醒**：若通过 PowerShell 写入 `ark.toml`，请使用 UTF-8 **无 BOM** 编码（避免 PowerShell 5.1 `Set-Content -Encoding UTF8` 写入 BOM 导致 TOML 解析报错）。
2. **配置 `<VAULT_PATH>/.env`**：
   - 保留 `ark init` 生成的 `ARK_TOKEN=...`；
   - 追加或更新对应的模型 Key（例如 `DEEPSEEK_API_KEY=...`）。若用户选择自行填写，暂停并提示用户填好后回复你继续。

### Step 4：部署 Obsidian 插件（Release 优先，源码构建作离线回退）
目标目录：`<VAULT_PATH>/.obsidian/plugins/ark/`（若不存在则创建）。

- **首选方案（无需 Node.js）**：从 GitHub Release `v0.1.0` 下载并解压 `ark-obsidian-v0.1.0.zip`（或直接下载散装三件套 `main.js`、`manifest.json`、`styles.css`）到 `<VAULT_PATH>/.obsidian/plugins/ark/`：
  - `https://github.com/b00ml/obsidian_ark/releases/download/v0.1.0/ark-obsidian-v0.1.0.zip`
- **回退方案（仅当 GitHub 不可达或用户指定本地构建时）**：
  1. 检查 `node --version` 与 `npm --version`；
  2. 在 `<REPO_ROOT>/packages/ark-obsidian` 执行 `npm ci && npm run build`；
  3. 将 `dist/main.js`、`dist/manifest.json`、`dist/styles.css` 复制到 `<VAULT_PATH>/.obsidian/plugins/ark/`。

### Step 5：离线体检与模型连通探测
在 `<REPO_ROOT>` 执行：
```bash
uv run --project "<REPO_ROOT>" ark doctor --config "<VAULT_PATH>/ark.toml" --probe
```
必须返回退出码 `0`，且输出中 `config`、`vault`、`token`、`chat` 均为 `OK`（无 `FAIL`）。

### Step 6：拉起 `ark serve` 常驻服务
`ark serve` 是前台进程，必须在独立的后台进程/窗口中启动（不要阻塞当前 Agent 会话）：
```bash
uv run --project "<REPO_ROOT>" ark serve --config "<VAULT_PATH>/ark.toml"
```
等待服务就绪（端口 `8650` 开始监听，通常 2–5 秒）。

---

## 5. 自动验收断言（全部通过才允许汇报成功）

执行以下 4 项验证，**全部通过后**方可向用户报告安装完成：

1. **断言 1 · 离线与模型探针**：`ark doctor --config "<VAULT_PATH>/ark.toml" --probe` 退出码为 `0`。
2. **断言 2 · HTTP API 与鉴权就绪**：读取 `<VAULT_PATH>/.env` 中的 `ARK_TOKEN`（仅在脚本变量中使用，禁止打印），请求 `GET http://127.0.0.1:8650/v1/models`（Header: `Authorization: Bearer <ARK_TOKEN>`），确认返回 HTTP `200` 且响应中包含所配置的模型。
3. **断言 3 · MCP 与插件宿主工具注册**：执行
   ```bash
   uv run --project "<REPO_ROOT>" ark inspect tools --vault "<VAULT_PATH>"
   ```
   确认输出中包含核心工具（如 `search`、`read`、`write`）、采集扩展工具（`article_fetch`、`bili_meta` 等）以及已启用的插件工具（`tasks_*`、`collect_*`；注：`gardener` 通过后台异步作业与工作台 HTTP 接口运行，不暴露 `gardener_*` 工具）。
4. **断言 4 · Obsidian 插件产物完整**：确认 `<VAULT_PATH>/.obsidian/plugins/ark/` 下 `main.js`、`manifest.json`、`styles.css` 三个文件均存在且大小大于 `0`。

---

## 6. 标准交接报告模板

全部断言通过后，按以下格式向用户汇报（**严禁包含任何明文密钥或 Token**）：

- **服务状态**：`ark serve` 已在后台运行，监听 `http://127.0.0.1:8650`（配置文件：`<VAULT_PATH>/ark.toml`）。
- **已启用能力**：模型 `<chat_model>` 探测通过；Ark 插件已启用 `tasks`、`collect`、`gardener`；采集扩展已启用 `ark-bili`、`ark-article`。
- **Obsidian 内最后两步操作**：
  1. 打开 Obsidian 桌面版 → `Settings` → `Community plugins` → 打开已安装的 **Ark** 插件；
  2. 进入 Ark 插件设置，确认 Server URL 为 `http://127.0.0.1:8650`，将 `<VAULT_PATH>/.env` 中 `ARK_TOKEN=` 等号后的值粘贴进 Token 输入框即可使用。
- **可选开机自启**：如需开机自动运行后端，参考 `Publish_docs/deployment.md`。
