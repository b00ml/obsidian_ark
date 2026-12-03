# 人类安装指南（5 步跑通）

> 如果你正在使用 Claude Code、Cursor、Codex 或 DSH，也可以直接把根目录的 [`INSTALL-FOR-AGENT.md`](../INSTALL-FOR-AGENT.md) 交给 AI 自动完成安装与验收。

本指南面向个人 Obsidian 用户，依赖就绪后 **5 步即可跑通**，每一步都附有预期输出与排错参考。

---

## 前置准备

请先确认本机已安装以下软件（Windows 推荐 PowerShell，macOS / Linux 使用终端）：

| 依赖 | 最低版本 / 说明 | 验证命令 |
|---|---|---|
| **Python** | `3.12+` | `python --version`（macOS/Linux 可为 `python3 --version`） |
| **uv** | Python 包与虚拟环境管理（`pip install uv`） | `uv --version`（或 `python -m uv --version`） |
| **Git** | 任意现代版本（用于单操作快照与撤销） | `git --version` |
| **Obsidian** | 桌面版 | — |
| **模型 API Key** | 任意 LiteLLM 兼容服务商（推荐 DeepSeek） | — |

---

## 5 步安装主路径

### 第 1 步：克隆仓库并安装依赖

```bash
git clone https://github.com/b00ml/obsidian_ark.git
cd obsidian_ark
uv sync --all-packages
```

> Windows 若提示找不到 `uv` 命令，可改用 `python -m uv sync --all-packages`。

**预期输出**：`uv` 自动创建 `.venv` 并安装 `ark-core`、`ark-agent`、`ark-bili`、`ark-article` 等工作区包，无报错退出。

---

### 第 2 步：初始化知识库（Vault）并填入模型配置

切到你的 **Obsidian 知识库根目录**（即包含 `.obsidian/` 文件夹的目录），执行初始化：

**Windows (PowerShell)**：
```powershell
cd "D:\Notes\MyVault"
uv run --project "E:\path\to\obsidian_ark" ark init
```

**macOS / Linux (Bash)**：
```bash
cd ~/Documents/MyVault
uv run --project ~/path/to/obsidian_ark ark init
```

`ark init` 会在知识库根目录安全生成（不会覆盖已有文件）：
- `ark.toml`：知识库配置文件
- `.env`：自动生成随机 `ARK_TOKEN`（本机服务鉴权令牌）
- `.gitignore`：自动追加 `.ark/` 与 `.env`（防止私密状态与令牌被误提交）

接下来做两项配置：
1. 编辑知识库根目录的 **`ark.toml`**（可对照仓库根目录的 [`ark.toml.example`](../ark.toml.example)），加入模型与内置插件配置：
   ```toml
   vault = "."
   readonly = ["raw/"]

   [core]
   extensions = ["ark-bili", "ark-article"]

   [model]
   chat = "deepseek/deepseek-chat"

   [plugins]
   enabled = ["tasks", "collect", "gardener"]
   data_dir = "Ark 工作区"
   ```
   > **预算说明**：不填 `[budget.agent]` 表示无限制；如需设置单轮/单日 token 上限，可参考 [`configuration.md`](configuration.md)。
2. 编辑知识库根目录的 **`.env`**，在原有 `ARK_TOKEN=...` 下方填入你的模型 API Key（不要写入 `ark.toml`）：
   ```dotenv
   DEEPSEEK_API_KEY=你的真实APIKey
   ```
3. 运行内置体检命令，确认配置与模型连通：
   ```bash
   uv run --project "<仓库路径>" ark doctor --config "<知识库路径>/ark.toml" --probe
   ```
   **预期输出**：`config`、`vault`、`token`、`chat` 均显示 `OK`，退出码为 `0`。

---

### 第 3 步：启动本机常驻服务

在终端启动 `ark serve`（保持窗口运行，不要关闭）：

```bash
uv run --project "<仓库路径>" ark serve --config "<知识库路径>/ark.toml"
```

**预期输出**：日志显示服务正在监听 `http://127.0.0.1:8650`，且已加载 `tasks`、`collect`、`gardener` 插件及采集扩展。

新开一个终端窗口，用内置探针确认工具列表已发布：
```bash
uv run --project "<仓库路径>" ark inspect tools --vault "<知识库路径>"
```

---

### 第 4 步：安装并配置 Obsidian 插件

1. 前往 [GitHub Releases v0.1.0](https://github.com/b00ml/obsidian_ark/releases/tag/v0.1.0) 下载 **`ark-obsidian-v0.1.0.zip`**；
2. 在 `<你的知识库>/.obsidian/plugins/` 下新建文件夹 **`ark`**，将 zip 解压进去，确保目录内直接包含以下三个文件：
   - `main.js`
   - `manifest.json`
   - `styles.css`
3. 打开 Obsidian → **Settings（设置）** → **Community plugins（第三方插件）** → 关闭安全模式并启用 **Ark**；
4. 进入 **Ark** 插件设置页：
   - **Server URL**：保持默认 `http://127.0.0.1:8650`
   - **Token**：粘贴知识库 `.env` 中 `ARK_TOKEN=` 等号后面的字符串

---

### 第 5 步：闭环验证

1. 点击 Obsidian 左侧栏的 Ark 图标打开工作台，在**对话面板**输入一个知识库相关问题，确认能流式回复并标注来源笔记路径；
2. 打开任意一篇 Markdown 笔记，**划选一段文字**，通过悬浮轻浮条（或右键菜单 / `Ctrl+Shift+M`）添加一条**划词批注**，确认批注出现在侧栏且原 Markdown 文件未被写入任何注释标记。

---

## 进阶可选配置

<details>
<summary>点击展开：开机自启、插件按需裁剪、接入外部宿主</summary>

- **开机自动后台运行 `ark serve`**：见 [部署与开机自启](deployment.md)（Windows 任务计划程序 / macOS `launchd` / Linux `systemd`）。
- **按需裁剪 Ark 插件**：在 `ark.toml` 的 `[plugins] enabled` 中删掉不需要的插件名（如只保留 `["gardener"]`），重启 `ark serve` 生效。
- **B 站本地语音转写（无字幕视频）**：在仓库根目录执行 `uv sync --all-packages --extra transcribe`。
- **接入 Claude Code / DSH / AstrBot / Codex**：见 [多宿主接入指南](hosts.md)。

</details>

---

## 高频踩坑 FAQ

### 1. 端口 `8650` 被占用怎么办？
可能是之前启动的 `ark serve` 还在运行，或其他程序占用了 `8650`。可在 `ark.toml` 的 `[core]` 段修改端口：
```toml
[core]
listen = "127.0.0.1:8651"
```
改完后记得在 Obsidian 的 Ark 插件设置里把 Server URL 同步改成 `http://127.0.0.1:8651`。

### 2. 请求返回 `401 Unauthorized`？
- 检查 Obsidian 插件设置里的 **Token** 是否与 `<知识库>/.env` 中的 `ARK_TOKEN` 完全一致（注意不要多带引号或末尾空格）；
- 若刚修改过 `.env`，需要重启 `ark serve` 才会重新加载。

### 3. Windows 终端运行报中文乱码或路径错误？
- PowerShell 运行 `ark` 或测试命令前建议设置 `$env:PYTHONUTF8 = '1'`；
- 路径含空格或中文时，用双引号包裹 `--config "D:\我的笔记\ark.toml"`；
- 若在 Windows 用命令行或编辑器修改 `ark.toml`，请务必保存为 **UTF-8（无 BOM）**，否则 TOML 解析会报 `Invalid statement (at line 1, column 1)`。

### 4. 手机或另一台电脑连不上 `ark serve`？
默认 `listen = "127.0.0.1:8650"` 仅允许本机回环访问。若通过局域网或 Tailscale 访问，需同时调整 `[core] listen` 与 `allowed_hosts`，详见 [部署与开机自启](deployment.md#远程访问与-allowed_hosts)。
