# Ark 插件（M2b，接口仍在形成）

插件与 Ark 具有相同的进程权限。只启用自己编写或审查过的代码。代码目录在 Vault 外，不随笔记同步；任务数据仍是 Vault 内的 Markdown，可搜索和撤销。当前不承诺第三方接口兼容。

在 Vault 的 `ark.toml` 中手工配置，然后重启 `ark serve`：

```toml
[plugins]
enabled = ["tasks"]
data_dir = "Ark 工作区"
```

删除名单里的名字并重启即停用。停用会移除工具、HTTP 接口和界面资产，保留 Markdown。零插件不影响 Core 和已有面板；任务查询也不需要聊天模型。`ark plugins --config <vault>/ark.toml` 列出声明、版本、配置状态和声明错误；Obsidian 设置页显示运行状态。重启后设置页可手动刷新，导航也会在下一次状态检查时更新。

当前 tasks 切片提供只读看板和 `tasks_list_tasks` MCP 工具；创建、拖动、提醒、规划等由后续工单提供。它读取 `<data_dir>/tasks/**/*.md`，跳过隐藏路径与保留的 `context.md`、`settings.md`、`scheduler.md`、`notifications.md`。例如：

```markdown
---
id: task-one
title: 阅读设计
status: doing
due_at: 2026-11-17T09:00:00+08:00
parent: null
---
手写描述。
```

状态为 `todo`、`doing`、`done`；无截止时间或父任务时使用 `null`。日期必须带 UTC 偏移，也可加引号。重复 ID、无效字段、缺失父任务和父子循环会作为问题显示，不改写笔记。每次查询重新读取文件，手改内容随刷新生效。

发现位置为仓库 `plugins/<name>/` 和 `~/.ark/plugins/<name>/`。未启用的插件只读声明，不执行代码；重名不会覆盖。声明示例见 `plugins/tasks/ark-plugin.toml`：`name` 必须匹配目录，`version` 为三段版本号，`requires_ark = "0.1"` 指当前草案接口版本，`backend = "backend.py:setup"` 与 `frontend = "view.js"` 可以只声明一项。额外公开文件须列在 `assets` 数组；目录外路径不允许。

已实现的后端接口为 `setup(ctx)`、`ctx.vault.paths()`、`await ctx.vault.read(path)`、`ctx.tools(name, callback, description=..., readonly=True)` 和 `ctx.http(path, callback, method="GET")`。工具自动加插件名前缀，HTTP 自动加 `/v1/plugins/<name>` 前缀。注册返回清理函数，加载失败与退出时按反序撤回。Vault 内容通过 Core MCP 读取；宿主只有一个实例，服务于 HTTP 与 Agent。

前端是独立 ES module，导出 `setup(ctx)`。`ctx.registerView({id,label,icon,mount})` 返回撤回函数，`mount(container)` 可返回视图清理函数；`ctx.request(path)` 访问自己的已鉴权接口，`ctx.openNote(path)` 打开笔记。后端与前端加载失败均撤回该次注册。插件清单、接口与声明资产使用同一 Bearer、Host/Origin 校验，不公开后端源码。
