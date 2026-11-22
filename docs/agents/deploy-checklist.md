# 部署与验收清单

把仓库代码更新到本机已部署环境（Obsidian 插件 + `ark serve`）的固定流程。两次生产事故（节流"未生效"误诊、tags 不显示）的根因都是"运行中进程的代码身份不可见 + 部署步骤遗漏重启"——照此清单执行，一步不跳。

## 前置判定：这次改动动的是什么

| 改动面 | 需要的部署动作 |
|---|---|
| 仅 `packages/ark-obsidian`（前端/外壳） | build dist → 拷贝三件 → Obsidian 重载插件；**服务无需重启** |
| `packages/ark-*`（后端）或 `plugins/`（插件后端） | **必须重启 `ark serve`**——仅替换 dist 不够；然后核对启动行代码哈希 |
| 前端 + 后端都动了 | 两者都做：先重启服务，再替换 dist，顺序不限但**缺一不可** |

## 一键脚本（推荐）

```bash
python scripts/deploy_local.py --vault <vault路径> --restart
```

脚本执行：build dist → 拷贝 `main.js`/`manifest.json`/`styles.css` 到 `<vault>/.obsidian/plugins/ark/`（保留 data.json）→ 重启服务（按端口找旧进程）→ **校验启动日志的代码哈希与仓库 HEAD 一致**（不一致即非零退出）。加 `--skip-build` 跳过构建。

## 手动步骤（脚本不可用时）

1. 前端：`cd packages/ark-obsidian && npm run build`，拷贝 `dist/` 三件到 `<vault>/.obsidian/plugins/ark/`（**保留 data.json**）。
2. 后端：重启 `ark serve`（venv pythonw `-m ark_core serve --config <vault>/ark.toml`，分离进程 + 日志重定向）。
3. **核对身份**：启动日志的 `plugins: ... code <hash>` 行，哈希必须等于 `git rev-parse --short HEAD`——不一致说明跑的还是旧代码，回去查为什么没替换。
4. Obsidian 重载插件（设置 → 第三方插件 → ark 关闭再开启）。

## 已知陷阱

- **Obsidian 面板的"接管"**：面板里点启动时，若已有健康实例在跑，走的是 adopt 分支——**不会替换进程**，旧代码继续执行。部署后端改动后务必用进程列表/日志确认旧进程真的没了、新进程真的起来了。
- **Windows venv 进程镜像**：`.venv/Scripts/pythonw.exe` 可能是 uv venv 的转发器；进程列表里显示的命令路径不一定是实际 Python 镜像。判断服务归属时检查真实镜像路径和进程树，不要只凭命令行路径；结束监听进程时用 `taskkill /PID <pid> /T /F`，一并停止其子进程。
- **仅替换 dist 不算部署后端**：前端 dist 与后端代码是两条独立的部署路径，混着会得到"前端新、后端旧"的静默错配（真实案例：tags 不显示）。
- **启动行没有哈希或为 unknown**：说明服务不是从当前仓库环境启动的——先查启动命令与 venv，再谈验收。

## 验收入档

- 部署完成后按功能工单的验收清单逐项确认，结果（含截图）记入 tracker 对应票的 Comments；不符合预期的按缺陷流程处理，不记为通过。
