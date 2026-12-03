<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="Ark — 本地优先的 Obsidian AI 知识工作台与多宿主个人大脑">
</p>

<p align="center">
  <a href="https://github.com/b00ml/obsidian_ark/releases/tag/v0.1.0"><img src="https://img.shields.io/badge/version-v0.1.0-4f8a8b.svg" alt="Version v0.1.0"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License MIT"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.12+-blue.svg" alt="Python 3.12+"></a>
  <a href="https://obsidian.md/"><img src="https://img.shields.io/badge/Obsidian-Desktop-7c3aed.svg" alt="Obsidian Desktop"></a>
  <a href="https://b00ml.github.io/projects/ark-workbench/demo/"><img src="https://img.shields.io/badge/在线体验-免登录交互原型-4f8a8b.svg" alt="Online Demo"></a>
  <a href="https://www.bilibili.com/video/BV1BhkkzgEe9?vd_source=295f4888dedbd35883657ef967892dcb"><img src="https://img.shields.io/badge/Bilibili-演示视频-fb7299.svg" alt="Bilibili Video"></a>
</p>

<p align="center">
  <a href="https://b00ml.github.io/projects/ark-workbench/demo/"><strong>在线免登录交互原型</strong></a> ·
  <a href="https://www.bilibili.com/video/BV1BhkkzgEe9?vd_source=295f4888dedbd35883657ef967892dcb"><strong>B 站完整演示视频</strong></a> ·
  <a href="https://b00ml.github.io/projects/ark-workbench/product/"><strong>产品概念页</strong></a> ·
  <a href="INSTALL-FOR-AGENT.md"><strong>Agent 自动安装协议</strong></a> ·
  <a href="Publish_docs/install-human.md"><strong>人类安装指南</strong></a>
</p>

---

## 界面实录与在线体验

无需本地部署，可直接打开 **[Ark 在线免登录交互原型](https://b00ml.github.io/projects/ark-workbench/demo/)** 体验完整工作流，或观看 B 站演示视频 **[《Obsidian——Ark，本地优先，承载多端多源知识，让AI时代的收集、整理与复用闭环。》](https://www.bilibili.com/video/BV1BhkkzgEe9?vd_source=295f4888dedbd35883657ef967892dcb)**。

<table>
  <tr>
    <td width="50%" align="center">
      <img src="./assets/readme/showcase-workbench.png" width="100%" alt="Ark Obsidian 侧栏八大能力工作台与左侧 Markdown 真源">
      <br><sub><b>八大能力工作台</b>：左栏纯 Markdown 真源，右栏对话、批注、采集、园丁与任务</sub>
    </td>
    <td width="50%" align="center">
      <img src="./assets/readme/showcase-diff.png" width="100%" alt="Ark 划词批注批量改稿后的双栏词级 Diff 与单操作 Git 快照撤销">
      <br><sub><b>词级 Diff 与单操作撤销</b>：多条划词批注一次改稿，红删绿增逐词核对、一键整体回滚</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="./assets/readme/showcase-collect.png" width="100%" alt="Ark 三栏多源采集台：支持网页与 B 站视频自动摘要和失败重试">
      <br><sub><b>多端多源采集（collect）</b>：网页与 B 站视频自动提取要点入库，异常链接保留原址重试</sub>
    </td>
    <td width="50%" align="center">
      <img src="./assets/readme/showcase-gardener.png" width="100%" alt="Ark 知识园丁：后台综合成熟笔记，删除建议必须经人勾选确认">
      <br><sub><b>可控知识园丁（gardener）</b>：后台将碎片笔记合成为成熟笔记，删除建议必须经人勾选</sub>
    </td>
  </tr>
</table>

---

## 快速开始：推荐交给 AI Agent 自动安装

Ark 针对 AI 编码助手（Claude Code / Cursor / Codex / DeepSeek Harness）提供了确定性的安装与验收协议。**推荐优先使用路径 A**，让你的 Agent 自动完成环境检查、服务启动、插件部署与闭环验收。

### 路径 A（推荐）：交给 AI Agent 自动安装

将本仓库克隆到本地后，把下面这段指令直接发给你的 AI 编程助手，它会严格按 **[`INSTALL-FOR-AGENT.md`](INSTALL-FOR-AGENT.md)** 的步骤与安全红线完成部署并汇报结果：

```text
请阅读本仓库根目录的 INSTALL-FOR-AGENT.md，严格按其中的步骤与安全红线，帮我把 Ark 后端服务和 Obsidian 插件安装并配置到我的本地知识库，全部验收通过后汇报结果。
```

### 路径 B：人类手动 5 步安装

前置依赖：Python 3.12+、[`uv`](https://docs.astral.sh/uv/)、Git、Obsidian 桌面版、任意 LiteLLM 兼容模型 API Key（推荐 DeepSeek）。完整图文与排错见 **[人类安装指南](Publish_docs/install-human.md)**：

1. **安装后端依赖**：`uv sync --all-packages`
2. **初始化 Vault**：在你的 Obsidian Vault 根目录运行 `ark init`，按 [`ark.toml.example`](ark.toml.example) 与 [`.env.example`](.env.example) 填入模型与 API Key（UTF-8 无 BOM），运行 `ark doctor --probe` 验证连通性
3. **启动本机服务**：`ark serve --config <你的Vault>/ark.toml`（默认监听 `http://127.0.0.1:8650`）
4. **安装 Obsidian 插件**：从 [GitHub Releases](https://github.com/b00ml/obsidian_ark/releases/tag/v0.1.0) 下载 `ark-obsidian-v0.1.0.zip`，解压到 `<你的Vault>/.obsidian/plugins/ark/`，在 Obsidian 启用并填入服务地址与 `.env` 中的 `ARK_TOKEN`
5. **闭环验证**：打开 Ark 侧栏发起一次只读问答，并在任意笔记划词留一条批注

---

## 机制与核心能力

<p align="center">
  <img src="./assets/readme/architecture.svg" width="100%" alt="Ark 单进程双协议架构：Obsidian、Claude Code、Codex、DSH、AstrBot QQ 通过 ark serve 共享同一本地 Markdown Vault">
</p>

| 能力 | 解决什么问题 | 核心机制 |
|---|---|---|
| **Markdown 真源与词级 Diff 撤销** | AI 改稿不敢放权，改坏了很难逐句回滚 | 所有写入归属单次「操作」，自动收束为单个 Git 快照；支持红绿词级 `SplitDiffView` 核对与一键整体撤销 |
| **划词批注共笔** | 传统聊天改稿上下文割裂、难以精准指代 | 在笔记正文划选片段留下带意图标签的批注（不污染 Markdown），攒齐后一键交给 Agent 批量改稿并核销；撤销时正文与批注状态同步还原 |
| **可控知识园丁（`gardener`）** | 几百篇碎片笔记吃灰，又怕 AI 擅自删改 | 后台异步作业将碎片笔记合成带来源引用的成熟笔记；删除建议**必须经人勾选**后执行，并自动修复全库反向链接 |
| **跨端采集与任务看板（`collect` / `tasks`）** | 手机看到的好内容存不进库、任务与笔记割裂 | 经 `ark-bili` / `ark-article` 采集扩展抓取文章与 B 站视频（支持本地转写），结合 AstrBot QQ 私聊随时丢链接入库；任务看板支持今日上下文自动注入与周/月/年回顾生成 |
| **可信长期记忆与思考断点** | 换个工具或设备又要重新交代个人偏好与进度 | 「已确认」与「推断」记忆硬隔离；多个宿主（Obsidian / Claude Code / DSH）共享同一套 `ark serve` 后端与思考断点，随时接续思考 |
| **AI 检索隐私阀门与权限隔离** | 私人日记不想被 AI 搜到，外部写动作怕误发 | 支持笔记级 `ark_ai: false` 与目录级 `ai_exclude` 物理排除出检索索引；外部写动作（发信/外部 MCP）强制弹出确认卡片 |

---

## 文档导航

| 文档 | 内容说明 |
|---|---|
| [Agent 自动安装协议](INSTALL-FOR-AGENT.md) | 面向 Claude Code / Cursor / Codex / DSH 的机器可执行安装 SOP（推荐） |
| [人类安装指南](Publish_docs/install-human.md) | 5 步安装主路径、可选配置与高频排错 FAQ |
| [功能使用指南](Publish_docs/usage.md) | 对话、划词批注共笔、词级 Diff 撤销、知识园丁、采集与任务、隐私阀门 |
| [架构与安全设计](Publish_docs/architecture.md) | 单进程双协议边界、Markdown 真源、单快照、记忆隔离与确认机制 |
| [配置参考](Publish_docs/configuration.md) | `ark.toml`、`.env`、`mcp.json`、Ark 插件与采集扩展完整配置项 |
| [多宿主接入指南](Publish_docs/hosts.md) | Claude Code、DSH、AstrBot（QQ 私聊）、Codex 接入说明 |
| [部署与开机自启](Publish_docs/deployment.md) | Windows 任务计划程序、macOS `launchd`、Linux `systemd` 与 Tailscale 远程访问 |
| [领域术语表](GLOSSARY.md) | Ark 核心领域概念规范定义 |

---

## 开发与测试

```bash
# 安装工作区全部 Python 包与开发依赖
uv sync --all-packages --group dev

# 运行后端全量自动化测试（在仓库根目录执行）
python -m uv run --all-packages --group dev python -m pytest packages -n 4

# 构建并测试 Obsidian 插件
cd packages/ark-obsidian
npm ci && npm run lint && npm test && npm run build
```

更多工程约定见 [测试指南](docs/testing.md) 与 [设计文档](docs/design.md)。

## License

[MIT](LICENSE)
