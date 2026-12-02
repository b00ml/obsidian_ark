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

脚本执行：build dist（`ark-ui`/`ark-obsidian` 的 node_modules 缺失时先自动 `npm install`，2026-11-29 起）→ 拷贝 `main.js`/`manifest.json`/`styles.css` 到 `<vault>/.obsidian/plugins/ark/`（保留 data.json）→ 重启服务（按端口找旧进程）→ **校验启动日志的代码哈希与仓库 HEAD 一致**（不一致即非零退出）。加 `--skip-build` 跳过构建。

## 手动步骤（脚本不可用时）

1. 前端：`cd packages/ark-obsidian && npm run build`，拷贝 `dist/` 三件到 `<vault>/.obsidian/plugins/ark/`（**保留 data.json**）。
2. 后端：重启 `ark serve`（venv pythonw `-m ark_core serve --config <vault>/ark.toml`，分离进程 + 日志重定向）。
3. **核对身份**：启动日志的 `plugins: ... code <hash>` 行，哈希必须等于 `git rev-parse --short HEAD`——不一致说明跑的还是旧代码，回去查为什么没替换。
4. Obsidian 重载插件。两种方式：
   - **命令行（2026-12-01 起，Obsidian 1.15.1 原生 CLI）**：`obsidian plugin:reload id=ark vault=<vault名>`，然后断言 `obsidian eval code="app.plugins.plugins['ark']?'loaded':'DEAD'"` 返回 `loaded`。见「已知陷阱」里 reload 失败不回滚那条。
   - 图形界面：设置 → 第三方插件 → ark 关闭再开启。

## Spec 3a（`ui-foundation-and-contract`）部署要点（2026-11-29 起）

- **ark-ui 以 esbuild 相对导入打包进插件产物**：`packages/ark-obsidian/src/*.ts` 通过 `../../ark-ui/src/index` 桶导入共享原语（SplitDiffView、ActionConfirmBox、FilterBar、StatusBadge、EmptyState、主题控制器与唯一的 Preact 副本）。没有独立的 ark-ui npm 产物要部署——`npm run build` 一次全部进 `dist/main.js`；不要让任何宿主包直接 `import 'preact'`（第二份 Preact 实例会静默断掉事件处理）。
- **`dist/styles.css` 由三段拼接**：`packages/ark-obsidian/styles.css`（宿主样式，含全部原语的宿主侧 CSS）之后由 esbuild 配置自动追加 `packages/ark-ui/src/tokens.css`（`--ark-*` 语义 token 与 `data-ark-theme` 主题预设块）和 `packages/ark-ui/src/splitDiff/splitDiff.css`（`ark-diff-*` 选择器）。改这三个文件任意一个都要重新 build 才会进 dist。
- **契约快照门禁**：`packages/ark-agent/contract.schema.json` 是 `/v1/*` REST 形状与全部 10 种 `ark.*` SSE 事件的已提交权威快照（`.gitattributes` 锁 `eol=lf`，字节级比较）。凡是改了任何 `/v1/*` 或 `ark.*` 的字段/枚举，必须重新导出并提交快照：
  ```bash
  python -m uv run --all-packages --group dev python -m ark_agent.contract_snapshot
  ```
  否则后端测试（`packages/ark-agent/tests/test_contract.py` 的 live-export ≠ 快照字节比较）与前端契约测试（`packages/ark-obsidian` 的 `contractGate.test.ts` / `contractFlow.test.ts` / `fetchContract.test.ts`）**双双标红**——这是设计行为，不是要绕过的故障。
- **静态视觉验收工装**（可选，不进插件产物）：`cd packages/ark-ui && npm run harness` 生成 `harness/static/`（index.html + bundle.js + harness.css），离线双击/静态服务器打开即可在真实 Chromium 里核对全部共享原语在浅/深色、4 种主题预设、强调色、宽/窄栏下的渲染。已提交的 `harness/static/` 可直接打开；改过 ark-ui / ark-obsidian 样式后需重跑 `npm run harness` 刷新。

> 注：总施工任务书（v1.3）存放在**未纳入 git 的** `docs/notes/` 目录（`2026-11-26-master-action-plan.md`），本次 Spec 3a 收口未改动也未提交它；git 内的可追溯记录以本清单、`docs/ui-redesign.md` 与 `docs/design.md` 为准。

## 已知陷阱

- **真实 vault 是数据目录，不是代码仓库**：部署与验收会碰到 `<vault>` 里的文件，而那里常有用户未提交的笔记编辑，**没有任何备份**。清理只删自己明确创建的路径；`git checkout -- .`、`reset --hard`、`git clean` 一律不用。真实案例（2026-11-26）：一次 `git checkout -- .` 丢了三篇笔记的未提交修改，无法恢复——`git status` 里明明列着它们，是命令的通配把用户的改动一起带走的。

- **不要从临时 git worktree 触发 `--restart`**：常驻 `ark serve` 会锁住该 worktree 的 `.venv`（Windows `.pyd` 文件），导致后续 `git worktree remove` 失败。`deploy_local.py` 现已默认拒绝从 linked worktree 执行 `--restart`（除非显式传 `--allow-worktree`）。
- **尊重用户在 Obsidian 面板启停服务的习惯**：仅改前端（`ark-obsidian` / 插件 `view.js`）时**不要加 `--restart`**，直接部署 dist 并重载插件即可；确有后端改动需要重启时，先告知用户或由用户在面板重启，避免静默抢占进程。
- **Obsidian 面板的"接管"**：面板里点启动时，若已有健康实例在跑，走的是 adopt 分支——**不会替换进程**，旧代码继续执行。部署后端改动后务必用进程列表/日志确认旧进程真的没了、新进程真的起来了。
- **Windows venv 进程镜像**：`.venv/Scripts/pythonw.exe` 可能是 uv venv 的转发器；进程列表里显示的命令路径不一定是实际 Python 镜像。判断服务归属时检查真实镜像路径和进程树，不要只凭命令行路径；结束监听进程时用 `taskkill /PID <pid> /T /F`，一并停止其子进程。
- **仅替换 dist 不算部署后端**：前端 dist 与后端代码是两条独立的部署路径，混着会得到"前端新、后端旧"的静默错配（真实案例：tags 不显示）。
- **启动行没有哈希或为 unknown**：说明服务不是从当前仓库环境启动的——先查启动命令与 venv，再谈验收。
- **"停止服务"提示未在运行 ≠ 服务没在跑**：面板只停自己启动并写入了 pid/身份记录的实例（安全设计，防误杀）。部署脚本启动的实例面板停不掉（接管分支也刻意不写记录）——分工：脚本管部署重启，日常启停归面板；脚本重启后从面板再启动一次即恢复管理。
- **配置面板保存模型档案会改写 ark.toml**：写入器必须就地替换既有键（曾因正则转义陷阱追加重复键把 TOML 写坏、服务起不来，2026-11-29 修复）；保存后如服务起不来，先查 ark.toml 是否有重复键。
- **重启会让所有宿主的 MCP 会话失效**：`ark serve` 的 session id 保存在服务进程内存里，重启即作废。所有已连接的宿主（Obsidian 面板、AstrBot、Claude Code、dsh）都还握着旧 id，下一次调用会收到 404 `Session not found`——不同客户端对它的称呼不同，AstrBot 会显示 `McpError: Session terminated`，容易被误读成"连不上"。真实案例：2026-11-26 部署后 AstrBot 报错，误诊为 MCP 库版本不兼容，实际是会话失效。**部署后每个宿主都要重连**（AstrBot 重启后端、Claude Code 重开会话、Obsidian 重载插件），并核对一次工具调用真的成功。

### Obsidian CLI（1.15.1 起）的四个坑

Obsidian 1.15.1 自带面向 agent 的 CLI（`obsidian <command>`，官方文档 <https://obsidian.md/zh/help/cli>），能在**真实宿主**里做脚本化验收。完整实测见 `docs/notes/2026-12-01-obsidian-cli-reference-study.md`。踩过的坑：

- **退出码永远是 0**：未知命令、`eval` 里 JS throw、文件不存在、vault 名不存在——`$LASTEXITCODE` 全是 0。脚本化校验必须解析 stdout 的 `Error:` 前缀。
- **`vault=<名字>` 解析失败会静默回退到当前打开的 vault**，且返回成功输出。传 `vault=peik1_books` 拿到的是 `accept-vault` 的数据。任何脚本**先断言返回的 `path` 是自己要的那个**，否则会在错误的库上操作。
- **`plugin:reload` 失败不回滚**：构建产物有语法错误时，reload 打印 `Error: Failed to reload: ark`，插件随即从 UI 消失（`app.plugins.plugins['ark']` 变 undefined），需要修好文件再 reload 一次。所以**脚本化 reload 之前必须先过 `tsc --noEmit` + `npm test` + 构建成功**。
- **长驻进程的 PATH 看不到 `obsidian`**：DSH 的 shell 继承会话启动时的 PATH，用户之后改 PATH 不会同步。每次显式 `$env:PATH = [Environment]::GetEnvironmentVariable('PATH','Machine') + ';' + [Environment]::GetEnvironmentVariable('PATH','User')`，或用绝对路径 `F:\yingyong\Obsidian\Obsidian.com`（`.com` 不是 `.exe`）。

**能力边界与红线**：`eval` 在 Obsidian 渲染进程里执行任意 JS（`require('fs')`、`require('electron')` 都可达），`dev:dom`/`dev:css`/`dev:screenshot`/`dev:errors` 可做真实宿主断言。但 **CLI 写盘绕开 Ark 全部护栏**（`readonly`、`ai_exclude`、`operation_scope` 撤销、单操作 git commit、审批卡片全部不生效）。规则：**读可以用（诊断、验收、调试）；写必须继续走 Ark 的 MCP。**

## 验收入档

- 部署完成后按功能工单的验收清单逐项确认，结果（含截图）记入 tracker 对应票的 Comments；不符合预期的按缺陷流程处理，不记为通过。

### 本次实机验收记录（2026-12-02，Spec 4 `knowledge-gardener` @ `dc554de`）

- **部署方式：前后端都动了，按清单先重启服务、再替换 dist。** `python scripts/deploy_local.py --vault E:\vibe_coding\ark-v2\accept-vault --restart`（注意：`--vault` 必须给绝对路径——相对路径按**脚本所在仓库根**解析，`../accept-vault` 会落到 `wt\accept-vault` 并报「vault 目录不存在」）。脚本输出：build 完成 → `main.js` 已拷贝 → `manifest.json` / `styles.css` 内容未变化跳过 → 端口 8650 当时空闲（无 old process，故不走 adopt 分支）→ 启动 serve → 代码身份校验 `code dc554de == 仓库 HEAD dc554de` 通过。
- **代码身份**：`git rev-parse --short HEAD` = `dc554de`，与启动行一致；部署后 `dist/main.js` 的 SHA-256 前 16 位 `3259E7306411FAB7` 与本工作树构建产物一致（`styles.css` `593541A3A3B378FB` 未变，本规格未改样式）。
- **配置变更**：`accept-vault/ark.toml` 的 `[plugins] enabled` 由 `["tasks","collect"]` 改为 `["tasks","collect","gardener"]`。改动前备份为 `ark.toml.bak-gardener-20261202-001502`（同目录全程未动用户笔记）。**用户需知道：这是对用户 vault 的唯一一处配置改动。**
- **部署前门禁**：`npx tsc --noEmit` 0 错 → `npm test` **748/748**（53 个文件）→ `npm run build` 绿（`dist/main.js` 3.1mb）。构建前先 `npm install` 于 `packages/ark-obsidian` 与 `packages/ark-ui` 两处（后者缺 preact 类型时 `tsc` 会报 `JSX.IntrinsicElements` 一类的错，属清单里「部署前先装 ark-ui」那条）。
- **插件重载**：`obsidian plugin:reload id=ark` → `Reloaded: ark`；`obsidian eval code="app.plugins.plugins['ark']?'loaded':'DEAD'"` 返回 `loaded`。工作台 Tab 实测存在 `对话|历史|记忆|批注|采集|知识园丁|任务|设置`。
- **真实宿主验收（Obsidian CLI 脚本化断言，第 3 级；三种入口 + 勾选删除均在此级完成）**，全部在 `vault=accept-vault` 上跑，且先断言 `obsidian vault` 返回的 `path` 是 `E:\vibe_coding\ark-v2\accept-vault`（`vault=` 解析失败会静默回退，故先验）。
  - **入口一 指定材料（目录）**：页面点「目录」，填 `笔记/Agent应用/测评`，点「开始整理」→ 作业 `6c095ea0` 提交，列表出现 `目录 笔记/Agent应用/测评 · 运行中`；轮询至 `succeeded`，`report.created` 2 篇，落盘 `整理/Agent 评测评什么：从答案评测到行为评测.md`（11.5KB）与 `整理/Agent 评测体系怎么搭：分层指标、主客观并行与成熟度分级.md`（18.6KB），用量 331297 入 / 21625 出；末尾来源清单 5 条，`[[笔记/…]]` 与 `[[… #小标题]]` 均解析到真实笔记。
  - **入口二 主题入口**：填「主题 / 任务 / 问题」= `Agent 评测的方法论`，点「规划」→ 作业 `6baeedd6`，`scope=topic`、`candidate_count=245`、`cluster_count=1`（主题入口只产一个簇，符合规格），簇内 9 篇候选；页面渲染出「确认 / 丢弃」与可勾选候选清单。
  - **入口三 全库规划**：点「全库规划」→ 作业 `05d35c4f`，`scope=vault`、`candidate_count=246`、`cluster_count=12`（上限 12，符合）；每簇 `{name, description, notes}` 齐全，候选均为库内真实路径。
  - **勾选删除**：入口一那批 5 篇是不同笔记，模型正确地未给删除建议；为验证删除链路，新建了 `验收样例-园丁/{分词方案,分词方案-副本,缓存失效,缓存失效-重复}.md`（我自建、笔记用户内容未动）。`分词方案` 那批模型判定「副本确为子集，但成熟笔记由两篇共同构成，依据不充分，宁可不重动」，`deletions: []`——这是模型的保守判断，符合 Skill「只建议无独有信息的来源」。随后提交 `缓存失效` + `缓存失效-重复`（两篇逐字相同）→ 作业 `d3b825e2`，`report.deletions` 给出 1 条：`验收样例-园丁/缓存失效-重复.md`，`absorbed_by` = `整理/缓存按内容哈希失效：整篇重算的取舍.md`，理由「与 验收样例-园丁/缓存失效.md 逐字相同的重复件…无独有信息」。页面渲染该行 + 未勾选时「执行删除」**为 disabled**；勾选后按钮启用；点「执行删除」后该行变为 `已删除`、checkbox 与按钮同时消失（与「已决定的建议是事实」一致）。
  - **删除落库**：`git log` 得 `57b80c5 ark(plugin:gardener): POST /delete`，该提交 `A Ark 工作区/gardener/deletions/d3b825e2-….md`、`M 整理/缓存按内容哈希失效：整篇重算的取舍.md`、`D 验收样例-园丁/缓存失效-重复.md`——**一个快照**，含执行记录与入链改写，`undo` 一次可整体还原。同名兄弟 `缓存失效.md` 保留。
- **`unresolved` 交叉校验（勾选删除前 / 后各一次）**：
  - 删除前：`obsidian unresolved vault=accept-vault` → **368** 行（全部是本机既有的、指向 vault 外文件路径的未解析链接，与本次无关）。
  - 删除后：同一命令 → **368** 行；逐行 diff **无新增项**（`Compare-Object` 无 `=>` 侧差异）。即删除未产生任何新断链。
  - 说明：`unresolved` 是**独立对照**，不替代自动化测试；它的价值在于「删除 + 入链改写」这条最危险路径是否在真实索引里留下悬空引用。
- **自动化证据（本轮于 `gardener/08-evals` 上跑，含 merge 之后）**：后端 `pytest packages -n 4` 在本机并行跑会出现**轮换的**单条失败（`test_the_jobs_list_limit…`、两条并发写、`test_extension_that_hangs…`），三条**单跑全部通过**，且本分支未改任何后端代码（diff 只有 `evals/` + `docs/` + 两个测试文件）——判为并行负载下的既有 flake，不记为回归。园丁相关四个测试文件单跑 **79/79 通过**。`ruff check packages plugins evals` 全绿；前端 `tsc --noEmit` 0 错、`npm test` 748/748、`npm run build` 绿。
- **园丁评测（真实模型、确定性评分）实测：4 轮里 3 轮 6/7、1 轮 7/7。** 唯一不稳定的用例是 `multi-topic`，且**不是评分器的问题**（细节见下条）。四轮 `created` 记录：
  - `001915`：2 篇，来源 4 + 2 → **通过**
  - `001240`：2 篇，来源 4 + 2 → 通过（首轮因判据过严被误判，修正后同数据为通过）
  - `015002`：2 篇，来源 4 + 4 → **失败**（第二篇同时引了「检索」与「性能」的来源）
  - `015053`：2 篇，来源 4 + 4 → **失败**（同上，标题 `整理/检索索引的性能实测与空间开销.md`）
  - 复跑 `multi-topic` 单例（按 `docs/eval-loops.md` 的采样规则）**复现失败**，所以这是**真实的、可复现的行为不稳定**，不是单次抖动。
- **`multi-topic` 的结论（如实记录，不粉饰）**：规格要求「混合材料产出至少两篇成熟笔记，**每篇只引用本主题的来源**」。模型每次都产出 2 篇，但约一半的轮次把 `原料/检索/系统设计.md`、`原料/检索/召回策略.md` 也算进「性能/索引」那篇的来源里——它把 `系统设计#索引结构` 当作索引内存结论的依据（这在内容上说得通，但违反了「每篇只引用本主题来源」这条字面要求）。**评分器没有放宽**：放宽就等于把规格要求删掉。这是本规格交给后续的**真实质量项**：要么在 `skills/gardener/SKILL.md` 里把「一篇成熟笔记只归属一个主题，跨主题的依据放交叉引用而不是来源清单」写清楚，要么承认这条要求对强相关主题过严并改规格。本轮不改 Skill（属 ticket 04/06 的合同），只如实记录。
- **`unresolved` 交叉校验**见上；它不替代自动化测试。
- **发现并修掉的一处缺陷（评测自身）**：`evals/gardener` 的 `topics_separate` 初版把「成熟笔记正文里跨主题的 `[[链接]]`」判为混合，首次真模型跑 `multi-topic` 失败；看实际产物后确认那两篇笔记完全正确（跨主题链接指向的是**另一篇成熟笔记**，是交叉引用而非揉合），是检查写得过严。已改为只判报告 `sources` 的归属（那一行才是来源声明），并为「允许交叉引用」补了单测。这说明真实模型跑一遍是必要的：纯离线断言发现不了这种「判据本身错了」的失败。
- **验收残留（用户需知/可自行清理）**：`accept-vault` 下留有本轮产物——`验收样例-园丁/`（我建的 3 个测试文件，untracked）、`整理/` 下 3 篇园丁真实产出的成熟笔记、`Ark 工作区/gardener/deletions/d3b825e2-….md`（执行记录，已随快照提交）。均未删除，供复查；确认无用后可自行删除。
- **未覆盖项（如实记录）**：① 通知投递的端到端（`ctx.notify` → Obsidian 弹窗）**未在实机观察**——本轮作业都是页面开着时完成的，未等到分钟级投递轮 + shell 15s 轮询的自然路径；自动化有覆盖（`test_gardener_notify_serve.py`），实机留待日常观察。② 「并入已有笔记」目标路径的实机点击未走（自动化覆盖 `test_a_target_note_is_merged_into_with_patch_and_creates_nothing`）。③ 删除的 `undo` 未在实机点（git 快照与自动化覆盖）。

### 本次实机验收记录（2026-12-01，部署滞后补正 @ `054bcfc`）

- **背景**：调查 Obsidian 1.15.1 原生 CLI 时发现，部署的插件停在 `476f19c`（12-01 00:55 构建），`main` 已到 `054bcfc`。中间两次改 CSS 未部署：`370fb18`（+29 行，`button.ark-ctx-note` / `button.ark-session-btn` 级联重申）与 `054bcfc`（+14 行，焦点环扩展到 3 个表单控件）。**门禁抓到了缺陷、也修了，但没部署** —— 实机 `.ark-session-btn` 量到 30px（应 28px）。
- **部署方式：只部署插件 dist，不启动服务**（用户从面板自行启动）。`deploy_local.py --vault ../accept-vault --skip-build`（不带 `--restart`）。
- 部署前门禁：`tsc --noEmit` 0 错 → `npm test` **709/709** → `npm run build` 绿。按「reload 失败不回滚」那条，必须先过构建门禁再 reload。
- 产物变化：**只有 `styles.css`**（`EFF9B47E…` → `593541A3…`）；`main.js` 哈希未变（`CACA3A4A…`，这三个 commit 未动 TS/TSX）；`data.json` 前后一致（`E15CC3AE…`）。
- **真实宿主验收（Obsidian CLI 脚本化断言，非工装、非人眼）**：
  - `.ark-session-btn` **28px**（部署前 30px，修复确认）；13 个 ark 按钮**全部落在 4px 栅格**上（36/28/24）
  - 8 个焦点环选择器全部在 live CSSOM 中；实焦点验证 `.ark-nav-btn`、`.ark-ctx-chip`、注入的 `input.ark-inline-rewrite-instruction` 均为 `solid 2px rgb(79, 138, 139)`（= 强调色 `#4f8a8b`）
  - `.ark-main-container` 内 88 个节点**零横向溢出**
  - `dev:errors` 零错误、`dev:console` 零 error 级消息
  - 截图留证：真实宿主 2561×1368，导航 `对话|历史|记忆|批注|设置` 五 Tab 正常
- **验证方法学踩坑**：只调 `focus()` 读不到 `:focus-visible`（Chromium 启发式），差点误报「焦点环缺失」。必须先派发一次键盘事件（`dev:cdp method=Input.dispatchKeyEvent`）再 `focus()`，才会命中。检测方法错了，不是代码错了。
- **顺手修正的一处误判**：截图里参考文献区的大块紫底是调查时按 Shift 造成的临时选区，刷掉后消失；不是 Ark 的渲染缺陷。doc 里记下以免下次误报。

### 本次实机验收记录（2026-11-30，Spec 3b `coauthoring-and-annotations` @ `51aa10a`）

- **部署方式：只部署插件 dist，不启动服务**（用户从面板自行启动）。`python scripts/deploy_local.py --vault ../accept-vault`（不带 `--restart`）：build → 拷贝 `main.js`/`styles.css` → `data.json` 保留未动（主题 `host` + 强调色 `#4f8a8b` 原样）。
- 部署前环境核验：**无 `ark serve` 在跑**（`Win32_Process` 查无 `ark_core.*serve`），端口 8650 空闲——从面板启动不会走 adopt 分支拿旧代码。
- 产物核验（`main.js` 3.21 MB / `styles.css` 89 KB，均 23:03 新写）：十项特性标识全部命中——批注 Tab（`ark-annotations-view`）、稳定挂载节点（`annotationsPanelMount`）、批注行（`ark-annotation-row`）、CM6 下划线（`ark-ann-underline`）、选区浮条（`ark-selection-bar`）、微伴写（`ark-inline-rewrite`）、改稿双栏 Diff（`ark-turn-diff`）、改稿提示构造（`revisePrompt`）、工作台焦点计数（`open_annotations_count`）、`SplitDiffView`（`ark-diff`）；`styles.css` 含 `focus-visible` 共享焦点环与 `ark-ctx-chip` 栅格修复。
- 自动化证据（部署前于 `main` 上跑）：后端 `pytest packages -n 4` = **1629 passed / 9 skipped / 3 failed**（3 条为基线环境失败，见 `docs/testing.md`「本机已验证的基线失败」）；ark-obsidian **706/706**、ark-ui **141/141**、`tsc` 0、`npm run build` 绿；ruff 与三个检查脚本全绿。
- 工装级（真实 Chromium）：宽 898px / 窄 318px 零水平溢出；15 个交互按钮全部落在 4px 栅格；焦点环 `2px solid var(--ark-accent)` 全部可见（disabled 态除外，属正确行为）。
- 双轴审查修掉的 6 个真实缺陷（详见提交 `185387e`）：`base_hash` 从未写入导致锚定快路径失效、`resolve` 缺路径守卫、改名漏钩子产生的孤儿信封被当成健康项、`.ark-btn`/两个 chip 的 30px 越格、13 个按钮无焦点环。
- **挂起待用户实机确认**（本轮只能给到 jsdom/工装证据）：① 真实 Obsidian 里点击行内下划线的端到端路径（Live Preview 自身点击处理是否吞掉未验证，ticket 05 自评最高残余风险）；② 选区浮条不抢焦点与 `Ctrl+C` 仍可复制；③ `查看双栏 Diff` 的 Obsidian `Modal` 外壳（仅纯数据半有测试）；④ `一键交给 Agent 改稿` 全链路（由 `FakeModel` 脚本驱动，未过真实模型）。

### 本次实机验收记录（2026-11-29，Spec 3a `ui-foundation-and-contract` @ `41b8d60`）

- 部署链：六票 TDD 并行实现（`616ce6f`…`c108fb2`）→ 双轴 code-review（Standards 5 项 / Spec 4 项，9 项发现）修复收口 `41b8d60`；`deploy_local.py --vault ../accept-vault --restart` 一键部署，旧实例（pid 11348）停止，启动行哈希 `code 41b8d60` == HEAD 校验通过，`data.json` 保留。首次部署暴露新前提：`packages/ark-ui` 依赖未装时 esbuild 相对导入解析不到 `preact` 构建即失败——部署前先 `npm install --prefix packages/ark-ui`。
- 产物核验：`dist/main.js` 内联唯一 preact 副本 + ActionConfirmBox/容灾轨迹；`dist/styles.css` 三段拼接（宿主样式 + tokens.css 4 个 `data-ark-theme` 预设块 + splitDiff.css）。
- 服务端/自动化核验：全量后端 `pytest packages -n 4` = **1508 passed**（1 个登记在案的本机环境既有失败 `test_tasks_plan_serve::test_plan_without_agent_budget_refuses`，干净基线 `6109de6` 复现，为第 4 个；交接文档所列 3 个未复现）；ark-ui 94 / ark-obsidian 479 passed；ruff、子进程编码检查、`test_docs_clean` 绿；漂移杀死测试实证门禁（改快照字段名/枚举值 → 后端字节等价 + 前端契约门禁双双标红，恢复后全绿）。
- 工装级（真实 Chromium，非实机）：harness 离线页（`packages/ark-ui/harness/`，生产 CSS 级联 + Obsidian core 模拟）29 张截图覆盖 深/浅 × 4 预设 × 宽/窄，修 5 处渲染缺陷；截图存 `notes-collect/s3a-harness/`（不入库）。
- 用户实机确认：主题 4 预设即时生效并持久化、`host` 零覆写宿主外观、强调色板 + 取色器 + 清除回退干净；历史页红绿词级双栏 diff（中文局部仅高亮改动字词）、快速筛选/切换防竞态、筛选/勾选撤销/冲突清单/空态恢复行为保持；确认卡无损迁移（空白附言干净请求、已决态只显状态）；聊天/历史/记忆/设置四面板 4px 间距、无嵌套边框、次要操作 hover/focus 显隐；`tasks`/`collect` 视图零回归。
- 已知偏离（如实记录）：FilterBar 未迁入历史页（原生 `select`+`onchange` 交互模型与分段按钮模型不匹配，强迁改变行为）；连接错误空态因出口按钮条件渲染未套 EmptyState；`ark.error` 读取层保留遗留形状防御降级（契约只认统一形状）。
- 挂起：容灾切换（`ark.failover`）与统一错误提示的实机自然观察留待日常使用（自动化夹具与工装证据齐备）；改 ark-ui/ark-obsidian 样式后需重跑 `npm run harness` 刷新已提交的静态产物。

### 本次实机验收记录（2026-11-29，Spec 2 `agent-harness-v2` @ `09c1227`）

- 部署链：`f164c8d`（Spec 2 全票合入）→ 验收期修复 `9590a1b`/`d231a93`/`09c1227`，每轮启动行哈希校验通过；**生命周期归面板自管**（用户从面板启动/停止，pid + 身份记录就位；部署脚本只负责部署重启，重启后用户从面板再启动一次即恢复管理——脚本启动的实例面板"停止服务"按安全设计不可停，见「已知陷阱」）。
- 服务端核验：tiers 降级、doctor 双形态、`/v1/models/check` 两轮真实探活（官方端点 + mxzzz.xyz 中转 3.1s ok）、steer 409、点踩侧车落盘 + API 可查、Git/长期记忆日志零污染。
- 用户实机确认：工作台感知（划选/当前笔记直达）、参考胶囊先于正文、运行中 Enter 插话、轨迹展开（8 步 16 工具无报错）、点踩含分类理由、「核查源笔记」、重启续聊微摘要、配置面板切换模型端点。
- 验收期修复 5 个实机缺陷（类型说谎/胶囊刷屏/插话无入口/配置写入器追加重复键/ark.error 双形状），全部带回归测试入库；细节见 `docs/design.md` §14 Spec 2 修订。
- 挂起：附言载体（外部 MCP 工具）、collect/tasks 挂载按钮、压缩/容灾/think 自然观察、ark_plan 自然触发。

### 本次实机验收记录（2026-11-28，Spec 1 `core-foundation-v2` @ `f839083`）

- 环境：`E:\vibe_coding\ark-v2\accept-vault`，经临时工作树 `deploy-s1`（`f839083`）构建部署，`deploy_local.py` 启动行哈希校验通过；部署前端口空闲（无 adopt 陷阱），插件 `main.js` 替换、`data.json` 保留。
- 服务端核验（编排者）：`read` 的 `_meta.content_hash` 在场（补上 2026-11-26 记录中"尚未实机验收"的欠账）；`outline` 结构大纲零正文读取；`query_notes`/`links` 在线；33 个工具 `_meta.ark` 契约完整；vault 外路径被拒。
- 用户实机确认：结构问答走大纲不盲读；属性问答复走 `query_notes`；vault 内真实编辑直接落盘（确认卡只在 `external_write` 出现为正确行为，安全网 = git 提交 + `undo`）；`undo` 撤销可恢复；外部写动作（`bili_transcribe_start`）弹确认卡；vault 外读取被拒。
- 结论：**Spec 1 实机验收通过**，四级证据齐备。
- 同日配置变更：`ark.toml` 预算三项改为天文数字（部署版语义是"无预算 = 拒绝"，故用等效关闭而非删键），服务重启后生效。

### 本次实机验收记录（2026-11-26，Ark v2 agent 优化）

- 环境：`E:\vibe_coding\ark-v2\accept-vault`（242 篇笔记，204 万字），部署代码 `09a4f16`，启动行哈希校验通过。
- 首轮常驻层正常显示；确认卡片可暂停并续接；一键撤销可用；会话断点可跨宿主恢复——四项均经用户实机确认通过。
- 服务端契约核验：31 个工具全部携带 `_meta.ark`（`read` 15 / `vault_write` 15 / `external_write` 1），`read` 的 `_meta` 带 `path` / `total_lines` / `shown_range`。（`content_hash` 是此次部署之后才加入的字段，`09a4f16` 不返回它；该字段尚未做过实机验收，不要按已验证记载。）
- 事故与教训：部署重启导致 AstrBot 会话失效，见「已知陷阱」最后一条。
