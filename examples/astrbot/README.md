# AstrBot 接入示例

在个人 QQ 私聊中查笔记、提交链接到 Collect、使用 Tasks。AstrBot 自己处理 QQ 消息，通过一个 Streamable HTTP MCP 连接直连 Ark Core；不经 Ark Agent 的 `/v1/chat/completions`，也不使用 `/v1/actions`。**状态：2026-11-23 用户确认个人 QQ 私聊验收通过（AstrBot Desktop v4.29.4）**。更换环境仍按[真实 QQ 验收](../../docs/acceptance-astrbot.md)。

## 先锁定 QQ 入口

以下按 AstrBot **v4.29.4** 源码核对，以同机源码部署、QQ OneBot v11 (`aiocqhttp`) 为例。先保持 `ark-core` 未连接，直到真实 QQ 的拦截预检通过。

1. 为 QQ 适配器建专用配置档（profile），把该适配器的**全部会话**路由到此档（配置路由可用 `<适配器实例 ID>::`，这不是白名单值）。确认没有更具体的路由把群或其他私聊送回默认档；默认档和其他入口不用 Ark 人格或工具。
2. 在该档的「访问控制 → 白名单」启用检查（`platform_settings.enable_id_white_list: true`）及拦截日志（`id_whitelist_log: true`）。`id_whitelist` **只填一条** AstrBot 日志中核对过的获准私聊完整会话 ID，格式为 `<适配器实例 ID>:FriendMessage:<获准用户的 QQ 账号 ID>`。不要填裸 QQ 号、昵称、通配符或任何群 ID；不要允许任何群。`wl_ignore_admin_on_friend` 和 `wl_ignore_admin_on_group` **都设为 `false`**。
3. `dashboard.host` 设为 `127.0.0.1`，检查 `DASHBOARD_HOST` / `ASTRBOT_DASHBOARD_HOST` 没有把实际监听改到外部地址。更换初始管理密码，保持登录认证，不启用 `ASTRBOT_DASHBOARD_SKIP_DEFAULT_PASSWORD_AUTH` 或旧同名开关 `DASHBOARD_SKIP_DEFAULT_PASSWORD_AUTH`。从宿主机外验证 WebUI 不可达，不用端口转发、隧道或反向代理暴露它。Core 和同机 QQ 适配器也不对外暴露。QQ 白名单**不保护 WebChat**；它不是这个接入的入口，保持 WebChat 不使用 Ark 人格或工具。
4. 完成[验收清单的拦截预检](../../docs/acceptance-astrbot.md#入口拦截先不接-ark)。空白名单（包括只填空白）会跳过检查；QQ 登录不可用、会话身份不确定、群或非获准账号未实际拦截时，保持 Ark 断开。连上一次性验收 Vault 后还须重跑负向测试，有任何可疑行为立即断开；未验收前不接个人 Vault。更换适配器、路由或版本后重验，不能用人格提示词作为权限控制。

**ChatUI 说明：** v4.29.4 没有单独的“禁用 WebChat MCP 工具”开关；内置 ChatUI 使用本机 WebUI 会话所选的配置文件/人格，默认人格可能包含全部可用工具。此单人本机验收把经过认证且仅监听回环地址的 ChatUI 视作知识库所有者的管理入口；这不等于严格限制为“只能从 QQ 使用”。WebUI 不可被其他设备访问，不能用转发、隧道或反向代理绕过此约束。若需求改为连本机所有者也只能从 QQ 使用，当前验收不要连接 Ark，须先另行设计渠道隔离。源码见 [Agent 工具选择](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/astr_main_agent.py)。

## 连接验收 Vault 并配置人格

1. AstrBot 与 `ark serve` 在同一台机器运行。在一次性验收 Vault 执行 `ark init`；安装 Ark 工作区的 Python 包（含 `ark-agent`，以加载插件），在 `ark.toml` 的 `[plugins]` 配置 `enabled = ["collect", "tasks"]`，保留 `[core]` 下的 `extensions = ["ark-bili", "ark-article"]` 和回环监听。为生成摘要、规划和拆分配置 Ark 的模型；无字幕验收需要在 Ark 侧安装 B 站本地转写依赖。扩展由 Core 启动，AstrBot 不另配 stdio。
2. 启动 `ark serve --config <验收 Vault>/ark.toml`。在本机 AstrBot WebUI 的 MCP 页面按 [`mcp_server.json`](mcp_server.json) 添加唯一的 `ark-core`，`transport` 为 `streamable_http`，地址为 `http://127.0.0.1:8650/mcp`。实际 Bearer token 仅在本机 AstrBot 配置中替换占位符（不会展开环境变量）。Ark 和采集凭据留在各自本地配置中，不进仓库、Vault 笔记或验收记录。
3. 新建 Ark 人格，系统提示词首行写 `需要 host 参数的 Ark 工具调用，host 填 astrbot。`，接着粘贴 [`persona.md`](persona.md) 全文。让专用 QQ 配置档的本地 Agent 使用此人格，确认实际会话没有旧人格或 Runner 覆盖。Computer Use 保持 `none`，不启用 shell、文件工具或无关插件；共享 Skill 正文已内嵌，不依赖 AstrBot 原生 Skill 的文件读取方式。
4. 在人格的工具能力里核对已启用下列 `ark-core` 工具，并在实际 QQ 会话中确认可调用。仅在 MCP 页面显示“已连接”不等于人格已获得工具。核对其他人格和入口不会获得这些能力。

| 用途 | MCP 工具 |
| --- | --- |
| 笔记问答与线程 | `search`, `read`, `links`, `recall`, `resume`, `checkpoint` |
| Collect | `collect_submit`, `collect_status` |
| Tasks | `tasks_list_tasks`, `tasks_today`, `tasks_create_task`, `tasks_update_task`, `tasks_plan_tasks`, `tasks_split_task` |
| 明确要求独立总结 | `article_fetch`, `bili_meta`, `bili_transcript`, `bili_transcribe_start`, `bili_transcribe_status`，以及笔记写入工具 `write`, `patch`, `history`, `undo` |

启用的写工具会触及此 Vault；以 AstrBot 的实际工具审批行为为准，不假设 Ark Agent 的确认弹窗会出现。只启用打算使用的能力；如额外使用 Organize 或记忆复查，再按对应 Skill 启用其 MCP 工具。

QQ 账号、模型提供商、支持工具调用的对话模型及人格都在 AstrBot WebUI 配置；Ark 不提供第二套 AstrBot 设置页。AstrBot 模型负责解读 QQ 消息和选择工具；Collect 摘要、Tasks 规划和拆分使用 Ark 自己配置的模型与预算。

## 重新生成人格提示词

改动共享 Skill 后运行 `python examples/astrbot/build_persona.py`，再更新本机人格。生成器依次拼接 `ark-protocol`、`ask`、`collect`、`summarize`、`organize`、`review-memory` 的正文（去掉 frontmatter，正文之间空一行）；宿主名首行单独配置。`test_host_examples.py` 核对生成内容与已提交的 `persona.md` 是否一致。

## 版本核对依据

- v4.29.4：[会话白名单实现](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/pipeline/whitelist_check/stage.py)（空表、WebChat 和两种管理员例外）、[会话 ID](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/platform/message_session.py)、[OneBot v11 适配器](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/platform/sources/aiocqhttp/aiocqhttp_platform_adapter.py)（私聊使用发送者 ID）、[配置默认值](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/config/default.py)（WebUI 默认监听 `0.0.0.0`，需显式改本地）。
- v4.29.4：[配置档路由](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/umop_config_router.py)、[WebUI 监听](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/dashboard/server.py)与[认证开关](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/dashboard/services/auth_service.py)。
- v4.29.4：[MCP 客户端](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/agent/mcp_client.py)支持 `headers` 与 Streamable HTTP，`session_read_timeout` 默认 60 秒。实机记录实际 MCP 客户端版本、工具调用超时和工具审批行为。Collect 的转写是服务端异步续接，不靠延长会话超时或让 AstrBot 在一轮里等待。
