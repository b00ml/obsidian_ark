# Ark v2 设计文档

> 状态：设计基线 v0.9 · 2026-11-25 · 原 v0.5–v0.8 修订见 §14；Agent 专项优化见 §6.1，其中多数机制已「代码实现与自动测试通过」，逐项状态以 §6.1 的实施状态为准，目标宿主实机验收与参数标定仍待完成；数据待定项见 §14
> 背景分析见 v1 仓库 `main/docs/research/重构/`

## 0. 定义

个人跨设备、多源知识沉淀与持续思考复用系统。轻内核 + MCP 开放协议 + Git 事后回滚。

两个核心需求：**知识的收集、处理与复用**，以及**多端整合**（多个宿主和渠道共用一个大脑）。现阶段的"多端"指不同 agent（Claude Code、Codex、dsh、自带 agent）、Obsidian、QQ（经 AstrBot）和邮件这些渠道；Obsidian 移动端暂不适配。复用既包括检索问答和接续思考，也包括把结果送出 vault，比如发邮件或推送摘要。

- 可以独立使用：自带 agent loop 和 Obsidian 插件。
- 可以按功能扩展：任务管理、产出工坊、采集这类需要界面、定时运行和 Ark 自身能力的功能，做成 Ark 插件（§10.3），可单独启用和卸载。
- 也可以整体作为标准 MCP 服务，给外部 Agent（Claude Code、AstrBot 等）调用。
- "多分身"指多个宿主共用一个大脑：同一套记忆和 Live State，换宿主、换设备都能接着想。实现方式是只跑一个 Ark 服务，所有宿主和设备都连它，而不是在设备之间同步状态（见 §3.3）。

Ark 本身就是一个 agent：Core、自带 agent 和 Ark 插件运行在同一个常驻进程里（§3.3）。只想把 Ark 当 MCP 服务用时，不启用 agent 和插件即可。

### 0.1 产品范围与重构边界

- **目标用户**：已有 Obsidian 知识库的个人用户，每人管理自己的资料和模型配置。公开发布需支持安装与理解，暂不引入多人协作和账号体系。
- **交付顺序**：知识问答 → 素材采集与跨宿主接续思考 → Obsidian 界面 → 邮件和推送。先跑通知识问答，紧接着接入采集，让收集和复用尽早一起验证。
- **迁移边界**：继续使用现有 Markdown 笔记，新版状态从空开始；旧插件配置、会话、记忆和内部接口不要求兼容。旧版字幕与文章抽取代码仅作为可复用素材。
- **首次公开安装**：面向愿意配置本地服务的个人用户，接受 Python、Git 等前置依赖并自行提供模型配置。先交付一条完整可复现的安装路径；“不超过 5 步”从依赖就绪后计算，一键安装和免命令行体验留待后续。
- **普通问答默认只读**：用户明确要求保存、修改或整理时，才进入对应写入流程；随后在授权范围内直接执行，以 Git 撤销兜底，无需逐次工具调用审批。

## 1. 设计原则

1. **文件即真源。** vault 里的 Markdown 是唯一真相。索引、缓存都是派生物，删了能重建。
2. **授权范围内写入，事后撤销。** 普通问答默认只读；用户要求写入后，在对应范围内直接执行，每次操作自动建一个快照，可以一键回滚。vault 以外的写动作 git 撤销不了，改为执行前确认（§2 第 3 条）。
3. **可执行能力经 MCP 暴露，工作流写成 Skill。** 自家 agent 和外部宿主用同一套 MCP 工具和同一批 Skill，没有内部捷径。Ark 插件注册的工具同样导出成 MCP。不是所有扩展都要做成 MCP，分类见 §10。
4. **推断和结论分开。** Agent 的猜测和用户确认过的结论在数据上区分开；已确认记忆保留用户明确表态的依据或针对具体条目的确认记录。
5. **做减法。** 每加一个状态、开关、配置项，都要有当下的真实需求。用不上的就删。

## 2. 硬约束

只有下面这些，其余都靠事后回滚兜底。

| # | 约束 | 原因 |
|---|---|---|
| 1 | 原始素材目录（如 `raw/`）只读，由路径守卫强制 | 原始素材丢了无法恢复 |
| 2 | 每次 vault 写入都能撤销：一次用户操作、一次插件请求或一次定时任务运行对应一个快照（现阶段用 git，§4.4） | 这是回滚的前提 |
| 3 | 发邮件、发消息、对外发布等外部写动作，在 ark-agent 中执行前需用户确认；定时任务在用户启用时一次性授权；外部宿主调用时由宿主负责审批（§6） | git 管不到 vault 以外的东西 |
| 4 | Ark 自己发起的模型调用受单次会话和每日 token 预算限制，包括自有 loop、记忆抽取与插件 `ctx.llm`（插件调用与对话共享 `[budget.agent]`）；外部宿主的模型调用由宿主管理 | 防止 Ark 自有调用失控，不承诺约束外部宿主的计费 |
| 5 | 凭据只放 `.env`，不进仓库、不进 vault、不进日志 | 防止泄露 |

另有一条生态规则，不做代码强制：安装第三方 MCP 或 Skill 前，人工看一眼来源和它要的权限。

## 3. 架构分层

```
ark-obsidian   TS 插件：聊天面板、命令按钮、记忆面板、历史面板，以及 Ark 插件的视图（M2a 起基础面板，M2b 起插件视图）
      │  HTTP → ark serve（MCP、/v1、/v1/plugins）
ark serve      一个 Python 常驻进程，内含：
  ark-agent      agent loop、Skill 加载、外部写动作确认、调度器、Ark 插件宿主（M2a 起 loop，M2b 起调度和插件）
      │          只经 MCP 客户端接口调用 Core，不直接调内部函数
  ark-core       vault / context / memory / history + MCP 工具（M0 起）

扩展 MCP       各自独立的子进程，不写 vault（采集类 M1，邮件 M3），由 ark serve 按 ark.toml 拉起
               采集类（ark-bili、ark-article）只返回素材
               外部写动作类（如邮件）只作用于 vault 以外的系统
外部宿主只连接 ark serve 这一个入口，扩展的工具由 Core 转发发布；宿主再加载 skills/
```

ark-core、ark-agent 仍是两个独立的包，边界照旧（§3.2）；部署上合成一个进程，只有一个端口、一个 token、一个开机自启项。

### 3.1 仓库结构

```
main/                未来公开仓库的根目录
  packages/
    ark-core/        四子系统 + 批注受管存储 + MCP server
    ark-agent/       loop + /v1 SSE + 调度器 + 插件宿主 + 后台异步作业引擎
    ark-ui/          Preact 共享组件原语 + --ark-* 语义 Token + 视觉验收工装
    ark-obsidian/    TS 插件 + CM6 批注适配器 + 插件视图加载
    ark-bili/        扩展：B 站元信息、字幕、转写（M1 起在 packages/ 下，不单设 extensions/）
    ark-article/     扩展：公众号/网页文章抓取清洗（同上）
    ark-testkit/     扩展包共用的测试夹具（stdio MCP 客户端、假的 HTTP 上游）
  plugins/           Ark 插件，每个一个目录：后端（Python）+ 界面（TS），见 §10.3
    tasks/           任务管理（M2b 已交付）
    collect/         采集（M3 已交付）
    gardener/        知识园丁（Spec 4 已交付）
  skills/            SKILL.md，所有宿主共用
  examples/          各宿主的连接示例（astrbot/、codex/、dsh/）
  evals/             手写用例（run.py）+ 轨迹升格的回归用例（cases/、loop.py）+ 门禁（gate.py）
  docs/
  AGENTS.md
```

各宿主的连接示例与所需插件清单在接入时按官方格式提供，共享上述 Core 与 Skill 内容；不以两份相似清单代替实际验收。工作区外层 `ark-v2/` 不属于未来公开仓库内容。

Python 部分用一个 uv workspace 管理，不改 `sys.path`。插件用 npm 单独构建。

### 3.2 依赖规则

- `ark-agent` 不 import `ark-core` 的内部模块，只通过 MCP 客户端接口调用（同进程时走进程内传输，不经网络）。这样外部宿主能用的工具和自带 agent 完全一致。
- 扩展不 import `ark-core`，也互不 import。扩展只返回内容（文本、元信息），由调用方通过 `ark-core` 写入 vault。
- vault 文件只有 `ark-core` 会写（用户在 Obsidian 里手动编辑除外）。
- ark-obsidian 的记忆面板和历史面板直接调用 ark-core 的 MCP 工具，和外部宿主走同一套工具，不经 agent loop。
- Ark 插件后端只通过 `ctx` 使用 Ark 能力，不直接 import `ark-core` 或其他插件；写 vault 也经 ark-core。插件之间不互相依赖。

### 3.3 进程和端口

| 进程 | 传输 | 默认监听 |
|---|---|---|
| ark serve | `/mcp`：MCP Streamable HTTP，Core 工具和 Ark 插件工具都在这里；`/v1/chat/completions`：OpenAI 兼容 SSE（M2）；`/v1/plugins/<name>/...`：插件界面接口（M2） | `127.0.0.1:8650` |
| 扩展 | MCP stdio，只被 Core 连接 | 由 `ark serve` 按 `[core] extensions` 作为子进程拉起，宿主不直接连 |

M0、M1 的 `ark serve` 只有 `/mcp`；M2a 起 agent 加进同一个进程（`/v1/models`、`/v1/chat/completions`、`/v1/actions/<id>`，仅在 `ark.toml` 配了 `[model] chat` 时加载，否则 `/v1/*` 返回 404“未配置对话模型”），插件宿主随 M2b 加入。`ark.toml` 里不启用 agent 时，进程只提供 Core 工具。M2a 已实现，人工验收见 `docs/acceptance-obsidian-m2a.md`，尚未验收。

HTTP 端口默认只绑本机。无论是否开放到局域网，都使用 Bearer token：`ark init` 生成 token 写入 `.env`，宿主配置引用它。本机其他进程和浏览器页面也能访问 `127.0.0.1`，所以本机不免 token。

服务保留 Host / Origin 校验，防 DNS rebinding。校验覆盖服务的全部 HTTP 路由：`/mcp` 与所有 `/v1/*`（含 `/v1/chat/completions`、插件接口与声明的界面资产）共用同一套规则，不只是插件接口与 `/mcp`。默认允许本机地址和 Obsidian 的 `app://obsidian.md`；开放到局域网或 Tailscale 时，在 `ark.toml` 里填监听地址和允许的主机名。

**只有一台机器跑大脑。** 一个知识库的 ark-core 和 git 只在一台主机上运行，其他设备和宿主连接它。笔记内容可独立同步，同步配置需排除 `.git/` 和 `.ark/`；主机离线时，其他设备仍可使用已有笔记，但接续、记忆和 Ark 写入均需等待主机恢复。取舍见 [ADR 0001](adr/0001-single-host-state.md)。

**单进程运行路径**：从 M0 起，同一知识库只有一个常驻 `ark serve`，本机和远程宿主都通过 HTTP 连接它；首发不提供各宿主自行启动 stdio Core 的路径。

- **实例锁**：`ark serve` 启动时对 `<vault>/.ark/core.lock` 加文件锁，并写入 pid 和端口。锁已被占用就拒绝启动，报告占用它的进程。进程退出后锁由操作系统释放，不会残留。
- 锁只防同一台机器上的重复启动。`.ark/` 不参与同步，所以另一台设备上误启动的 Core 挡不住，靠上面的单主机约定和安装文档说明。
- **常驻方式**：交给操作系统的开机自启（Windows 任务计划程序、macOS launchd、Linux systemd 用户服务），配置示例见 [autostart.md](autostart.md)。`ark serve` 只是前台进程，不自带守护、重启或进程管理。

## 4. 四子系统接口

下面列的都是 ark-core 暴露的 MCP 工具。参数是草案，实现时以代码为准；§4.2、§4.3 中 M1 已实现的工具，参数已按实现回写。

### 4.1 vault：知识库读写

**M0 资料范围**：处理可读 Markdown 正文及基础元数据；原始素材目录保持只读。M0 不解析 PDF、OCR、音频或视频，采集与转换能力在后续扩展阶段接入。

| 工具 | 参数 | 说明 |
|---|---|---|
| `search` | `query, path?, tags?, limit=10` | 检索。FTS5 派生索引，每篇笔记一行；连续中文按单字与相邻双字词元建索引，拉丁词与数字保持整词。标题/标签/路径/正文为四个加权列，先全词 `AND`、不足再 `OR` 补齐。返回路径、标题、片段、行号、`summary`、章节面包屑 `section`、相关度 `score` 与排位 `rank`（显式 `draft`/`archived` 只在同等命中层级内让位） |
| `read` | `path, range?` | 读整篇或指定行段 |
| `outline` | `path` | 结构大纲：总行数、`content_hash`、frontmatter 键名、`summary` 与标题树（每节 1-based 起止行与字数），跳过代码围栏 |
| `query_notes` | `folder?, tags_all?, tags_any?, where_props?, status?, orphan?, sort_by?, descending?, limit=50` | 派生属性索引上的结构化筛选与排序，返回路径、标题、目录、摘要、状态、标签、排序位、出入度与 `content_hash`。标 `ark_ai: false` 或落在 `[core] ai_exclude` 里的笔记不在其内 |
| `write` | `path, content, mode=create\|overwrite\|append, expected_hash?` | 写笔记；传 `expected_hash` 时若文件已变则拒绝（`VAULT_CONTENT_CONFLICT`），`create` 不接受该参数 |
| `patch` | `path, find, replace` 或 `heading, content` 或 `edits`，均带 `expected_hash?` | 局部修改；`edits` 为 `[{find, replace, near_line?}]`，同一次调用多处原子替换 |
| `move` | `src, dst` | 移动或重命名，同时更新反向链接 |
| `delete` | `paths: [{path, replacement?}, …]` | 删除一篇或多篇笔记；指定替代笔记时把指向它的链接改指向替代笔记，批注文件随笔记同删同还原，一次调用一个快照 |
| `links` | `path` | 出链和反链；私密笔记不作为邻居出现 |
| `set_props` | `path, props, expected_hash?` | 修改 frontmatter |

内部机制：

- **路径守卫**：所有路径解析后必须在 vault 根目录内，`raw/` 等只读目录拒绝写入。通用工具（`read`、`write`、`patch`、`move`、`delete`、`links`、`set_props`）还拒绝以下路径，读写都不行：
  - 任何一段以 `.` 开头的路径（`.git/`、`.ark/`、`.env`、`.obsidian/` 等），防止读走 token、改 git 配置执行命令；
  - 根目录的 `ark.toml`，防止改掉只读目录等安全配置；
  - `ark/` 状态目录，线程、记忆和确认日志只能经 context、memory 的专用工具读写，防止绕过推断和确认的规则。
  - `write`、`patch` 只写 `.md` 文件。
- **索引**：SQLite 文件放在 `<vault>/.ark/index.db`，按文件修改时间增量更新，删除后可以完整重建。记忆条目在同一个文件里另有一张独立的 `memories` 全文表，不和笔记混在一起。
- **笔记检索范围**：普通笔记检索排除整个 `ark/` 状态目录和以 `.` 开头的目录（含会话记录与运行轨迹）；Ark 插件数据放在可见的插件数据目录（§10.3），是普通 Markdown，照常收录；索引只收录这个范围，短查询扫描的是同一张表，范围自然一致。记忆通过专用工具或 `recall` 读取，并保留 `inferred` / `confirmed` 标记，不能把推断当作笔记事实返回。

### 4.2 context：上下文组装

| 工具 | 参数 | 说明 |
|---|---|---|
| `resume` | `thread?, budget=2000` | 返回常驻层：已确认的偏好 + 所选话题线程的 Live State，以及该线程当前的 `rev`（断点文件内容的 hash）。已启用插件的 `context.md` 随插件机制在 M2b 加入，M1 不含。指定 `thread` 时恢复该线程（不存在则报错）；未指定时，恰有一个活跃线程就恢复它，有多个活跃线程时只返回已确认记忆和可选线程列表（`candidates`），由用户明确选择，不静默恢复全局最近线程，没有活跃线程时只返回已确认记忆。超出预算时先截断记忆，再截断断点，并在 `truncated` 里说明；有待合并更新时连同提示一并返回 |
| `checkpoint` | `thread, state_patch?, base_rev?, title?, status?, resolves?, excerpt?, host` | 更新 Live State（`state_patch` 只覆盖传入的段落，键必须是 §5.3 的五个段落名之一，否则报错且什么都不写）；`title`、`status`（`active`/`parked`/`done`）改写 frontmatter；`state_patch`、`title`、`status` 至少给一个。`base_rev` 与当前 `rev` 不一致或缺失时不覆盖，写入待合并文件（§5.3）。线程不存在时新建，无需 `base_rev`。`resolves` 是已合并的待合并更新 id 列表，和合并后的断点在同一个快照里删除对应文件。`excerpt` 是用户本人说过、可能跨话题有用的原话，只作为记忆抽取的输入，不写入磁盘。返回提交部分（`status`：`saved` 或 `pending`，`rev`）和 `extraction`（`done` 带条目 id，`skipped` 或 `failed` 带原因）两个独立结果 |
| `recall` | `query, budget=4000` | 按需层：合并长期记忆检索和 vault 检索的结果，记忆与笔记各占一半预算，用不满的部分让给另一边；结果标明来源（记忆 id 或笔记路径）和状态，推断类条目的文本以 `[推测，未确认]` 开头 |
| `threads` | `status=active` | 列出线程（slug、标题、状态、更新时间、更新者、待合并更新数），按更新时间倒序 |

**保存承诺**：提供明确的“保存当前进度”操作；仅在保存成功后承诺其他宿主能够恢复该断点。自动保存用于便利，异常退出时恢复到最后一次成功保存的位置，不承诺保存尚未提交的聊天内容。

**保存与抽取分离**：断点保存不依赖记忆抽取成功；未配置模型、预算不足或抽取失败时，仍须明确报告断点是否已保存，以及抽取已跳过或失败。已成功保存的断点继续可恢复，不因抽取失败而回滚或被报告为未保存；过期更新仍按待合并规则处理。

### 4.3 memory：长期记忆

**记忆范围**：长期记忆保存值得跨话题复用的个人偏好、背景和长期约定。单个话题的假设、未决问题和下一步属于话题线程，资料知识保存在笔记中；自动抽取的条目一律是 `inferred`，经用户确认后才可成为 `confirmed`。

| 工具 | 参数 | 说明 |
|---|---|---|
| `remember` | `text, kind, quote?, source?, supersedes?, host` | 写一条记忆，状态一律是 `inferred`；没有直接写 `confirmed` 的参数。`supersedes` 指向被修订的已有条目 id，此时写成候选，原条目不动 |
| `search_memory` | `query?, status?, kind?, limit=20` | 检索当前记忆，返回条目状态，推断带未确认标记。不带 `query` 时按更新时间列出，供记忆面板使用 |
| `confirm` | `id, quote?, host` | 用户确认展示的具体条目后转为已确认，在 `feedback.jsonl` 记下确认依据和确认通道（`via`）；UI 确认动作无需伪造用户原话。已是 `confirmed` 的条目报错；若该条目带 `supersedes`，被取代的旧条目在同一个快照里删除 |
| `edit` | `id, text?, status?, host` | 用户明确修改具体条目时原地更新 `text`；模型修订已确认内容时用 `remember` 的 `supersedes` 另存推断候选，不覆盖原条目。`status` 只接受 `inferred`，用于把已确认条目降回推断。修改前后的状态、文本和依据记入 `feedback.jsonl` |
| `forget` | `id, host` | 停止把该条目作为当前记忆使用，并删除当前文件，在 `feedback.jsonl` 记 `reject`；历史副本仍可能存在（见下文），返回信息会说明这一点 |

记忆抽取是 `checkpoint` 的可选步骤，独立于断点保存报告结果：一次 LLM 调用（LiteLLM，30 秒超时）读取 `checkpoint` 的 `excerpt` 和已有记忆文本（按预算截断），产出候选条目 `{text, kind, quote}`，丢弃与已有条目文本完全相同的，其余写入，状态一律是 `inferred`，`source` 记为 `extract (thread <slug>)`，同一次抽取的所有条目合成一个快照（`ark(<host>): extract <n> memories`）。`excerpt` 为空、没有配置抽取模型（`ark.toml` 的 `[model] extract`）、没有配置每日预算（`[budget.extract] daily_tokens`）或当天预算已用完时跳过；模型输出无法解析或调用失败时报告失败，不写任何条目。`excerpt` 只在内存里经过，不写入磁盘，抽取不以保存完整会话为前提。默认走 API，本地模型可选（配置见 §6）。这是 ark-core 唯一一处调用 LLM 的地方（自带 Agent 的断点整理复用同一次调用路径与同一个每日计数），调用纳入 Ark 自有预算（当天用量累计在 `.ark/extract-usage.json`，不进 git，最后一次调用可能略超）；断点保存和其他非模型功能不受影响。

**忘记的承诺**：`forget` 停止将指定条目作为当前记忆使用并删除当前文件，不承诺删除 Git 历史、确认记录或会话记录中的既有文本副本。界面明确说明这一范围，普通记忆检索不把已删除条目的历史副本当作当前记忆；彻底清除所有历史副本不进入 MVP。

**确认能保证到什么程度**：Core 分辨不出 `confirm` 背后是不是用户本人的表态，外部宿主的模型也可能自行调用它。所以设计不靠拦截，而是让确认可追查、可撤回：

- 每次确认在 `feedback.jsonl` 记录 `via`：`obsidian` 表示记忆面板里的点击，其他值是调用方报告的宿主名。这个值由调用方自报，用于追查，不作为身份认证。
- 记忆面板可以按 `via` 筛选，一键把某个宿主确认的条目降回 `inferred`。
- `ark-protocol` Skill 规定：只有用户明确表态，或者确认了展示给他的具体条目，才调用 `confirm`。

### 4.4 history：快照和回滚

| 工具 | 参数 | 说明 |
|---|---|---|
| `history` | `path?, source?, limit=20, diff=false` | 列出 ark 产生的快照；`source` 按来源筛选（宿主名或 `plugin:<name>`）；`diff=true` 时附带改动，供历史面板查看。M1 的实现只有 `path, limit, diff`，`source` 筛选随 M2a 加入。agent 一轮对话的多次写入合并为一个快照（`source` 为 `ark-agent`）；历史面板撤销需二次确认。
| `undo` | `commit` 或 `from, to` | 撤销一个快照或一段连续快照，不改写历史（git 实现为 `git revert`） |

规则：

- **一次操作一个快照，尽量少提交。** 快照的单位是一次操作，不是一次工具调用：
  - 自带 agent 的一轮对话、一次 Skill 执行、一次插件请求或一次定时任务运行，期间所有 vault 写入合成一个快照；
  - 插件操作的作用域由宿主在受信分发层绑定：一次插件 HTTP 请求、外部 MCP 的单次插件工具调用或一次调度运行各自以 `plugin:<name>` 为来源开启操作并合并为一个快照；自带 agent 在一轮内调用插件工具时继承该轮的 `ark-agent` 操作，不嵌套提交。操作身份走受信进程内通道，外部 HTTP/MCP 输入不能伪造。无写入不产生快照；中途失败时已发生的写入收束为一个快照供撤销并明确报告，不宣称 Git 快照提供事务回滚；
  - 外部宿主经 MCP 调用 Core 工具时 Core 看不到操作边界，每次写工具调用一个快照；
  - 用户手动编辑不自动提交，只在 Ark 下次写同一文件前保存修改前版本（见下一条）。
- 提交信息格式为 `ark(<source>): <操作> <路径或摘要>`。`source` 是宿主名或 `plugin:<name>`，历史面板据此筛选。
- **存储可替换。** history 对内只有三个操作：建快照、列快照、撤销；另有一个宿主内部只读观测 `operation_writes(vault)`——回答"当前操作已写过哪些路径"，供宿主核对库内写入结果，它不是宿主工具、不进 MCP 面。现阶段用 git 实现；以后换成云端存储等其他后端时，换掉这一层实现，工具接口不变。设计里其他地方说"git 快照"的，都指这一层。
- 写入前，允许保存本次操作涉及文件的修改前版本，包括其中的用户手动修改；快照仅覆盖这些文件，其他文件的未提交修改留在原处。
- 撤销遇到后续编辑冲突时保留现场，返回冲突文件并提示处理，不强行合并。
- vault 不是 git 仓库时，`ark init` 会初始化一个。

## 5. 数据模型

### 5.1 vault 内布局

```
<vault>/
  ...用户自己的笔记，ark 不规定结构
  ark/
    threads/<slug>.md        Live State，每个线程一个文件
    threads/<slug>.pending/<time>-<host>.md   过期的并发更新，等待合并（§5.3）
    memory/<id>.md           长期记忆，每条一个文件
    feedback.jsonl           确认、驳回、修改记录，用于校准
  Ark 工作区/                 Ark 插件数据目录，名字由 ark.toml 的 plugins.data_dir 决定（§10.3）
    <name>/                  每个插件一个子目录，普通笔记，可检索、可撤销
      settings.md            插件设置（frontmatter）
      context.md             可选，插件提供给常驻层的上下文
      scheduler.md           旧版可选文件，仅作一次性迁移来源；新进度在 Git 忽略的 `.ark/schedules/`（§10.3）
      notifications.md       可选，通知通道的待发/已确认记录（frontmatter，§10.3）
      tasks/                 tasks 插件（名字即 tasks）的数据目录：任务笔记每项一个 Markdown 文件
      collect/               collect 插件的数据目录：采集条目每项一个 Markdown 文件（frontmatter 记来源链接、状态与元数据），categories.md 是保留的分类定义（frontmatter 的 categories 列表）
  .ark/                      加入 .gitignore，同步工具也要排除
    index.db                 派生物，可以删掉重建
    core.lock                实例锁（§3.3）
    extract-usage.json       记忆抽取当天的 token 用量，派生物，不进 git（§4.3）
    sessions/<session_id>.json        会话记录：问答文字、工具摘要与用量；不存工具结果正文
    traces/<date>/<turn_id>.json       本地运行轨迹；用于调试与评测升格
```

**留存范围**：会话记录默认保存用户与助手的问答文字及工具摘要，以支持聊天会话跨重启恢复；不保存工具返回正文。运行轨迹记录单轮实际送模上下文、工具结果与执行状态，留在本地供用户和开发者调试及评测，不作为共享或上传遥测。两者都不替代话题线程与思考断点；完整会话原貌只保留在 Agent 活跃进程内存中。

外部写动作不在 vault 里另建日志：ark-agent 在自己的运行日志里记录执行过的外部动作和确认结果，发出的内容以外部系统的记录为准（比如邮箱的"已发送"）。

`ark/` 只放 Ark 内部状态，可以在 Obsidian 设置里排除出搜索和图谱，避免干扰日常浏览；用户要看、要改的插件数据都在插件数据目录里，不受这个排除影响。

### 5.2 记忆条目

```markdown
---
id: m-20261028-a1b2
kind: preference        # 建议值：preference / fact / decision / person / project，不强制
status: inferred        # inferred | confirmed，只有这两个状态
quote: "我更喜欢先看结论，再看细节"   # 可选的依据片段，本示例仍是推断
source: "本次对话中的用户表态"         # 来源或确认记录；无需依赖会话记录
host: claude-code
created: 2026-10-28T14:32:00+08:00
updated: 2026-10-28T14:32:00+08:00
supersedes: m-20261020-x9y8   # 可选，候选替代关系须经用户接受才生效
---
用户偏好先给结论，再展开细节。
```

规则：

- `remember` 和记忆抽取只写 `inferred`，转为 `confirmed` 只能经 `confirm`。
- **确认语义**：用户明确表达某项偏好、事实或约定，或确认展示出来的具体条目，才可记为 `confirmed`。用户表态的范围必须支持所记内容，引用仅用于追溯，不能仅凭子串存在就升级状态。
- 自动抽取即使附有引用仍保持 `inferred`；UI 点击确认可记录针对该条目的确认动作，无需虚构一句用户原话。
- **修订与替换**：模型对 `confirmed` 条目的改写、去重或替换建议另存为 `inferred` 候选，保留原已确认条目并继续使用；候选中提出的替代关系不自动生效。仅在用户明确修改原条目或接受展示的替换内容后更新当前记忆。
- 替换候选在创建时（`remember` 的 `supersedes`）就在新条目里写 `supersedes`，旧条目不动；用户接受后经 `confirm`，在同一个快照里删除被替代的旧文件；旧内容仍可在 Git 历史中找到，不增加“已废弃”状态。
- 每次驳回、修改、确认或降级，在 `feedback.jsonl` 里追加一行：`{ts, id, action: reject|edit|confirm|downgrade, via, before, after}`，`via` 的含义见 §4.3。用户修改内容并确认该具体条目后才转为 `confirmed`；模型改写本身不构成用户确认。

### 5.3 Live State（思考断点）

**归属**：思考断点属于有名称的话题线程，不属于宿主或聊天窗口；不同宿主可以继续同一个话题线程。线程中保存该话题的假设、未决问题、待定决策、下一步及已确认结论。

```markdown
---
thread: ark-v2-design
title: Ark v2 设计
status: active          # active | parked | done
updated: 2026-10-28T15:10:00+08:00
updated_by: obsidian
---
## 当前假设
- loop 放在 ark-agent，核心只暴露 MCP

## 未决问题
- 中文短查询要不要加 jieba

## 待定决策
- 常驻层预算定多少

## 下一步
- 写 M0：vault + history

## 已确认
- 同一知识库采用单个常驻 HTTP Core，本机和远程宿主都连接它。
```

规则：

- `checkpoint` 只覆盖传入的段落，其余段落保持不变；frontmatter 只有 `thread`、`title`、`status`、`updated`、`updated_by` 五个字段，新建线程时 `title` 取 slug，`status` 为 `active`。线程 slug 须匹配 `[a-z0-9][a-z0-9_-]{0,63}`，`rev` 是线程文件内容的 SHA-256 前 16 位。
- **并发更新**：两个宿主基于同一断点保存时，后到的过期更新保留为待合并内容并明确提示冲突，不能覆盖先保存的内容。合并完成前仍使用原有断点，模型不自行裁决矛盾结论。
  - 检测：`resume` 返回 `rev`，`checkpoint` 带回 `base_rev`；线程已存在而 `base_rev` 缺失或与当前 `rev` 不一致，就是过期更新。比较在写锁内进行。
  - 留存：过期更新写到 `ark/threads/<slug>.pending/<YYYYmmdd-HHMMSS>-<host>.md`，和断点一样进 git；文件的 frontmatter 记录 `thread`、`host`、`base_rev`、`created` 以及传入的 `title`、`status`，正文是传入的段落。`checkpoint` 的返回结果区分 `status: saved`（已保存）和 `status: pending`（已留存待合并，带 `pending_id`）。
  - 合并：由用户在任一宿主里决定怎么合并；宿主用当前 `rev`、合并后的段落和 `resolves`（待合并更新 id 列表）调用 `checkpoint`，断点写回和待合并文件的删除在同一个快照里完成。若此时 `base_rev` 又已过期，`resolves` 被忽略，这次更新本身成为新的待合并更新。撤销一次 `checkpoint` 会改变线程的 `rev`，旧 `rev` 随即过期，所以宿主撤销后须重新 `resume`。
  - 验收须覆盖同时保存。
- “已确认”段记录该话题中已确认的结论；属于跨话题长期记忆的内容引用记忆条目，其余话题结论留在线程中。
- `parked` 和 `done` 状态的线程不进常驻层。

### 5.4 两层上下文

| 层 | 内容 | 何时进入上下文 | 默认预算 |
|---|---|---|---|
| 常驻层 | `confirmed` 的偏好 + 当前线程的 Live State + 已启用插件的 `context.md`（如今天的待办；M1 没有插件，M2b 加入） | 每次会话开始时 `resume` | 2k token |
| 按需层 | 其余记忆（含 `inferred`）和 vault 笔记 | 记忆与笔记经 `recall`，普通笔记经 `search` | 每次 4k token |

- `inferred` 条目永远不进常驻层。
- 插件上下文不提高默认预算（M2b 已实现）：`resume` 用记忆与断点装配后的剩余额度装入已启用插件的 `context.md`，按启用顺序截断，截断时在结果的 `truncated` 里说明，返回的 `plugins` 节带 `[<插件名>]` 头。宿主只提供已成功启用且声明发布、文件存在的插件清单；Core 只读文件并执行预算规则，不加载插件代码、不理解任务状态。完整清单经插件查询工具获取（如 `tasks_today`）；停用插件后不再注入，其数据仍可作普通笔记检索。
- token 数是估算，不引入分词器：每个中日韩字符算 1 token，其余字符每 4 个算 1 token。
- `inferred` 条目在按需层出现时，前面加上 `[推测，未确认]`。
- 笔记经 `search` 获取，记忆经专用工具或 `recall` 获取；两类结果合并时仍保留来源与确认状态。会话记录、运行轨迹及确认日志不进入普通笔记检索，Obsidian 的目录排除设置不能代替 Core 的检索范围。
- 这是防止跨会话记忆污染的主要机制。效果用指标衡量（见 §12），不宣称"消除"污染。

## 6. ark-agent

**交付阶段**：保留 Core／agent／Obsidian 三层，M0、M1 先借外部宿主验证；M2 再实现自有简单 loop，模型调用统一经 LiteLLM。行数仅用于观察复杂度，不为满足固定行数压缩代码。

**配置**：三个文件，放在 vault 主机上，由 `ark serve` 读取。

- `ark.toml`：Ark 自身的配置，由用户手写，程序不改写它（`ark init` 只在不存在时生成最小文件）。ark-core 读 vault 路径（`vault`，相对路径以 `ark.toml` 所在目录为基准）、只读目录、监听地址、抽取模型（`[model] extract`、可选的 `extract_api_base`）和抽取预算（`[budget.extract] daily_tokens`）；ark-agent 读对话模型、对话预算、免确认工具名单和启用的插件。插件自己的设置不放这里（§10.3）。
- `mcp.json`：只有 ark-agent 读，列出要连接的 MCP server，采用 `mcpServers` JSON；字符串里的 `${VAR}` 从 `.env` 展开。这是 ark-agent 自己的配置约定，不承诺可在所有外部宿主间直接复制。
- `.env`：API key、token、cookie。

```toml
vault = "D:/notes"
readonly = ["raw/"]

[core]
listen = "127.0.0.1:8650"
allowed_hosts = []            # 开放到 Tailscale 时填主机名
ai_exclude = ["私人", "日记/账本"]   # 这些目录下的笔记对 AI 检索不可见（人照常可读可改）

[model]
chat = "deepseek/deepseek-chat"
extract = "deepseek/deepseek-chat"
extract_api_base = ""        # 可选，本地模型的 OpenAI 兼容端点

[budget.agent]                # 对话和插件发起的模型调用
session_tokens = 200000
daily_tokens = 2000000

[budget.extract]              # 记忆抽取与自带 Agent 的断点整理
daily_tokens = 300000

[actions]
auto_approve = []             # 仅对明确审过的工具按名放行；不把只读采集工具列为副作用判定依据

[plugins]
enabled = ["tasks"]           # 不写或为空时不加载任何插件，Ark 照常可用
data_dir = "Ark 工作区"        # 插件数据的根目录，每个插件一个子目录

[agent]                       # 回环与送模投影的阈值（见 §6.1）
standing_budget = 2000        # 首轮常驻层预算（估计 token）
keep_recent_steps = 3         # 几步以内仍算近期，不折叠
fold_char_threshold = 1500    # 超过多少字符的陈旧只读回执才折叠成存根
max_tool_result_chars = 10000 # 单步回执上限，超出按结构裁剪
tool_disclosure_threshold = 30 # 工具总数超过它才按组渐进披露；未设时取内置默认
max_steps = 20                # 回环步数上限；到限做无工具收尾而非报错
tool_timeout_seconds = 120    # 单次工具调用超时；超时按结果未知处理
empty_search_threshold = 3    # 连续多少次空检索后追加纠偏提示；0 关闭
```

`[core] trace_keep_last`（默认 500）与 `[core] extension_start_timeout_seconds`（默认 60 秒）也在 `ark.toml` 的 `[core]` 表里，前者控制运行轨迹的滚动保留条数，后者是扩展子进程的启动预算。

`[core] ai_exclude` 是 AI 检索的隐私阀门之一（另一个是笔记 frontmatter 的 `ark_ai: false`）：列出的目录前缀及其子目录下的笔记，人不受影响，但物理上不进入派生索引 `notes`、`notes_meta` 与 `edges`，因此 `search`、`recall`、`query_notes` 和 `related_links` 都不会泄漏，显式 `read(path)` / `outline(path)` 仍可读。前缀按目录匹配（`私人` 不含 `私人档案.md`），大小写与分隔符不敏感；加载配置时拒绝绝对路径、`..`、隐藏目录以及 `ark/`。改配置或改 frontmatter 后，下次同步即完成清除。

数字只是示例。两项预算分开计数，每日用量上限是两项之和。整份 `ark.toml` 由 ark-core 的 `load_config` 统一解析和校验，包括 `[plugins]`（`enabled` 名单与 `data_dir`）——它不属于 ark-agent；其中 `chat`、`[budget.agent]`、`[actions]`、`[plugins]` 的消费方是 ark-agent 的 serve 组合与插件宿主（M1 的 ark-core 只读 `vault`、`readonly`、`[core]`、`[model] extract`、`[model] extract_api_base` 和 `[budget.extract]`）。抽取需要的 API key 放在 vault 的 `.env`，`ark serve` 启动时把它载入进程环境；`.env` 里的 `ARK_TOKEN` 是 Core 的 Bearer token。

自带 Agent 结束会话整理思考断点时的模型调用，配置了 `[model] extract` 与 `[budget.extract] daily_tokens` 就路由到抽取模型，与 Core 记忆抽取共用同一个每日计数的 `.ark/extract-usage.json`；两者任一缺失时没有抽取池可计，改用对话模型并计入 `[budget.agent]`，不因没配抽取而拒绝保存断点。

```json
{
  "mcpServers": {
    "ark-core": { "type": "http", "url": "http://127.0.0.1:8650/mcp",
                  "headers": { "Authorization": "Bearer ${ARK_TOKEN}" } }
  }
}
```

模型调用统一经 LiteLLM。对话模型和记忆抽取模型可以分别配置，本地模型通过 OpenAI 兼容端点接入。

**预算归属**：Ark 自有 loop 与 Core 记忆抽取等由 Ark 发起的模型调用纳入 Ark 的会话和每日预算；外部宿主调用 Core 触发抽取时，该次抽取仍属 Ark。Claude Code、Codex、dsh 自己发起的模型调用及费用由宿主管理，Ark 不提供跨宿主统一预算承诺。

**loop**：

```
会话开始：resume() → 常驻层 + Skill 索引 → system prompt
循环：
  调用模型 → 有 tool_call：需要确认的先暂停等用户批准 → 经 MCP 执行，结果回填 → 继续
  没有 tool_call 了，或者超出步数/token 预算 → 停止
会话结束（或空闲 N 分钟）：checkpoint(thread, state_patch, base_rev, excerpt, host="ark-agent")
```

- **Skill 渐进加载**：启动时只读 `name` 和 `description`，被触发时才读全文。格式遵循 Agent Skills 规范。依次从仓库 `skills/`、`<项目>/.agents/skills/`、`~/.agents/skills/` 加载，所以为 Claude Code 或 dsh 写的 Skill 也能直接用。
- **工具来源**：运行时从 `mcp.json` 里的 server 动态发现，不写死在代码里。工具名沿用 `mcp__<server>__<tool>` 的约定。
- **hook**：预算检查、外部写动作确认和运行日志是 loop 里的普通 Python 函数，不对外开放成格式（理由见 §10.1）。
- **外部写动作确认**：
  - 工具风险与归属由受信注册端契约确定，详见 §6.1；Core vault 写入仍在授权范围内免逐次确认并可撤销。受信声明为 `read` 的采集扩展可免确认。`external_write` 默认需在 ark-agent 执行前确认，只有 `auto_approve` 名单或定时任务的一次性授权可放行；不得仅按 `mcp__ark-core__` 工具名前缀免确认。
  - 用户配置的外部 `mcp.json` 工具自报的 `readOnlyHint` 等注解不可信，Agent 一律按外部写动作处理；外部宿主直接调用 MCP 时，由宿主自己的审批负责。
  - 流程：loop 暂停，SSE 流里发出 `ark.pending_action` 事件（动作 id、工具名、参数），本轮结束。聊天面板显示确认卡片；用户批准或拒绝后，插件调用 `POST /v1/actions/<id>`，loop 接着执行。拒绝也作为工具结果回填给模型。
  - 定时任务：用户启用插件定时任务时，一次性授权它会做的外部动作；`external_write` 工具不得以此授权以外的方式绕过规则。
- **常驻与调度**：ark-agent 和 ark-core 同在常驻的 `ark serve` 进程里（§3.3），内置一个 cron 调度器（M2b 已实现：croniter 解析表达式，时区必须显式，默认 UTC；确定性批处理是插件里的普通 Python 函数，不经过 loop，例如订阅视频入库（采集插件）：拿字幕 → 一次 LLM 调用生成摘要 → `write`；每日摘要（产出工坊插件）：汇总当天新入库的笔记 → 发到用户自己的邮箱）。每个注册同一时刻最多一次运行，运行中到达的触发被跳过不排队；首次触发是注册后的下一个匹配时刻，不回放历史；单项失败记服务日志，后续触发继续。`ark serve` 没开期间错过的任务，启动后按任务自己的 `catch_up` 设置处理：开启时把停机窗口合并为一次补跑（错过多次也只补一次，进度存于 Git 忽略的 `.ark/schedules/<plugin>.json`），关闭时跳过；提醒类任务默认开启。停服前先停止新触发，再等在飞运行收束写入，然后逆序清理注册。
- **一次运行一个快照**：agent 的一轮对话、一次插件请求、定时任务的一次运行，期间的所有 vault 写入合成一个快照（§4.4）。
- **插件宿主**（M2b 已实现）：一个宿主实例住在 ark-agent，由 serve 组合并注册到与 Core 共享的工具注册表——外部 `/mcp` 与自带 agent 看到同一组插件工具、同一个插件实例，不为两种入口分别建宿主。启动时发现仓库 `plugins/` 与 `~/.ark/plugins/` 的声明（只读清单，不执行未启用插件代码），按 `ark.toml` 的 `[plugins] enabled` 显式名单加载，重启生效；重名、版本不符、声明错误与注册冲突报错，不静默覆盖。每次注册返回撤销函数，插件停用、加载失败或退出时逆序撤回；加载失败撤销该插件已完成注册并报告不可用，不影响其他插件与基础功能。约定见 §10.3。

**接口**：和 Core 同一个端口（§3.3）。`POST /v1/chat/completions`（SSE 流式；请求体可带可选 `ark` 扩展：`ark.tier` 选模型档位、`ark.workbench` 工作台焦点，见 §14 Spec 2 修订）、`GET /v1/models`（响应含 `tiers` 档位清单）、`POST /v1/models/check`（保存前连通性探针）、`POST /v1/actions/<id>`（批准或拒绝待确认动作，可附言）、`POST /v1/sessions/{id}/steer`（向活跃轮次无损插话，无可插话轮次 409）、`POST /v1/turns/{turn_id}/feedback`（单轮点踩反馈）、`GET /v1/turns/feedback`（反馈记录清单）、`GET /v1/annotations`（按 `path`/`status` 读单篇或全库批注，响应含当前 `content_hash`、各条实时行区间与 `drifted`、各笔记未解决计数）、`POST /v1/annotations`（创建批注）、`POST /v1/annotations/migrate`（`{ from_path, to_path }`：宿主文件树改名后把批注迁到新路径，**不产生 Git 提交**，旧路径此后查不到）、`PATCH /v1/annotations/<id>`（改正文 / 标签 / 在 `open` 与 `resolved` 之间切换，切换后记录 `resolved_at`）、`DELETE /v1/annotations/<id>`（删单条，删光自动删除该笔记的批注文件）、`POST /v1/annotations/clear-resolved`（清空一篇笔记的已解决批注并回报条数）、`GET /v1/annotations/export`（按 `path`/`status` 返回与 `复制` 按钮共用的结构化 Markdown 指令单）、`GET /v1/plugins`（插件清单与运行状态）、`/v1/plugins/<name>/...`（插件自己注册的 HTTP 接口与声明的界面资产）；插件工具和 Core 工具一起在 `/mcp`。**批注只有 HTTP 面**：`/v1/annotations/*` 不注册任何外部 `/mcp` 工具（ADR 0005），将单篇笔记的批注持久化在受管区 `ark/annotations/<path_sha256[:16]>.json`，正文零改动且不进 `search`/`recall`/`query_notes`/链接图。SSE 事件除业务分片外有：`ark.session`（流首个事件，携带 `session_id` 与本轮 `turn_id`，后续 `ark.*` 事件与终端事件透传 `turn_id`）、`ark.pending_action`（待确认动作）、`ark.references`（本轮只读工具命中的笔记，先于正文）、`ark.plan`（工作计划更新）、`ark.steer`（插话并入对话）、`ark.failover`（流式前容灾切换）、`ark.snapshot` 与 `ark.error`（所有流上失败的统一规范形状 `{code, message, category?, turn_id?}`：`category` 标注来源层——`server`=流顶层兜底、`model`=模型步失败、`tool`=结果无法担保的工具回执）。全部 `ark.*` 事件的载荷形状以 `packages/ark-agent/contract.schema.json` 快照为唯一线上权威（后端改契约须重导出：`python -m uv run --all-packages --group dev python -m ark_agent.contract_snapshot`）。插件接口与 `/mcp` 共用端口、Bearer token 和 Host/Origin 规则；只服务启用插件显式声明的资产，禁止任意路径读取。都使用 Bearer token。

**不包含**：多 agent、planner、模式切换、任务状态机。

### 6.1 Agent 专项优化（设计决策 + 实施状态）

本节记录 2026-11-25 对 Agent 优化方案的设计决策，随后逐项记录实施状态。这里的“已确认”表示目标设计已对齐；“代码实现与自动测试通过”表示有真实 `ark serve` 黑盒测试覆盖，但不代表目标宿主实机验收或真实部署已验证。实现状态按 §12 的证据口径逐项更新，不把方案文本当成现状描述。

#### 架构边界与内核选型

- 保留 Ark 自有的 Python 扁平单主回环，继续用 LiteLLM 处理模型接入、MCP 处理工具契约、Pydantic 做结构校验；本期不引入 `tau-ai`、Pi、Vercel AI SDK 或重型 Agent 编排框架，也不预设要拆出通用 Harness SDK。
- Python Tau 是 Pi 思路的 Python 教学型 coding-agent harness，分层清晰，适合作为设计参考；但 Ark 的核心难点是个人知识上下文、授权、待确认动作跨 HTTP 请求续接、单操作 Git 快照和失败恢复。把 Tau 用作运行时依赖并不能替代这些业务语义，还需适配动态工具、送模投影及调用停步等需求。本决策不以采用率或语言兼容性作为拒绝依据。
- 只在源码已暴露且有稳定复用价值的边界抽取薄模块；不为“模块化”机械拆分。优先解决 Core 断点契约与 Agent `checkpoint` 的实际不一致，再依实测决定后续拆分。Core 语义下沉、Agent 回环治理分界见下文。

#### 工具契约、风险与工具组

- 目标是在受信服务注册端维护唯一工具契约，包含副作用类别 `read`、`vault_write`、`external_write` 与归属组 `core`、`ext:<name>`、`plugin:<name>`；Core 内置工具、已知扩展和 Ark 插件均由各自受信注册端声明。Agent 只消费该契约，不另维护静态只读工具白名单、工具组成员表或副作用表。
- 通过受信进程内 MCP 工具元数据（拟用 `_meta.ark`）传递契约。只有 `ark-agent` 与本进程 Core 之间的受信通道可采信；用户配置的外部 `mcp.json` 工具忽略其自报注解，一律视作 `external_write`、归入 `mcp:<server>`，直至显式配置授权。
- 修正确认边界：Core 的 vault 工具仍按其可撤销写入规则免逐次确认；已登记为 `read` 的内置采集扩展免确认；`external_write` 无论由外部 MCP、经 Core 转发的扩展或插件提供，未命中 `auto_approve` 或任务预授权时均需确认。不得仅凭 `mcp__ark-core__` 前缀放行所有工具。外部宿主调用仍由该宿主负责审批。
- 同轮并发只对受信登记为 `read` 的工具开放，且保持事件与回填顺序稳定。外部 `mcp.json` 工具即使命中 `auto_approve` 也不因而取得并发资格；包含写入或确认动作的工具批次按序执行。工具组渐进披露由上述契约派生；阈值由评测标定，未超过阈值时可全量直挂。
- Core 工具输出、描述和错误语义属于共享 MCP 契约，应在 `ark-core` 改进以惠及所有宿主；Agent 的斜杠直通、Skill 驻留、工具组激活和上下文裁剪只治理自带 Agent。共享 Skill 的可选工具组声明采用 Agent Skills 兼容的 `metadata.ark_toolsets`，须以宿主兼容性检查为准，不使用未经验证的顶层自定义 frontmatter 字段。
- **实施状态（渐进披露与 Skill 驻留）**：代码实现与自动测试通过。门槛为 `agent.tool_disclosure_threshold`（未设时取 `DEFAULT_TOOL_DISCLOSURE_THRESHOLD`，当前 30，已按真实库标定：该库发布 31 个工具 / 5 组 / 5627 tokens schema，披露后约 3858，省 31%）；工具归属与组级披露描述一律读 `_meta.ark` 的可选 `disclosure`（`capability`、`keywords`、`patterns`）：插件在自身 `ark-plugin.toml` 的 `[disclosure]` 段声明，内置采集扩展在 `ark_core/extensions.py` 的受信注册侧声明，Agent 侧不再有硬编码的组名表；外部 `mcp.json` 工具归 `mcp:<server>` 且恒为 `external_write`，其自报的 `_meta`（含伪造 `disclosure`）完全忽略。超阈值时只挂 `core` 与两个本地元工具（`ark_load_skill`、`ark_enable_toolset`），其余组在系统区 `tool_groups` 具名段每行给出组名、能力与工具数。三路激活：首轮确定性信号（URL —— 按工具 schema 的 `url` 参数识别、声明关键词子串、声明正则模式）、Skill 的 `metadata.ark_toolsets`、`ark_enable_toolset`；未声明任何信号的组平稳退化为通用组名，下一步同步刷新 schema，执行时再次复核可用性。已加载 Skill 正文写入 `active_skills` 具名段并幂等去重，工具消息只留简短回执。宿主专属的内联步骤规划约定放在 `behavior` 段，未写进任何共享 `SKILL.md`。目标宿主验收：Obsidian 实机通过首轮常驻层显示与确认卡片暂停续接（2026-11-26，`03ee368`，242 篇笔记的真实库）；该次验收发现并修复一个跨层缺陷——`ark.pending_action` 的 `arguments` 实为 JSON 对象而前端按字符串调用 `.trim()`，异常发生在建按钮之前，导致卡片弹出却无法作答。工具组披露在真实库上实测 31 个工具 / 5 组 / 5627 tokens schema，披露后约 3858 tokens（省 31%）；此后新增 `outline` 与 `query_notes`，标准安装的工具数变为 33，已超过默认门槛 30，因此默认安装会自然进入渐进披露——该口径尚未按 33 个工具重新实测。外部 MCP 宿主验收（2026-11-26，Claude Code，同一 `03ee368` 部署）：`claude mcp add --transport http` 注册后 `claude mcp list` 报 `√ Connected`；经宿主 MCP 客户端实测中文检索（`三体` → `笔记/三体.md`，`方舟计划 负责人` → `笔记/方舟计划.md`）、`read` 的 `_meta` 携带 `path`/`total_lines`/`shown_range` 且分页读 `[2,3]` 正确收窄、`checkpoint` 跨宿主写入返回 `status=saved` 与 `rev`（`content_hash` 是该次部署之后新增的字段，尚未做过实机宿主验收）。dsh 宿主未单独核对（同一 HTTP 契约，风险低于 Claude Code）。

#### Core 共享工具语义

- `read` 正文保持纯 Markdown 原样，供现有插件消费；行数导航元数据（文件总行数、展示行区间）放在 MCP `CallToolResult._meta`，由 Agent 的送模视图渲染，不向正文头部拼接提示。
- 检索改进放在 Core 派生索引：零依赖 CJK 单字/相邻双字 token、多字段加权排序、先 AND 后 OR 回退；`search`/`recall` Top 命中可附带一跳双链路径与标题指针，不自动塞邻居全文。权重与 K 值由真实语料及离线评测标定，不作为固定设计常数。
- `search` 的每条命中在既有字段外还带 `summary`（来自 `notes_meta`，未声明为 `null`）、`section`（命中行所属最近 ATX 标题的面包屑 `路径 > ## 标题`；命中在首个标题之前或无标题的笔记只有 `路径`；围栏内的 `#` 行不算标题，与 `outline` 同一套判定）、`score`（非负的相关度基线分，即加权 BM25 之和）与 `rank`（1-based 连续排位）。`recall` 的笔记结果同步透传 `summary` 与 `section`。
- `score` 与 `rank` 分轨：`score` 只表示匹配得多好，同一段文字无论是草稿还是定稿都同分，调用方可以只按相关度重排；`status` 的降权只作用于 `rank`，也就是宿主被要求呈现的顺序。降权在同一词项命中层级内生效（`draft`/`archived` 系数低于 1，缺省 `status` 与 `published`/`active` 均为 1.0），因此不会越过「AND 优先于 OR」，也推翻不了标题/标签/路径相对正文的 5–20 倍字段权重优势；分数完全相同时按 `path` 字典序升序稳定打破平局。
- 工具描述应明确相邻工具边界；预期错误要返回失败原因与下一步合法操作。契约测试以服务实际注册结果为准，防止文档、Skill 与代码漂移。

#### 上下文、会话与轨迹

将四类对象严格分开：

1. **会话记录**：当前实现写入 `<vault>/.ark/sessions/<session_id>.json`，保存轮次问答文字、工具调用摘要、提交和用量，供聊天会话跨重启恢复；不保存工具返回正文。它不是设计稿旧述的可选 Markdown 会话归档，也不是话题线程。
2. **运行轨迹**：当前 Agent 每轮写入 `<vault>/.ark/traces/<date>/<turn_id>.json`，供本地用户、使用者和开发者回放调试及升格回归用例；轨迹留在本机，不是上传/共享的遥测。`full` 记录模型实际收到的投影视图（每步的 `view` 与 `projection`）及未折叠的工具原始结果（仍受轨迹字段安全上限约束），以便复盘。
3. **轮次原貌缓冲**：Agent 进程内的会话消息历史，供当前运行与检查点整理使用；保留工具调用及其原始结果，不等同于落盘会话记录或送模内容。
4. **送模投影视图**：每次模型调用前由原貌缓冲及系统区生成的实际请求内容；旧工具结果可依窗口策略替换为确定性存根。Trace 中的 prompt 记录该真实投影视图。

首轮预装配常驻上下文（已确认记忆、线程断点、今日插件上下文）和已加载 Skill 内容进入系统区；旧轮超长只读结果按近期窗口折叠，工具返回不得静默切掉 JSON 结构或尾部结论。所有预算、窗口、长度及阈值显式配置并经语料与 Evals 标定。

折叠与截断的当前参数：`[agent] keep_recent_steps`（近期窗口，默认 3 步）、`[agent] fold_char_threshold`（折叠阈值，默认 1500 字符）、`[agent] max_tool_result_chars`（单步上限，默认 10000 字符，取代原先写死的常数）。折叠只认受信契约为 `read` 的工具，且已加载 Skill 正文永不折叠。

Trace 保持 `off | summary | full` 三种模式，兼容现有默认 `summary`；本地开发/调试可用 `full`。不因隐私假设对本地轨迹额外脱敏；`full` 记录完整实际送模视图和原始工具结果（受既有单字段安全上限），`summary` 保留摘要模式。增加轨迹滚动保留配置 `core.trace_keep_last`，默认最近 500 条；已升格至 `evals/cases/` 的用例不随轨迹清理。

#### 状态恢复与执行护栏

- 首轮由服务端预装配 `resume` 常驻层并缓存线程 `rev`；多活跃线程仍遵循明确选择，不猜测线程。`checkpoint` 使用 Core 契约的五段状态字典、`base_rev` 和 `host="ark-agent"`，用 Pydantic 校验结构，并区分断点保存状态与记忆抽取状态；模型调用优先使用 `extract_model`，未配置才回退 `chat_model`。
- 每次工具调用设超时（`agent.tool_timeout_seconds`）。区分确定失败与结果未定；超时/断连不能被当作安全失败并自动重放。库内写入未定时可用当前 `op_id` 的写路径观测辅助核验，但“写过哪些路径”不证明操作完整或异步执行已停止，须先读取核实；外部写动作结果未定时停止本轮后续工具调用并要求用户向目标系统核实，禁止自动重发。
- 已确认的 Core 操作仍遵循现有规则：中断前已发生的 vault 写入收束为可撤销快照，不宣称事务回滚；SSE 取消/异常须在轨迹与会话结果中记录 `stop_reason`（如 `cancelled`、`error`）及快照标识。
- 外部 MCP 连接改为 Agent/服务生命周期内复用，确认暂停时不关闭。连接失败须对用户或模型可见；扩展断管后按工具风险恢复连接，`read` 可在确认未执行时重试，写动作不得自动重放。扩展错误对外采用稳定、适当脱敏的类别，详细诊断留服务日志。
- 相同参数重复只读调用可在本轮熔断并提示复用结果；连续零命中时提示缩短/拆分查询。到达步数上限时以无工具生成完成阶段性综合答复，标注已知证据与未核实内容，而非直接丢弃已有结果报错。
- **实施状态（并发、防死循环与步数上限）**：代码实现与自动测试通过。仅当单步队列长度大于 1、且全批均为已挂载组内的受信 `read`（免确认、非本地元工具、非外部 `mcp.json`）时按原 `tool_calls` 下标并发执行（`asyncio.gather`），事件、回执与记录随后按同一顺序结算；含写入、需确认（含命中 `auto_approve` 的外部工具）或本地元工具的批次整批串行。重复只读调用由 `ark_agent.guard.LoopGuard` 按「规范化参数 → 上一步成功 → 期间无成功写入 → 未被投影折叠」四条同时成立才短路，返回纠偏提示并以 `not_run` 记入回执与轨迹；`ark_load_skill` / `ark_enable_toolset` 因回答的是「此刻挂载了什么」而不参与短路。连续空检索阈值由 `[agent] empty_search_threshold`（默认 3，设 0 关闭）控制。步数上限由 `[agent] max_steps`（默认 20）控制，到限先查预算：允许则以 `tools=None` 发起一次流式收尾（提示列出已确认事实、出处与未核实项），预算不足则把阶段状态作为答复文本发出并附 `budget` 错误；两者分别记 `max_steps_graceful` / `budget_exhausted` 到 `stop_reason`。目标宿主验收：Obsidian 实机确认一键撤销与会话断点跨宿主恢复可用（2026-11-26，`09a4f16`）；并发批与优雅收尾的具体阈值仍待真实模型下的四维对比标定。

#### 评测、阶段与完成证据

- Phase 0 除真实 Vault 分布、离线检索集和端到端基线外，加入无需模型密钥的公开 MCP 工具契约与扩展故障回归：从真实服务枚举 schema、检查工具名/必填参数/风险契约；注入扩展启动超时、退出、同名冲突和调用异常，确认 Core 可继续服务且外部错误不泄露不必要的本机路径、命令或凭据。
- Evals 报告固定记录模型、实际配置/参数快照、数据集版本以及 `passed` / `failed` / `skipped` 分项；缺模型时 `SKIP` 不是通过。阈值扫描要能关联相同配置和数据集重跑。
- 状态证据分四级：**设计定稿**（本节）、**代码实现**、**自动测试通过**、**目标宿主/真实部署验收**。四级逐项记录，不得从前一级推定后一级。
- 实施分阶段推进：Phase 0 立基线及契约测试；Phase 1 优先修复 checkpoint 契约与首轮上下文；Phase 2 做 Core CJK 检索与双链指针；Phase 3 做工具契约驱动的渐进披露、送模折叠、并发/循环/超步护栏和中断恢复；Phase 4 收口门禁与实验报告。每阶段分别记录自动回归证据与 Obsidian/外部宿主实机验收证据。

## 7. Skill 清单

Skill 都放在 `skills/<name>/SKILL.md`，所有宿主共用。Obsidian、Claude Code、AstrBot 加载的是同一份，各宿主的加载方式见 §10.2。

| Skill | 用途 | 主要工具 | 阶段 |
|---|---|---|---|
| `ark-protocol` | 教宿主什么时候调 `resume`、`checkpoint`、`remember`，以及推断和确认的规则。外部宿主必装 | context、memory | M1 |
| `ask` | 默认只读：多轮检索后回答，带出处；资料不足时明确说明 | `search` `read` `links`；M1 再接入 `recall` | M0 |
| `summarize` | M1 先在宿主里总结视频、文章并写成笔记；M2a 加上总结当前笔记 | 采集扩展、`write`；M2a 加 `read` | M1 |
| `organize` | 整理：补链接、打标签、移动归档，直接执行，可撤销 | `links` `set_props` `move` | M2a |
| `review-memory` | 和用户一起过一遍最近的推断，逐条确认或驳回 | memory | M2a |
| `report` | 把一组笔记汇编成报告或综述 | `search` `read` `write` | MVP 之后 |
| `draft` | 基于笔记起草文章或回复 | `recall` `write` | MVP 之后 |
| `quiz` | 从笔记出题自测 | `search` `read` | MVP 之后 |

Obsidian 插件上的按钮就是一条预设 prompt：带上当前笔记，调用对应的 Skill。改 Skill 不需要重新编译插件。

## 8. ark-obsidian 插件

MVP 只做四块：

1. **聊天面板**：SSE 流式输出，工具调用可以折叠查看，引用以笔记链接形式显示。外部写动作显示确认卡片（工具名和参数），批准后才执行。
2. **当前笔记命令**：总结、提问、整理。每个命令就是一条带当前笔记的预设 prompt。
3. **记忆面板**：按 `inferred` / `confirmed` 分组，支持列出、搜索、确认、修改、删除；可按确认通道筛选，把已确认条目降回推断。操作结果写入 `feedback.jsonl`。
4. **历史面板**：列出 ark 的提交，查看 diff，一键撤销单次或一段提交。

所有面板都连同一个 `ark serve`。聊天面板用 `/v1`；记忆面板和历史面板直接调 Core 的 MCP 工具（§3.2），不启用 agent 时也能用。

插件 `manifest.json` 先声明 `isDesktopOnly: true`，移动端适配见 §13。

**Ark 插件视图**：ark-obsidian 提供统一的视图加载接口，Ark 插件的界面部分（侧栏视图、标签页、命令、设置页）通过它注册，数据经 `/v1/plugins/<name>/...` 和插件自己的工具读写。主插件只认这个接口，不为任何功能写死界面；没有启用 Ark 插件时，只有上面四块。加载方式分两步，见 §10.3。

v1 插件里的 feeds、daily、moc、caselib、cards、skins、learning-quiz，以及各类治理面板，都不进 MVP，也不照搬。v1 的问题是这些子界面硬写在主插件里，删不掉、互相耦合。v2 里需要界面、定时运行或 Ark 自身能力的功能做成 Ark 插件（§10.3），只是工作流的改写成 Skill。

## 9. 扩展

| 扩展 | 能力 | 来源 |
|---|---|---|
| `ark-bili` | M1：`bili_meta`、`bili_transcript`（CC 字幕 → AI 字幕，带字幕错配校验；两者都取不到时返回失败原因和提示，不自动转写）、`bili_transcribe_start` / `bili_transcribe_status`（本地转写，可选依赖，任务状态只在进程内存里）。`bili_screenshot` 未在 M1 实现 | 从 v1 `bili_summarizer/bili_transcript.py`、`transcribe.py` 移植，包括 WBI 签名和字幕错配校验 |
| `ark-article` | `article_fetch`：抓取公众号或网页，清洗成 Markdown | 从 v1 `bili_summarizer/article_summarizer.py` 移植抓取和清洗部分 |
| 邮件 | 收信作为采集来源，发信作为外部写动作（发信需确认，§6） | 优先选用现成的 IMAP/SMTP MCP server，接入前看来源和权限；没有合适的再自写 `ark-mail` |
| QQ | AstrBot 作为宿主，通过 HTTP 连接 ark-core；聊天消息的收发由 AstrBot 负责 | 不写网关。定时任务要主动推送到 QQ 时，接入阶段核对 AstrBot 的主动发送接口 |

长耗时转写沿用 v1 的 `start` / `status` 两步式工具（`bili_transcribe_start` / `bili_transcribe_status`），不额外引入任务系统。两个扩展都是独立的 stdio MCP server，不 import ark-core；命令行都接受 `--env-file <路径>`，从知识库的 `.env` 读取凭据（`ark-bili` 用 `BILI_SESSDATA`、`BILI_JCT`、`BILI_BUVID3`，没有时以游客身份访问）。`ark serve` 启动时对 `[core] extensions` 里的每个名字用 `python -m <模块> --env-file <知识库>/.env` 起一个子进程，列出它的工具并与 Core 自己的工具一起在 `/mcp` 上发布，调用原样转发。Core 只把 `ARK_BILI_`、`ARK_ARTICLE_` 开头的环境变量交给对应子进程，模型密钥和 `ARK_TOKEN` 不外传。扩展起不来或工具名与 Core 的冲突时记警告并跳过，Core 照常服务。转写任务保存在扩展进程内存里，`ark serve` 重启后丢失。

启用哪些扩展，就是改 `ark.toml` 里 `[core] extensions` 的名单（`ark init` 默认写入 `["ark-bili", "ark-article"]`）；宿主侧的 MCP 配置不随之变化。

## 10. 扩展格式与兼容

### 10.1 扩展分五类

| 类型 | 适用 | 例子 |
|---|---|---|
| MCP server | 需要进程、网络、凭据或状态，并且要让外部宿主能调用 | ark-core、ark-bili、ark-article、邮件 |
| Skill（`SKILL.md` + 可选 `scripts/`） | 工作流和做事的方法。不用时不占 token，不需要进程 | `ask`、`summarize`、`organize`、`review-memory` |
| Ark 插件 | 需要独立界面、定时运行，或要用 Ark 自身能力（上下文注入、预算内模型调用、通知）的功能。约定见 §10.3 | 任务管理、产出工坊、采集 |
| hook | 只在 ark-agent 自己的 loop 里拦截生命周期 | 预算检查、外部写动作确认、运行日志 |
| UI | Obsidian 插件 | 聊天、记忆、历史面板 |

怎么选：只是做事方法，写 Skill；只是一项能力、外部宿主也要用，做 MCP server；要界面、要常驻、要和 Ark 的上下文和调度结合，做 Ark 插件。Ark 插件的工具仍会导出成 MCP，外部宿主照样能用，只是界面只在 Obsidian 里。

另外，静态说明和项目规则写进 `AGENTS.md`。

规则：

- 产品功能不能只靠 hook 实现。各家 hook 格式互不兼容，换到外部宿主功能就没了。
- Skill 的 `scripts/` 要求宿主能执行 shell。AstrBot 这类没有 shell 的宿主用不了，这种脚本如果要给它们用，就包成 MCP 工具。

### 10.2 对外兼容

目标是共享 **MCP 服务与 Skill 内容**，项目说明使用 `AGENTS.md`。宿主连接配置、插件清单、路径变量和规则文件加载方式需分别核对，不能从协议支持推导安装配置通用。下表"接入方式"列记录官方资料支持的方向，"验收状态"列记录 Ark 实机验收的结果。

**验收顺序**：先在 Claude Code 跑通 M0，再验证 dsh；首次公开发布前，这两者须完成 M0 验收并记录版本，两者已于 2026-11-01 通过。Codex 已跳过（没有环境），示例保留但不标"已支持"。分别提供原生连接配置，不做通用配置转换器。

| 宿主 | 接入方式 | 验收状态 |
|---|---|---|
| Claude Code | 插件可用 `.claude-plugin/plugin.json`、`skills/` 与 `.mcp.json`；插件路径变量按该宿主的文档配置 | 已支持（MCP 接入）。2026-11-01，Claude 桌面端 Code 标签，Claude Code 2.1.304、Opus 5.5，经 `mcp-remote` 0.15.2 桥接 stdio、用户级 `ask` Skill，四步通过；`--plugin-dir` 插件路径未跑完四步 |
| Codex | 常规 MCP 接入使用 `config.toml` 中的 `[mcp_servers.<name>]`，HTTP server 用 `url`，token 用 `bearer_token_env_var` 引用环境变量；插件打包与路径变量独立核对，不直接照搬 Claude 配置 | 已跳过，未验收 |
| dsh（DeepSeek Harness） | MCP client 使用 Cordis YAML 配置，每个 server 一个条目；支持 stdio 与 Streamable HTTP，需独立接入示例与验收 | 已支持（MCP 接入）。2026-11-01，桌面应用 44.7.0 内置 dsh（dsh 0.1.0-rc.7）、模型 `mx/deepseek-flash`，通过 `desktop` profile 的补丁层，四步通过；npm 版 CLI 因凭据格式不兼容未能用 `--profile web` 启动 |
| AstrBot | 使用单个带 Bearer 认证的 Streamable HTTP MCP 连接直连 Ark Core，复用知识库、Collect 和 Tasks 工具；采集扩展由 Core 管理。QQ 接入、模型、人格和工具权限在 AstrBot 管理；共享 Skill 由仓库生成示例人格，无需开启 Computer Use。见 [接入示例](../examples/astrbot/README.md) | 2026-11-23 用户确认个人 QQ 私聊隔离和功能验收通过（AstrBot Desktop v4.29.4），见 [验收清单](acceptance-astrbot.md) |
| 其他宿主 | 暂列接入方向；实施到对应阶段时核对官方文档及实际运行，不提前宣称支持 | 未验收 |

**QQ 私聊入口**：AstrBot 作为外部 MCP 宿主，和 dsh/Codex 一样直连 Ark Core。Collect 共享工具与服务端转写续接均已实现，个人 QQ 私聊端到端验收已由用户确认通过。不经 Ark Agent 消息桥，不新增 QQ 专属业务路由或 Ark 管理页面。未采用的替代提议见 [ADR 0002](adr/0002-astrbot-as-ark-agent-channel.md)，实施范围见项目 tracker 的 `qqbot-private-agent-integration`。

`.claude-plugin/plugin.json` 只写必填项：

```json
{ "name": "ark", "description": "Ark 知识库：检索、记忆、Live State、回滚" }
```

以下 `.mcp.json` 是 Claude 插件连接已启动本机 Core 的示例；`ARK_TOKEN` 需要在启动宿主的环境里可见，远程地址按部署填写，其他宿主分别提供原生连接示例：

```json
{
  "mcpServers": {
    "ark-core": { "type": "http", "url": "http://127.0.0.1:8650/mcp",
                  "headers": { "Authorization": "Bearer ${ARK_TOKEN}" } }
  }
}
```

Claude Code 与 dsh 上表所列的已通过验收限 M0 四项能力（提问、引用、写笔记、撤销）；其 M1 实机验收另见 `docs/acceptance-claude-code-m1.md`、`docs/acceptance-dsh.md`。AstrBot 的个人私聊验收范围详见 `docs/acceptance-astrbot.md`，不扩展为其他宿主或群聊已验收。

ark-agent 读取自身的连接配置与 Skill（见 §6），外部宿主使用各自的配置方式连接服务。配置示例在对应版本完成真实验收后才标记为支持。

2026-10-31 核对依据：

- Claude 插件布局与路径变量：[官方插件参考](https://code.claude.com/docs/en/plugins-reference)。
- Codex 常规 MCP 配置：[官方 MCP 文档](https://developers.openai.com/codex/mcp)。
- dsh MCP client 配置：[官方仓库说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md)。
- MCP 工具注解含义及其提示性质：[2025-06-18 规范中的 ToolAnnotations](https://modelcontextprotocol.io/specification/2025-06-18/schema#toolannotations)。

### 10.3 Ark 插件约定

用于 MCP 和 Skill 表达不了的功能：要独立界面、定时运行，或要用 Ark 自身能力。普通 Obsidian 插件拿不到这些能力，所以这类功能做成 Ark 插件。接口已在 M2b 随第一个插件（tasks）落地并经自动化验收，本节按实际实现回写。

**一个插件三部分**：

| 部分 | 在哪运行 | 做什么 |
|---|---|---|
| 后端 | `ark serve` 进程内（由 ark-agent 加载），Python，入口 `setup(ctx)` | 注册工具、定时任务、上下文提供者、给界面用的接口 |
| 界面 | ark-obsidian 里，TS，入口 `setup(view_ctx)` | 注册侧栏视图、标签页、命令、设置页 |
| 数据 | vault 里的 Markdown + frontmatter，放在插件数据目录 `<data_dir>/<name>/`（`data_dir` 默认 `Ark 工作区`，见 §6） | 和普通笔记一样能看、能搜、能撤销、能 forget |

只有后端或只有界面的插件也可以。

**`ctx` 能力**（后端，M2b 实际合同）：

| 能力 | 说明 |
|---|---|
| `ctx.vault` | 只能读写本插件数据目录 `<data_dir>/<name>/` 内的 Markdown，读写都经 ark-core 的 MCP 工具（路径守卫、只读目录、用户手工修改保护、冲突报告与撤销约束照常生效）。`read`、`write`（create/overwrite）与 `set_props` 的 `path` 是本插件目录内的相对路径；`paths()` 枚举目录内笔记的 vault 相对路径（用于打开与展示），`write` 与 `set_props` 返回写入笔记的 vault 相对路径，`relative()` 把 vault 相对路径转成插件相对路径；写入必须在操作作用域内发生，裸写拒绝。一次插件请求或一次调度运行里的写入合并为一个快照，来源记为 `plugin:<name>`（§4.4） |
| `ctx.llm` | 一次非流式模型补全，共享对话模型配置与 serve 组合的用量跟踪，计入 `[budget.agent]`（会话与每日预算）。未配置聊天模型或 `[budget.agent]` 时拒绝；独立插件请求各计一个会话作用域，聊天轮内调用继承当前会话；模型用量在响应后记账，输出校验由各工具自己负责（无效输出不写入，已消耗用量照常记录） |
| `ctx.schedule` | 以稳定 id 注册 cron 定时任务（croniter，时区显式、默认 UTC），返回撤销函数。同一注册同一时刻最多一次运行；首次触发是注册后的下一个匹配时刻，不回放历史；单项失败记服务日志、后续触发继续；回调经操作作用域包裹，一次运行一个快照。`catch_up=True`（默认 False）时进度存 Git 忽略的 `.ark/schedules/<plugin>.json`：首次注册锚定当前时刻，成功运行后与优雅退出时持久化 handled-through 时刻，重启后把停机窗口内的遗漏合并为一次补跑；旧版 `<data_dir>/<plugin>/scheduler.md` 仅在运行状态尚不存在时导入一次，保留原文件但不再读写。插件操作先提交，再原子更新运行游标；两次持久化间崩溃会重复而不会跳过，插件副作用需幂等。优雅退出对有过失败运行的注册不收束——失败运行未处理它的窗口，退出不把游标跳过它，该窗口在重启（含硬杀）后合并补跑一次；外部副作用是 at-least-once，不宣称 exactly-once（§6） |
| `ctx.context` | 把文本发布为本插件数据目录的 `context.md`；内容未变不写入、不产生空快照。宿主维护已启用且声明发布、文件存在的插件清单，`resume` 把这些文件带进常驻层（§5.4），外部宿主同样可读 |
| `ctx.startup` | 异步 `setup` 可在注册调度任务前用 `await ctx.startup(callback, summary=...)` 执行启动写入；回调在一次插件操作内运行，无写入不产生快照 |
| `ctx.notify` | 首版仅投递到 Obsidian（不接 QQ、邮件、系统推送）。一次投递轮把生产者回调当前断言的记录合并进 `notifications.md` 的 pending/confirmed 状态：pending 只在生产者仍断言时存活（完成、删除、改期、撤销都按当前文件使其失效），confirmed 一经确认永久退役，按记录 id 去重。首次调用自动注册接收协议：`GET /v1/plugins/<name>/notifications` 投递前重问生产者（当前文件决定可投递什么），`POST` 按 id 确认并把回执写回同一笔记；没有确认不得记为送达，展示与确认之间崩溃允许同标识重投。撤销包含通知回执的快照可能使对应提醒重新待发（undo 说明已注明）。记录恰好 `id`/`body`/`path`；`path` 除了笔记的 vault 相对路径，还可以是 `ark://plugin/<name>/<view>?<key>=<value>`——Obsidian 壳据此打开该插件页面并定位到 `key`（`notificationElement` 的可选第三参 `openView` 承接，两参调用行为不变） |
| `ctx.tools` | 注册工具进入共享服务注册表，和 Core 工具一起导出到 `/mcp`，工具名为 `<插件>_<工具>`（宿主里显示为 `mcp__<服务名>__<插件>_<工具>`）；同名冲突报错，不覆盖已有实现。必须声明 `side_effect`（`read`／`vault_write`／`external_write`），宿主的确认、只读并发与工具组披露都据此决定，没有默认值。回调经操作作用域包裹 |
| `ctx.http` | 注册 `/v1/plugins/<name>/...` 下的路由（GET/POST/PUT/PATCH/DELETE），与 `/mcp` 共用端口、Bearer token 和 Host/Origin 规则；路由冲突报错。设置与通知的路由即由此机制提供 |
| `ctx.call_tool` | 调用服务注册表中的一个工具——Core 工具或已加载采集扩展的工具（如 `article_fetch`、`bili_meta`），返回其文本结果。调用发生在调用方的操作作用域内，经 Core 写工具的写入并入当前操作快照（与 `ctx.vault` 写入同一规则），扩展工具不带上下文；工具不存在或工具报错时抛错并携带工具自身的错误文本，不伪造结果。这是插件使用自身数据目录之外能力的公开入口（collect 用它取回文章正文与视频字幕，并把摘要笔记写进 `收件箱/采集/`） |
| `ctx.settings` | setup 时一次声明设置项（恰为 type/default/description，类型限 string/number/boolean），宿主自动提供 `GET/PUT /v1/plugins/<name>/settings`。值存本插件数据目录 `settings.md` 的 frontmatter，读取缺失或类型不符回退默认值；保存只更新提交键，其余 frontmatter 与正文保留；可手改、可在 ark-obsidian 自动生成的设置页里改，改动经 Core 写入、可撤销。程序不改写 `ark.toml` |
| `ctx.jobs` | 提交与查询后台异步作业：`submit(kind, input, *, exclude_tools=(), allow_tools=None, on_finish=None)` 立即返回作业 id，作业在服务进程内用自己的会话跑完一次扁平回环，可新建和修改库内笔记，整次作业的写入合为一个可撤销快照（`ark(plugin:<name>)`）；作业不挂载任何 `external_write` 工具，也不挂载 `exclude_tools` 里点名的工具，给了 `allow_tools` 时**只**挂载它点名的工具（过滤在宿主构建工具表处完成，不靠提示词；同一过滤也管组挂载，一个组里每个工具都被拒绝时该组不会被挂载）。`exclude_tools` 是排除法，`allow_tools` 是 allowlist（`None`＝不设，空数组＝一个都不允许），后者才挡得住"关键词或 Skill 挂上一个排除法从未点名的组"；两者同时给出时交集生效。两个列表都持久化进作业记录，因为 `rerun` 只凭记录重建作业，丢一个就等于给重跑放宽了工具表。`get(id)` / `list()` 只看得到本插件的作业，`rerun(id)` 以相同 `input`、`exclude_tools` 与 `allow_tools` 提交一个新作业（仅 `failed` / `interrupted` 可重跑），`on_finish(callback)` 注册持久结束回调（每个终态作业恰好一次，跨重启由宿主补投），回调返回的 JSON 对象写进记录的 `result`。记录存于 Git 忽略的 `.ark/jobs/<id>.json`，同时最多 2 个 `running`，其余按提交顺序排队；服务重启后未完成的作业标为 `interrupted`（§6、ADR 0007） |

另有 `ctx.clock`（宿主当前时刻，调度与"今日"判定统一取它）。每次注册都返回一个撤销函数，插件停用时按注册的相反顺序全部撤回。这一点借鉴自 Cordis 的副作用管理，Ark 不引入 Cordis 本身（TS 实现、API 未稳定，依赖注入和热重载用不上）。

**规则**：

- **用户内容与运行状态分离。** 插件的用户可见数据放在 vault 的 Markdown 中，纳入搜索、Git 历史和撤销。运行游标、索引与 Agent 运行证据属于主机运行状态，放在 Git 忽略的 `.ark/`；它们不伪装成用户笔记，也不参与内容撤销。通知投递与确认仍是用户可见的插件状态，保留在 `notifications.md`。旧版 `scheduler.md` 只为一次性迁移保留。
- **能力跨宿主。** 插件的核心操作都要有对应工具，在 QQ 或 Claude Code 里说"加个任务"，调的是同一个工具。界面只是更方便的入口。
- **互相独立。** 插件之间不 import、不写对方的数据目录；每个都能单独停用、卸载，零插件时 Ark 照常可用。
- **完全信任。** 进程内插件和 Ark 本身权限相同，不是安全边界。只装自己写的或审过代码的插件；`/v1/plugins` 的响应与 `ark plugins`、Obsidian 设置页都带这条信任提示。
- **不进 core。** ark-core 不加载插件代码、不理解任务状态，只在 `resume` 时调用宿主提供的清单并读取插件数据目录里的 `context.md` 文件。

**安装和启用**：

- 插件就是一个目录，内含 `ark-plugin.toml`（名字、版本、后端入口、界面入口、所需 Ark 版本）、后端 Python 包和构建好的界面 JS。
- 两个查找位置：仓库自带的 `plugins/<name>/`，以及用户插件目录 `~/.ark/plugins/<name>/`（放在 vault 外，代码不进笔记同步，也不进快照）。装插件就是把目录放进去。
- `ark serve` 启动时扫描这两个位置，`ark plugins --config <vault>/ark.toml` 列出发现的插件、版本、启用状态和声明错误；ark-obsidian 设置页显示同一份运行状态（含加载错误与信任提示）。停用或加载失败的插件，其工具、HTTP 路由、界面资产、设置页与通知接收随注册撤销一起消失，已有数据目录保留。
- 发现不等于启用。插件和 Ark 权限相同，所以首版只认 `ark.toml` 里 `[plugins] enabled` 的名单，由用户手动加，重启 `ark serve` 生效。界面开关、热加载、在线安装和更新推送都先不做。
- M2b 只有仓库自带插件，借首个插件定下 `ctx` 接口；接口稳定前用户插件目录只给自己用，不对第三方承诺兼容（§10.4）。

**首批插件**（只列定位；数据格式、外部依赖和验收各自单独设计）：

- **任务管理**（`tasks`，M2b 已交付）：任务存为 `<data_dir>/tasks/` 下的笔记，每项一个 Markdown 文件，frontmatter 记 `id`（系统生成 `t-<UTC日期>-<8位hex>`）、`title`（非空）、`status`（`todo`/`doing`/`done`，新建默认待办）、`due_at`（可空，必须带 UTC 偏移）、`start_at`（可空带偏移起点，仅显式传入时写入，`null` 清除、键缺省不动；plan/split 不推断；不触发提醒与调度）、`parent`（可空，指向同插件任务 ID）、`tags`（可空字符串列表：创建缺省不落键、显式 `null` 落键，列表写入去重保序且原样保留不裁剪；更新 `null` 清除、键缺省不动；手工标签原值不改写，非法值进 `problems`；其余字段有效的任务仍参与列表、父子关系、今日、回顾与提醒，但不匹配标签、不计入标签分布；API 显式传入非法值则拒绝且不写入；plan/split 不推断）、`created_at`（创建时刻）、`completed_at`（可空完成时刻：经 API 置为 done 时打戳，离开 done 即清除，手工写入的值保留不覆盖，非法值进 `problems`），正文保存描述；未知 frontmatter 与手写正文跨更新保留。当前文件始终权威：手改、撤销、删除都在下一次查询、扫描或操作中生效，无效记录（无偏移时间、非法状态、重复 ID、父任务缺失或成环）进 `problems` 报告、不猜测不改写。父任务完成不自动完成子任务，反之亦然。能力：`tasks_list_tasks`/`tasks_today`/`tasks_create_task`/`tasks_update_task`/`tasks_plan_tasks`/`tasks_split_task` 六个 MCP 工具（外部宿主与自带 agent 共用），`GET/POST/PATCH /v1/plugins/tasks/tasks` 插件 HTTP，Obsidian 任务视图（三列看板、拖动改状态、创建与编辑表单、父子标记、打开笔记）；`plan_tasks`/`split_task` 经 `ctx.llm` 各用一次预算内模型调用，整份输出校验后才写入，不推断截止时间、不覆盖既有任务、不自动标记父任务完成，每次调用一个可整体撤销的快照（聊天轮内并入该轮）。今日上下文：未完成且有截止的任务按"自身偏移的今日"与"已逾期"分列写进 `context.md`，随任务操作与分钟级扫描（UTC cron）同步，内容未变不写；提醒：截止时间即提醒时间，到期判定为绝对时间比较，`reminder_id = 任务ID@截止时间`，按标识去重与确认；回顾：手动生成——`POST /v1/plugins/tasks/reviews`（body `period=week|month|year`，可选 `tags` 字符串列表——须全部带有（AND 语义）——与 `query` 关键词——标题与描述的 casefold 子串；参数缺省、`null` 或空白时不约束，聚合与未筛选完全一致，非法类型拒绝；筛选激活时正文带一行「回顾筛选」口径说明，未筛选不出现）以当刻现算覆盖写 `reviews/<周期>.md` 回顾笔记（周报 `2026-W48.md`、月报 `2026-11.md` 覆盖刚完整结束的周期，年报 `2026.md` 为当前自然年全年聚合），完成清单按 `completed_at` 自身 UTC 偏移的日历日归期，条目为 `[[任务ID|标题]]` 链接，每次生成一个可整体撤销的快照（重复生成即覆盖），`reviews/` 整树不作为任务列出；自动调度已移除，手工放置的文件不动。作为第一个插件，用来检验 API 够不够。
- **产出工坊**（`workshop`，已于 Spec 4 裁撤）：原计划的定时简报与浮章重排属伪需求，写作与梳理诉求已并入划词批注共笔（Spec 3b）及下述 `gardener` 插件。
- **采集**（`collect`，M3 手动采集列表，首版已交付）：采集条目存为 `<data_dir>/collect/` 下的笔记，每条一个 Markdown 文件，frontmatter 记来源链接（原样保留）、来源类型、处理状态、采集时刻与生命周期（`lifecycle: active|archived|discarded`，与处理状态正交，无键旧文件视同 active）。网页文章按规范化链接识别身份：只忽略跟踪参数与页内片段，能区分文章的参数保留；B 站按 `bili:<BV号>:p<N>` 识别（未指定分 P 视同第 1 个，`p=2` 是另一条；短链经 `bili_meta` 解析后按规范 BV 复核身份）。重复与并发提交（含仅跟踪参数或片段不同、同一 BV 的无 p 与 p=1）命中同一条记录，不产生重复条目或笔记。提交即处理：文章经 `article_fetch`、B 站经 `bili_meta`+`bili_transcript` 取内容，一次预算内模型调用产出三节摘要，经 Core 写边界写入 `收件箱/采集/` 的摘要笔记；B 站无可用字幕时启动可选本地转写，条目落 `pending` 并记任务号。服务端按分钟检查待转写任务，完成后按条目记录的模板自动续接摘要与写入，不依赖 Obsidian 页面；页面只读取状态。转写失败或重启导致任务丢失时，条目落 `failed`，记录原因，保留手动重试入口。服务启动时也会将已领取但中断的转写条目标为可重试失败，不覆盖中断前已生成的笔记。提交、列出与去重经 `GET/POST /v1/plugins/collect/entries` 插件 HTTP；共享 MCP 宿主也可用 `collect_submit(url, title?, template?)` 提交同一管线、用只读 `collect_status(id)` 查询同一记录，提交返回完整公开条目及是否新建，状态查询仅返回回执字段，不产生第二条数据路径。归档/丢弃/恢复是 `PATCH /v1/plugins/collect/entries` 上只动 lifecycle 一键的状态迁移：条目移出主列表但保留来源、处理结果与摘要笔记，恢复不重新采集，重复提交命中归档/丢弃条目时定位原记录、切到对应视图、不自动恢复。分类与标签是 Collect 局部元数据：分类定义在插件数据目录的保留名文件 `categories.md`（frontmatter 一个列表），条目按名引用（`category`）并带自由 `tags`；改名在同一请求操作内同步改写定义与全部条目引用，删除只把引用置回未分类；条目元数据走同一路由的 `set_meta` 动作（三态语义：新值/null/键省略），`GET/POST/PATCH/DELETE /v1/plugins/collect/categories` 管理定义；全部写入都在插件数据目录内，不改 Vault 其他笔记。Obsidian 采集视图提交链接、在主列表/已归档/已丢弃视图间浏览整理并阅读摘要；订阅等后续能力随对应票落地。AstrBot 的 QQ 私聊示例用共享 Collect 工具提交链接；独立总结流程仍保留。
- **知识园丁**（`gardener`，已交付）：把一批指定笔记整理成成熟笔记，并把整理报告交回工作台页面。没有模型可见的专用工具，也不写自己的数据目录：一次整理就是一个后台异步作业（`ctx.jobs`），写入由作业内的模型经 Core 的 `write` / `patch` 完成，整次整理合为一个可撤销快照。两种作业：`synthesize`（输入是一批来源，产出成熟笔记与 `gardener-report` 报告）与 `plan`（输入是范围 `{scope: "vault"}` 或 `{scope: "topic", text}`，只读标题、目录、标签与标题大纲，产出经 `gardener-plan` 围栏交回的若干主题簇，每簇 `{name, description, notes}`；主题入口只产一个簇）。规划的元数据边界由作业工具表保证，而且是 **allowlist**：`ctx.jobs.submit(..., allow_tools=("query_notes", "outline", "ark_plan"))` 让模型看得见、调得到的只有这三个——`read`、`search`、`recall`、全部写工具、两个挂载工具与批注组都不在其中。排除法在这里不够：批注组声明了 `keywords: ("批注", "改稿", "revise")`，而规划提示词逐篇带着候选笔记的**标题**，一篇名为 `笔记/批注写法整理.md` 的笔记曾因此让 `ark_annotations_list`（把正文以 `原文：「…」` 引回）与 `ark_annotations_resolve`（vault 写入）进入规划作业的工具表，两者都不是 `external_write`，排除法从未点名；allowlist 没有这个洞，因为它按「只允许这些」而不是「减掉这些」判。规划结果在解析时按提交时快照的可见笔记再过滤一次，`[core] ai_exclude` 与 `ark_ai: false` 的笔记不进入任何候选或簇。每个确认的簇各自提交一个 `synthesize` 作业；确认前的候选清单可增删。报告/规划缺失或不合格时作业仍记 `succeeded`，记录的 `result` 为空，页面显示原文并注明格式无效、不出现执行入口。设置项 `folder`（默认 `整理/`）决定新建成熟笔记的位置，提交时快照进作业 `input`。流程与写法由 `skills/gardener/` 与 `skills/gardener-plan/` 两个 Skill 规定，作业启动时经提示词首行的 `/<skill>` 强制装载。确定性评测在 `evals/gardener/`（专用评测库 + 七条真模型用例，评分全部确定性、不调评委模型），接入 `evals/gate.py` 的**手动套件** `--only gardener`：CI 与 pre-push 都不跑它。

**跨宿主的轻量卡片**：MCP Apps（工具返回 `ui://` 资源，宿主在对话里用 iframe 渲染）可以给外部宿主提供任务卡片、视频预览、发信确认这类小界面。它绑定在单次工具调用上，拿不到 Obsidian API，也不能常驻，所以不承担插件的主界面；各宿主支持情况不一，接入时再核对。

### 10.4 不做

- 自定义插件清单格式给外部宿主用。对外宿主仍只靠 MCP + Agent Skills + AGENTS.md；Ark 插件的元信息只在 Ark 内部使用。
- 自定义 hook 格式，或者对外开放 hook API。
- 在接口稳定前对第三方开放进程内插件 API（§10.3 加载第二步之前）。
- 自建插件市场。

未核实的生态归属、产品更名与清单格式不作为设计依据；需要新增宿主支持时，以当时的官方文档和实机验收为准。

## 11. 从 v1 移植什么

| 搬 | v1 位置 | 方式 |
|---|---|---|
| B 站字幕降级链、WBI、字幕错配校验 | `bili_summarizer/bili_transcript.py` `transcribe.py` | 代码移植，去掉对 agentlab 的依赖 |
| 文章抓取清洗 | `bili_summarizer/article_summarizer.py` | 代码移植 |
| 摘要 prompt | `bili_summarizer/prompts/*.st` | 改写进 `summarize` Skill |
| vault 工具语义 | `obsidian_agent_brain/tool_registry.py`（v1 有 28 个工具） | 只参考接口设计，挑出约 10 个，重新实现 |
| 旧评测材料 | `.ai/evals/tasks/golden-v1.jsonl`、`agentlab/agentlab/eval/golden.jsonl` | 仅作题型参考，不直接作为可比检索基线；新建真实笔记题集，见 §12 |

不搬：`scripts/`、`agentlab/eval` 框架、`operations/`、`control/`、记忆 v3 及其数据、run-ledger、能力冻结矩阵、6 套配置系统。

`bilibili_cookie.json` 是凭据，不进新仓库，改为放在 `.env`。

## 12. MVP

每个阶段都能单独用，验收方式是一段真实操作。

| 阶段 | 内容 | 验收 |
|---|---|---|
| M0 | ark-core 的 vault 和 history，单个常驻 MCP HTTP 服务（含实例锁和 token），`ask` Skill；资料限 Markdown 正文及基础元数据 | 先在 Claude Code 接上真实 vault，普通问答只读且带出处、资料不足时说明；用户要求后能写笔记并撤销写入；完成真实问题验收，随后在 Codex、dsh 验证同一服务与 Skill |
| M1 | context 和 memory，`ark-protocol` Skill；采集扩展 ark-bili、ark-article，`summarize` Skill，AstrBot 接入 | 在 QQ 里发一个 B 站链接或文章链接，生成笔记，然后在 Claude Code 里能检索到并接着讨论；A 设备保存话题断点后 B 设备能恢复；抽取失败不影响已保存断点；抽取全部为 `inferred`；模型修订不覆盖已确认记忆；过期并发更新待合并；普通检索不混入状态和日志 |
| M2a | ark-agent 进入 `ark serve` 进程（loop、`/v1`、外部写动作确认流程），ark-obsidian 基础面板（聊天、命令、记忆面板、历史面板），`organize` `review-memory`，`summarize` 加总结当前笔记 | 在 Obsidian 里完成"总结当前笔记 → 不满意就撤销"，一轮对话的多次写入只产生一个快照；在记忆面板里确认或驳回推断；调用一个不在免确认名单里的工具时出现确认卡片，拒绝后不执行（2026-11-16 人工验收 8 步全部通过，清单和逐条记录见 `docs/acceptance-obsidian-m2a.md`、票 14 的 Comments） |
| M2b | 调度器（含补跑）、插件宿主和 `ctx` 接口、插件发现和启用、ark-obsidian 插件视图加载；任务管理插件及组织与洞察增量 | 任务管理及组织与洞察增量已交付验收；M2b 人工验收清单 6 项全部通过。此前列出的真实 Obsidian 提醒/拖动、模型规划/拆分和外部宿主查询待验收项已由用户实机验收完成。 |
| M3 | Collect 手动采集列表首版（已交付），AstrBot 个人 QQ 私聊接入 Collect/Tasks（已验收）；后续方向包括邮件 MCP、产出工坊（每日摘要）及 RSS/来源订阅 | Collect 与 QQ 私聊入口于 2026-11-23 完成用户实机验收。邮件 MCP、产出工坊和订阅式采集尚未实施，具体范围与顺序待后续讨论；Collect 首版不包含自动轮询或 UP 主订阅。 |

### 指标

**问答验收**：先建立约 20 个基于真实笔记的问题，覆盖直接查找、跨笔记综合、中文短查询和资料不足；每题标注相关笔记与回答依据，回答须引用出处，资料不足时明确说明。旧版两套 golden 不直接作为可比检索基线；仅在同资料、同题目实际跑通两版后比较，不预先承诺新版命中率不低于旧版。记录所用资料、版本和模型等比较条件；个人资料不因评测或公开仓库而自动获得发布授权。

| 指标 | 目标 |
|---|---|
| 授权范围内默认路径上的逐次工具审批次数 | 0；记忆确认、过期更新合并和外部写动作确认按各自规则处理 |
| 真实问题检索与回答质量 | 按标注依据记录命中、引用支持和资料不足处理；同资料、同题目跑通后再比较 v1/v2 |
| 首答耗时 | 记录 v1 和 v2 的数字，做对比 |
| ark-core 代码行数（不含测试） | 约 3000 行以内作为复杂度参考；增长须说明原因，不作为硬验收门槛 |
| 前置依赖就绪后装好并跑通 M0 | ≤ 5 步，一条可复现安装路径；开机自启是可选步骤，不计入 |
| 推断被驳回的比例 | 只记录趋势，不设目标 |
| Ark 自有运行配置文件数量 | 3（`ark.toml` + `mcp.json` + `.env`）；外部宿主的连接配置另行提供 |
| 同一份 `skills/` 和 ark-core 在 Claude Code、dsh 里能用 | 两个宿主都跑通 M0 验收（Codex 已跳过） |

### 观测与评测闭环

验收靠人做，但「改动有没有把原来能用的弄坏」必须机器守。设计上是两个相接的闭环，细节和命令见 `docs/eval-loops.md`。

- **trace loop（观测）**：`[core] trace = off | summary | full`（默认 `summary`）。每轮对话写一条 `.ark/traces/<日期>/<turn_id>.json`：请求上下文、每次模型调用的正文/推理/用量/耗时、每次工具调用的参数与返回正文、确认决定、这轮最终落到 git 的结果。`ark trace list` / `show <turn_id>` 把它渲染成时间线。`summary` 截断到 400 字，`full` 保留到 20000 字。`full` 额外为每一步记下 `view`（实际送模的投影视图，含系统常驻区与折叠存根）和 `projection`（这一步折叠了哪些回执、原长多少），所以同一文件同时回答「模型看到了什么」和「工具回了什么」。轨迹只留在本机，供用户与开发者调试和回放，不是上传或共享的遥测；`full` 会把笔记正文写进 `.ark/`（不进 git），因此不因隐私假设要求降档，凭据仍按 §2 第 5 条不进日志。轨迹按 `core.trace_keep_last`（默认 500）在每轮结束后滚动清理；升格用例在 `evals/cases/` 自带 `turns` 与 `fixture`，不受清理影响。
- **case loop（评测）**：一条真实轨迹可以 `evals/loop.py promote` 成 `evals/cases/<id>.json`，字段是 `turns` + `fixture` + `expected_behavior`（给人看）+ `rubric`（给机器判）。rubric 是二元检查：`no_error`、`called`、`not_called`、`no_write`、`file_exists`、`file_contains`、`commit_touches`；失败按归因表映射到规划与路由、工具执行、指令遵循、风险层。
- **门禁**：统一入口是 `evals/gate.py`，跑手写用例 + 升格用例，退出码 0/1/2。pre-push 钩子（`scripts/hooks/pre-push`）跑升格用例，CI 的 `evals` job 跑全套。缺模型配置时默认跳过并在报告里标 `skipped`（CI 发 warning），`--strict` 下算失败。
- **不做**：不自动判定「答得好不好」。一条轨迹要不要变成标准由人决定，机器只守已经人定的那几条 rubric；`expected_behavior` 只描述过程，不替代人评。
- **已知边界**：trace 只在 ark-agent 的回环里写，所以 Claude Code、dsh 这类直接调 MCP 工具的宿主不产生轨迹，它们的证据只有 `ark/feedback.jsonl`（`via` 字段）和 commit 主体（`ark(<host>): …`）。要不要把记录点下沉到 ark-core 的工具调用层，见 §14 待定第 4 条。

## 13. 不做清单

每条都写了什么情况下重新考虑。没有这个条件，就不做。

| 不做 | 原因 | 什么时候重新考虑 |
|---|---|---|
| vault 写入的审批队列 | git 回滚已经兜底 | 出现过 git 救不回来的写入事故 |
| 多 agent、planner、模式切换 | 当前交付先用简单 loop | 出现单 loop 做不了的真实任务 |
| agent 运行的任务状态机 | 没有长时编排的需求；任务管理插件里用户的待办状态只是 frontmatter 字段，不是编排 | 同上 |
| MVP 阶段的向量检索 | FTS5 trigram 先跑真实问题题集 | 真实问题暴露词面检索无法合理解决的质量缺口；与 v1 的比较仅在满足 §12 条件时采用 |
| 自建 QQ 网关 | AstrBot 直接连 MCP | AstrBot 不能满足需求 |
| 自写邮件收发 | 先用现成的 IMAP/SMTP MCP server | 现成的满足不了，比如缺少需要的筛选或不支持国内邮箱 |
| 按注解自动放行外部动作 | 注解由 server 自报，不可信 | — |
| 守护进程、自动重启 | 交给操作系统的开机自启 | — |
| Core、agent、插件分成多个常驻进程 | Ark 本身就是一个 agent，一个 `ark serve` 进程、一个端口、一个 token 就够；包之间仍按 MCP 接口隔离 | 出现单进程扛不住的负载，或需要单独重启某一部分 |
| 插件的在线安装、热加载、更新推送 | 首版放进目录、改 `ark.toml`、重启即可 | 第三方插件多到手动管理吃力 |
| 按宿主或分身划分记忆范围 | 多分身就是共用一个大脑 | — |
| 自建评测框架 | golden 题集加一个打分脚本就够了 | 评测规模超出脚本能处理的程度 |
| 自写各家模型的客户端 | 用 LiteLLM | — |
| 迁移 v1 的记忆数据 | 已确认新版状态从空开始，继续使用既有笔记 | — |
| 多用户、云端部署 | 个人系统 | — |
| 照搬 v1 插件里的各类面板 | 见 §8 | 真的每天在用，按 Ark 插件约定重写（§10.3） |
| Ark 插件用私有数据库 | git 回滚、搜索、forget 覆盖不到 | — |
| 给 AI 编码助手写的长规则文档 | AGENTS.md 不超过 50 行 | — |
| `sys.path` hack、多套配置系统 | 用 uv workspace，配置只有三个文件 | — |
| 给外部宿主的自定义插件清单、hook 格式、插件市场 | 对外宿主 MCP + Agent Skills + AGENTS.md 已经覆盖，见 §10.4 | 出现这三样表达不了的真实跨宿主扩展 |
| 接口稳定前对第三方开放 Ark 插件 API | 先用自有插件把接口磨稳 | 三个插件跑通、接口一段时间没有破坏性改动 |
| Obsidian 移动端适配 | 多端先覆盖不同 agent、QQ 和邮件渠道 | 有在手机 Obsidian 里使用 Ark 的真实需求 |
| 设备之间同步 git 或 `.ark/` | 只有一台机器跑大脑，见 §3.3 | — |
| Agent 框架（Pydantic AI、LangGraph 等） | 先实现自有简单 loop，模型调用走 LiteLLM | 出现简单 loop 无法合理支持的真实需求或明显的维护负担；行数只作参考 |

## 14. 定案记录

### 已确认的设计基线（2026-10-31）

Q1–Q24 逐项确认后，用户于 2026-10-31 回复“整体确认”，本轮设计对齐完成。以下结论作为后续开发基线；工具参数仍待接口设计细化，数据待定项按下节验证后决定。

- 产品用户、交付顺序和迁移边界：见 §0.1。
- 单主机管理及离线成本：见 §3.3 与 ADR 0001。
- 话题线程归属、明确选择及保存承诺：见 §4.2、§5.3。
- 长期记忆范围、确认语义及完整会话默认不归档：见 §4.3、§5.1、§5.2。
- 并发更新留待合并；Git 修改前快照仅覆盖本次操作涉及的文件：见 §4.4、§5.3。
- 真实问题验收与比较条件、问答默认只读、忘记只移除当前记忆、首发安装面向愿意配置本地服务的用户：见 §0.1、§4.3、§12。
- 单个常驻 HTTP Core，本机与远程共用，首发不提供 stdio Core：见 §3.3 与 ADR 0001。
- Claude Code → dsh 的 M0 验收顺序，首次公开发布前两者均验收，Codex 已跳过，连接配置独立：见 §10.2。
- 保留三层架构，M2 再做自有 loop 与 LiteLLM；行数只作复杂度参考：见 §6、§12、§13。
- ~~首发不接入外部写动作~~（v0.5 改为接入，见下节）；采集扩展只返回素材，第三方工具的确认由调用宿主负责：见 §6、§9。
- 模型修订已确认记忆时只生成推断候选，用户接受后才替换；断点保存独立于可选抽取报告结果：见 §4.2、§4.3、§5.2。
- 预算只约束 Ark 自己发起的模型调用，涵盖 loop 和记忆抽取；外部宿主自行管理其调用：见 §2、§6。
- M0 只处理 Markdown 正文及基础元数据；普通笔记检索排除状态、确认日志和会话归档，记忆经专门入口保留状态：见 §4.1、§5.4。

正文各节原有的"（2026-10-31 确认）"标注已移除，以本节为准。

### v0.5 修订（2026-10-31）

用户审阅 v0.4 后确认以下修订。

**接入外部写动作**（取代"首发不接入"）。项目的两个核心需求是知识的收集、处理与复用，以及多端整合，复用包括把结果送出 vault，不能为了方便删掉。

- 规则：ark-agent 中执行前确认；定时任务启用时一次性授权；外部宿主调用时由宿主负责审批。见 §2、§6。
- 首个外部动作是邮件，优先用现成 MCP server。见 §9、§12 M3。

**采集提前到 M1**：ark-bili、ark-article、`summarize` 和 AstrBot 接入从 M3 移到 M1，和接续思考同期验收；M3 只剩邮件和每日摘要（v0.6 起每日摘要并入产出工坊插件，M3 另加采集插件）。见 §0.1、§7、§12。

**多端的范围**：现阶段指不同 agent、Obsidian、QQ 和邮件这些渠道；Obsidian 移动端暂不适配，插件声明仅桌面。见 §0、§8、§13。

**补上的实现缺口**：

- 实例锁 `.ark/core.lock` 与系统开机自启：§3.3。
- `remember` 只写推断；确认记录通道并可一键降级：§4.3、§5.2。
- `rev` / `base_rev` 检测过期更新，待合并文件位置：§4.2、§5.3。
- Obsidian 记忆和历史面板直连 Core：§3.2、§8。
- 预算分开计数：§6（v0.7 起改为单进程）。

**减法**：

- 短查询改用 FTS5 表上的 `LIKE` 扫描，去掉 ripgrep：§4.1。
- 本机连接也使用 token，不再按"是否开放局域网"分两种配置：§3.3。
- 会话归档只供人回看，不进按需层：§5.1、§5.4。

**考虑过、未采纳**：把记忆抽取挪到宿主侧。仍由 Core 在 `checkpoint` 时抽取。

### v0.6 修订（2026-10-31）：Ark 插件

用户确认按"Ark 原生功能插件"方向修改设计。任务管理、产出工坊、采集这类功能需要独立界面、定时运行，还要用 Ark 自己的上下文、预算内模型调用和通知；普通 Obsidian 插件拿不到这些，MCP Apps 的界面绑定在单次工具调用上、不能常驻，也都不够。

- **新增扩展类型 Ark 插件**：后端在 ark-agent、界面在 ark-obsidian、数据在 vault（v0.7 起改为可见的插件数据目录）；`ctx` 能力清单、规则和加载见 §10.1、§10.3。
- **ark-agent 改为常驻**，内置调度器，作为插件宿主（v0.7 起和 Core 同一进程）；原 pipelines 改由插件注册定时任务。见 §3、§6。
- **ark-obsidian 增加插件视图加载接口**，主插件不写死任何功能界面。见 §8。
- **ark-core 不变**，M0、M1 不受影响。
- **里程碑**：M2 加插件 API（v0.7 拆为 M2a、M2b） 和任务管理插件；M3 的每日摘要并入产出工坊插件，另加采集插件。见 §12。
- **放宽的"不做"**：原"不做进程内插件 API"改为"接口稳定前不对第三方开放"；对外宿主仍只靠 MCP + Agent Skills + AGENTS.md。见 §10.4、§13。
- **借鉴 Cordis 的一点**：每次注册返回撤销函数，停用时逆序撤回；不引入 Cordis 本身。
- **MCP Apps** 只用于跨宿主的轻量卡片，不承担插件主界面，接入时再核对宿主支持。

### v0.7 修订（2026-10-31）：单进程、快照、插件落地细节

用户审阅 v0.6 后确认以下修订。

- **单进程**：Ark 本身就是一个 agent。Core、自带 agent 和插件跑在同一个常驻 `ark serve` 里，一个端口、一个 token、一个开机自启项；ark-core、ark-agent 仍是独立的包，agent 经 MCP 客户端接口调 Core。见 §0、§3、§6。
- **快照按操作，不按调用**：一轮对话、一次 Skill、一次定时任务运行合成一个快照，提交信息带来源，历史可按来源筛选；外部宿主仍是每次写工具调用一个快照。见 §2、§4.4。
- **存储可替换**：history 对内只有建快照、列快照、撤销三个操作，现阶段用 git 实现，以后可换云端存储（可能的商业化方向），工具接口不变。见 §4.4。
- **插件数据放可见目录**：`ark.toml` 的 `plugins.data_dir`（默认 `Ark 工作区`），每个插件一个子目录，能看、能搜；`ark/` 只放内部状态。见 §5.1、§10.3。
- **插件上下文走文件**：插件写 `context.md`，`resume` 读入常驻层，外部宿主也能拿到；Core 仍不知道插件。见 §4.2、§5.4、§10.3。
- **路径守卫收紧**：通用工具拒绝点开头路径、`ark.toml` 和 `ark/` 状态目录，`write`/`patch` 只写 `.md`。见 §4.1。
- **补跑**：错过的定时任务按 `catch_up` 启动后补跑一次，提醒类默认开启。见 §6、§10.3。
- **插件设置不进 `ark.toml`**：存在插件数据目录的 `settings.md`，`ark.toml` 只由用户手写。见 §6、§10.3。
- **插件安装**：放进 `plugins/` 或 `~/.ark/plugins/`，Ark 启动时发现并列出，首版由用户在 `ark.toml` 手动启用；在线安装、热加载、更新推送不做。见 §10.3、§13。
- **M2 拆成 M2a、M2b**：先 agent 和基础面板，再调度器、插件 API 和任务管理。见 §12。
- **具体插件另行设计**：任务管理、产出工坊、采集的数据格式（如是否兼容 Obsidian Tasks 语法）和外部依赖（如公众号要 RSSHub 一类服务）各自单独设计和验收，本文只定插件约定。

### v0.8 修订（2026-11-16）：观测（trace）与评测（case）双闭环

M2a 的人工验收暴露出一个缺口：`ark/agent-runs.jsonl` 只有轮次边界的审计（谁调了什么工具、成功与否、整轮 token），**没有内容**——没有用户原话、没有工具返回的正文、没有按轮次的用量。于是「模型为什么答错」无法回答，也没有任何机制把一次失败钉成回归用例。按 `docs/eval-loops.md` 落地两条相接的闭环（设计见 §12 观测与评测闭环）：

- **trace loop**：新增 `ark-agent` 的 `TraceRecorder` 与 `[core] trace`（`off|summary|full`，默认 `summary`），每轮一条 `.ark/traces/<日期>/<turn_id>.json`；`ark-core` 加 `trace_view` 和 `ark trace list|show|prune` 用于回放。不改变任何工具语义，写盘失败只吞异常，不影响对话。
- **case loop**：`ark-core` 的 `case_grade` 定义二元 rubric 检查与归因表；`evals/loop.py` 把一条轨迹 `promote` 成 `evals/cases/<id>.json` 并可回归；`evals/gate.py` 是统一门禁入口（0/1/2），接上 pre-push 钩子（`scripts/hooks/pre-push` + `scripts/install-git-hooks.py`）和 CI 的 `evals` job。
- **跳过而不是假装通过**：缺模型配置时门禁默认 `SKIP` 并退出 0，报告标 `skipped`，CI 据此发 `::warning::`；`--strict` 才把缺配置算失败。理由是没有 key 的机器不该被判失败，但「绿而没证明任何事」必须可见。
- **边界**：Trace 留存在本地，供用户与开发者调试和回放；`full` 会把笔记正文写进 `.ark/traces/`（不进 git），`promote` 只生成过程性 rubric，「答得对不对」仍需人补一条；`ark-core` 内部（索引、检索打分、抽取）仍无日志。

### v0.9 修订（2026-11-25）：Agent 优化与领域边界

本次决策基于 `docs/agent-optimization.md` 与 Tau 参考调研逐项对齐。以下为设计目标，不是已交付的代码承诺；逐项实现、自动测试及宿主验收仍需按证据记录。

**ADR 0003：自带 Agent 保持 Ark 自有薄回环，借鉴而不引入 Python Tau**。Ark 保留 Python 单进程、扁平主回环、LiteLLM 模型适配与 MCP 工具调用。Python Tau 的 provider-neutral loop、事件与会话修复是有价值的参考，但其 coding-agent 定位及现有接口并未直接解决 Ark 的上下文、授权续接、操作快照和结果未知恢复。现阶段不引入 `tau-ai` 运行依赖，也不创建通用 Harness；若未来出现能通过公开接口替代一整块重复维护职责的候选，再对该具体能力评估。完整背景与权衡见 [ADR 0003](adr/0003-flat-agent-loop.md)。

- 工具副作用类别与归属工具组由受信服务注册端作唯一真源，跨受信进程内 MCP 元数据传递；外部 MCP 自报注解不可信。以风险契约驱动确认、只读并发和渐进披露，禁止根据 `mcp__ark-core__` 前缀一概免确认。详情见 §6.1。
- Core 负责所有宿主共享的工具语义、`read` 正文与行数元数据契约、检索排序与邻域指针；Agent 负责本地送模视图、首轮常驻层、Skill 驻留、循环与会话级护栏。Skill 扩展元数据须兼容 Agent Skills 规范。
- 会话记录、轮次原貌缓冲、运行轨迹和送模投影视图是不同对象。运行轨迹是本地调试资产，不是遥测；Trace 以实际送模视图为准，保留可用的工具原始结果，并按配置滚动清理。
- 超时、取消或断连导致工具结果未定时不得盲目重放：库内写入先核验，外部写动作停止并人工核实；操作中断仍收束已发生的 vault 写入为可撤销快照，并记录停止原因与快照标识。
- Evals 补入无需模型密钥的 MCP 契约/扩展故障回归，以及模型、参数快照、数据集版本和 passed/failed/skipped 分项。方案状态与代码、自动测试、宿主实机及真实部署证据分开管理。

### v1.0 修订（2026-11-27）：Core 地基升级与契约自描述

本轮对应 `2026-11-26-master-action-plan.md` 的 Wave 1（`T01`–`T04`）与 `T10`，规格与票在 `.scratch/core-foundation-v2/`。**证据等级：代码实现与自动测试通过；目标宿主与真实部署验收未做**（见下）。

- **内容哈希与写入乐观并发**：`read` 在 `CallToolResult._meta` 增补 `content_hash`（整篇原始字节的 SHA-256），正文仍是纯净 Markdown。`patch`、`write`、`set_props` 接受可选 `expected_hash`，比对在统一写入锁内、先于任何 `find`/`heading`/`edits`/无变更判断，不匹配即以 `VAULT_CONTENT_CONFLICT:` 拒绝且零写入；`create` 不接受该参数。此举同时修掉一个真实缺陷：`check` 原本在 `WRITE_LOCK` 之外执行，检查与落盘之间存在丢更新窗口。
- **结构大纲与批量原子修改**：新增 `outline(path)`；`patch` 增第三种互斥形态 `edits=[{find, replace, near_line?}]`，全部基于同一原文计算偏移，零命中、无法消歧或区间重叠时整批拒绝。
- **派生索引 v3 与 AI 检索隐私阀门**：`notes_meta` 属性派生表（含 `content_hash` 幂等键与 `parse_error` 诊断）与 `ai_flags` 决策缓存；`ark_ai: false` 与 `[core] ai_exclude` 让笔记物理不进 `notes`/`notes_meta`/`edges`，`links` 也不把私密笔记当邻居，但显式 `read`/`outline`/`links` 仍按路径打开它。新增 `query_notes`。
- **检索结果契约**：`search` 命中增补 `summary`、章节面包屑 `section`、相关度 `score` 与排位 `rank`；`recall` 的笔记结果同源透传。显式 `draft`/`archived` 仅在同等命中层级内让位（0.85 因子），不推翻已标定的字段权重。索引仍是每篇笔记一行，不引入分块与 `max_per_note`。
- **工具组契约自描述**：`ark-plugin.toml` 的 `[disclosure]` 与扩展受信注册侧的组级声明经 `_meta.ark.disclosure` 透传，Agent 侧硬编码的组名表与 BV 号特判已删除；外部 `mcp.json` 自报的披露元数据仍完全忽略。
- **记忆负样本反哺**：抽取提示词会带上 `ark/feedback.jsonl` 中被 `reject`/`downgrade` 的近期反例（独立 600 token 预算、最多 15 条、坏行跳过），该文件仍只承载长期记忆反馈。

**实机验收（2026-11-28，已通过）**：部署至活 Vault `accept-vault`（242 篇笔记），启动行代码哈希 `f839083` 校验通过；服务端核验：`read` 的 `_meta.content_hash` 在场（本条此前标注"尚未实机验收"，本次验掉）、`outline` 返回行数/哈希/frontmatter 键/标题区间且零正文读取、`query_notes` 与 `links` 在线且契约完整、33 个工具全部携带 `_meta.ark`、vault 外路径被 `path escapes the vault` 拒绝。用户在 Obsidian 实机确认：结构问答复走大纲/属性索引不盲读、真实编辑直接落盘（vault 内写不弹确认卡为正确行为，安全网是 git 提交与 `undo`）、撤销可恢复、外部写（`bili_transcribe_start`）弹确认卡、vault 外文件读取被拒。**仍开放**：`DRAFT_FACTOR=0.85` 未扫描标定；`ark_ai` 阀门未在真机单独实测（需带 `ark_ai: false` 的笔记对照）；Claude Code / dsh / AstrBot 宿主未逐一回归。

### Spec 2 修订（2026-11-28）：Agent Harness 交互、工作台感知与模型中台

本轮对应总施工任务书 Wave 2（`T05`–`T09`），规格与票在 `.scratch/agent-harness-v2/`。**证据等级：四级齐备——代码实现与自动测试全部通过；2026-11-29 在活 Vault `accept-vault` 经 Obsidian 面板实机部署验收通过；外部宿主（Claude Code、dsh、AstrBot）未逐一回归**（见下）。

五组能力（按实际实现回写，路由与事件的完整清单见 §6 接口段）：

- **审批附言、运行中插话与点踩轨迹闭环（T05）**：`POST /v1/actions/<id>` 的决定体支持可选 `reason`——拒绝时成为回灌给模型的收据，批准时追加到工具回执尾部（绝不改动已批准参数），空白视为未附言。活跃轮次可经 `POST /v1/sessions/{id}/steer` 无损插话：消息在当前工具批结算后、下一步模型请求前并入对话（`ark.steer` 事件确认），会话不存在或轮次已关闭一律 409 并说明原因；入队在 append 后复查关闭态以收窄竞态窗口——窗口收窄但未消除，残留窗口与轮次关闭竞态共担。SSE 事件全链透传 `turn_id`（`ark.session` 起即携带）。点踩反馈写入 vault 本地侧车 `.ark/turn-feedback.jsonl`，与 Core 独占的长期记忆反馈日志 `ark/feedback.jsonl` 严格分离：`POST /v1/turns/{turn_id}/feedback` 单轮评分（含可选分类与理由，空白视为未填）、`GET /v1/turns/feedback` 按时间倒序列表；`evals/loop.py promote-feedback` 除单条/最新默认外支持多 id 与 `--all`（升格全部点踩记录，逐条走既有管线并输出汇总），全程无需模型密钥。
- **工作台焦点阅后即焚与前置参考芯片（T06）**：聊天请求可选携带 `ark.workbench`（`active_note`：`path`/`visible_range`/`selection`——Obsidian 面板在发送时经编辑器 API 采集；`attachments`：插件视图挂载的条目卡片。以及本篇未解决批注数 `open_annotations_count`，取自与「批注」Tab 徽标共用的实时计数缓存，两处永远一致）。焦点只贴附在当步送模投影视图的最新用户消息上方，绝不进入轮次原貌缓冲、会话文件与运行轨迹；不合法子字段静默丢弃而非 400，绝不持久化。只读检索/读取工具结算后即刻发出 `ark.references` 事件（逐事件只带新增路径），前端在正文吐字前渲染可点击的参考笔记胶囊。
- **规划草稿槽（T07）**：系统区 `working_plan` 具名段 + 进程内元工具 `ark_plan` 维护步骤清单与已读锚点，免受历史投影折叠影响；每次更新推送 `ark.plan` 事件（先于同一调用的回执），轮次结束自动清空。步数上限与状态枚举以 `ark_agent.plan` 的 `MAX_STEPS`/`STATUS_VALUES` 为唯一真源（工具 schema 引用同一常量）；元工具不受渐进披露隐藏、不触发确认、不参与只读并发批、不被重复读取护栏短路。
- **历史配对自愈、操作微摘要与增量压缩（T08）**：每次送模前执行确定性工具调用配对自愈（缺失回执补中断说明、孤儿工具消息剔除），根除断流残留导致的上游 400。重启水合时为有工具执行或提交的轮次生成不超过 60 估算 token 的确定性操作微摘要（关键工具、涉及路径与 `commit` 短码，绝不含工具正文）。送模投影的估算 token 越过 `[model] context_window` × `compact_threshold_ratio` 水位线时，把早期已完成轮次压缩为四节结构化摘要（`fast`→`extract`→`chat` 顺序取模型，计入 `[budget.agent]`）；摘要「短于原文」按 CJK 感知的估算 token 判定（英文字符按 1/4 计），结构合法、非空实质、无拒答词三级校验，任一失败、预算耗尽或模型错误都原样保留原文；压缩只重写内存缓冲，磁盘会话与轨迹是证据不是草稿。
- **三档模型中台、思考块净化与流式前容灾（T09）**：`[model]` 可选 `fast`/`deep`/`fallbacks`/`context_window`/`reasoning_effort`（省略即兼容单 `chat`）；请求 `ark.tier` 取 `auto|fast|chat|deep`，`auto` 零前置分类直走 `chat`，未配置档透明回退并在轨迹记录。统一 `<think>` 思考块净化器（`ark_core.thinking`，整段与流式同一扫描器）接入记忆抽取、断点整理、插件 `ctx.llm`、历史压缩与主对话流：主对话流在容灾包装内对 `content` 逐 delta 过滤（标签跨分片切开也正确），容灾闸门以过滤后的业务文本为准——纯思考流视为空回、可容灾切换，气泡正文无残留；分离出的独白经既有 `reasoning_content` 通道转发面板并写入轨迹 `reasoning`。主模型首条业务分片前遇 429/5xx/断连/超时/空回时按 `fallbacks` 顺序自动切换（`ark.failover` 事件与轨迹记录，错误文本统一脱敏），首字已发出后严禁重放。`POST /v1/models/check` 与 `ark doctor --probe` 提供保存前连通性探针：一次 `max_tokens=1` 的最小真实调用，结构化分类与人话提示，不保存不修改。

**有意取舍（双轴审阅裁定为不改）**：

- 容灾闸门把 `reasoning_content` 原生通道也计入「已到用户眼前」——方向安全加严：宁可少一次切换，也不在面板上重放一段已展示的独白。
- 水位压缩每轮至多尝试一次，不因模型拒绝校验而重试：一次失败的压缩不应在随后的每一步重复付费。
- 前端 `sendSteer`（steer 端点的客户端封装）在实机验收初版无生产调用方；验收暴露输入框被流式态禁用、插话无入口后，运行中 Enter 已路由至 steer（见实机验收记录），该取舍不再存在。

另有两处实现兼容层按原样保留：`session_store` 的 TARGET_KEYS/TOOL_VERBS 硬编码清单，与 `run_log` 对 `ark_core.security.redact` 的 re-export。

**实机验收（2026-11-29，已通过）**：部署链 `f164c8d → 9590a1b → d231a93 → 09c1227`（验收中揪出 5 个真缺陷并当轮修复，见下），最终以面板自管生命周期运行（启动行哈希 `09c1227` 校验通过）。服务端核验：`/v1/models` tiers 在未配置 fast/deep 时正确降级、`ark doctor` 离线与 `--probe` 两形态全绿、`/v1/models/check` 对官方与 mxzzz.xyz 中转两轮真实探活命中、空闲会话 steer 409、点踩侧车落盘且 API 可查、Vault Git 与 `ark/feedback.jsonl` 零污染。用户实机确认：划选/打开笔记的工作台感知直达（"改我选中的这段"）、参考胶囊先于正文渲染且点击可达、运行中 Enter 插话生效、轨迹展开无报错、点踩（含分类与理由）落盘、「核查源笔记」追问、重启后续聊经操作微摘要直达、配置面板切换模型端点（官方 → mxzzz.xyz 中转，探针 3.1s ok）。

**验收期修复的 5 个实机缺陷**（自动化门禁均未拦截，实机验收的价值实证）：

1. `ark.tool_call` 的 `arguments` 前端类型谎报为 string（线上是解析对象），轨迹展开真机抛 `raw.trim is not a function`——类型 truthful 化 + 归一化渲染 + 夹具对齐线上形状（`9590a1b`）。
2. 宽检索命中数十篇时参考胶囊刷屏——上限 8 个 + "+N 更多" 就地展开（`9590a1b`）。
3. 输入框流式期被整体禁用，steer 端点存在但无入口——运行中 Enter 即插话，`ark.steer` 渲染为用户消息（`9590a1b`）。
4. 配置面板保存档案向 `[model]` **追加**重复键（模板字符串里 `\s` 退化为字面 s，替换分支永不命中），TOML 解析崩溃、服务起不来——键查找改为解析行首标识符，补齐 setModelKey/apply-twice 幂等测试（`d231a93`；该模块早于 Spec 2 且零测试覆盖）。
5. `ark.error` 后端双形状（预算=`code+message`，模型/服务=`error+category`），前端只认前者——模型失败在面板炸成 `undefined.trim` 而非显示真实错误。前端先归一化两形状过渡（`09c1227`）；Spec 3a 契约门禁落地时后端已统一为规范形状 `{code, message, category?, turn_id?}`（`343c42f`），全部 `ark.*` 载荷以 `packages/ark-agent/contract.schema.json` 快照为线上权威，legacy `{error, category}` 形状不再是契约的一部分。

**挂起项（按用户裁量）**：审批附言（2-1/2-2/2-3）的实机载体待外部 MCP 工具自然使用（本 vault 对话流外部写稀少，机制自动化已覆盖）；collect/tasks 视图的挂载按钮未接入（能力已交付）；水位压缩、容灾切换、think 净化为自然观察项；`ark_plan` 为模型自主选用，短任务未触发（机制自动化已覆盖，用户裁量：分钟级任务价值有限，留待长程任务）。

### Spec 3a / 3b / 4 修订（2026-11-29 ～ 2026-12-02）：共享 UI 与契约门禁、划词批注共笔、知识园丁

- **Spec 3a（`ui-foundation-and-contract`，2026-11-29 已交付并实机验收，`41b8d60`）**：确立 `main/DESIGN.md`（4px 栅格、90:10 中性色、`button.` 选择器卫生）；新增 `packages/ark-ui/`（Preact + `--ark-*` 语义 Token + `SplitDiffView` 词级对照 + 真实 Chromium harness）；在 `ark-agent` 落地 `contract.schema.json` 前后端 Pydantic 单源契约门禁，并随后于 2026-12-02 完成顶部导航压缩与宽双栏 Diff 弹窗打磨。
- **Spec 3b（`coauthoring-and-annotations`，已交付，`dce6c86` / `185387e`）**：落地 `ark_core.annotations`（`ark/annotations/<path_hash>.json` 弹性锚定、`move` 伴随迁移、排除出普通检索）与 `/v1/annotations/*`、`POST /v1/creation/inline` HTTP 边界（ADR 0005：不暴露到外部 `/mcp`、日常 UI 编辑不刷 Git commit）；Obsidian 端通过 CM6 薄适配器提供彩色下划线与划词轻浮条（`添加到对话` / `快捷润色` / `加批注` / `删减`）及原生「批注」Tab；`skills/revise/SKILL.md` 保证按批注改稿与批注核销落入单个 Git 快照，`undo` 同步还原正文与批注状态。
- **Spec 4（`knowledge-gardener`，2026-12-02 已交付并实机验收，`dc554de`）**：按 ADR 0007 在宿主落地通用后台异步作业引擎 `ctx.jobs`（`.ark/jobs/<id>.json`，最多 2 并发排队，重启标 `interrupted` 可重跑，不挂载 `external_write`，规划作业通过 `allow_tools` 白名单严格锁死元数据边界）；Core 新增 `delete` 工具（支持替换吸收并全库重写入链，只读目录拒删）；上线 `plugins/gardener/` 三种入口（目录/标签/手动多选、主题入口、全库规划）与「删除建议默认全不勾选，人工勾选后单快照删除并自动修全库双链」；在 `accept-vault` 完成 Obsidian CLI 实机三入口 + 勾选删重 + `unresolved` 零断链交叉校验及 `evals/gardener/` 确定性评测（见 `docs/agents/deploy-checklist.md`）。

### 仍待定，等数据再定

1. **中文检索的默认 token 化与权重**：仍须以真实问题集验证。候选 CJK 单双字索引、AND→OR 回退与字段权重实验方法见 §6.1；实验前不把算法参数视为最终数据结论。
2. **记忆一条一个文件，数量多了会不会太乱？** 先在 Obsidian 里排除 `ark/` 目录（只含内部状态）。按 `kind` 合并成几个文件的代价是 git diff 变粗，条目过千再看。
3. **常驻层预算与上下文窗口参数**：设计中的初始预算不作为铁律；按真实常驻内容分布及端到端评测标定，实验方案见 §6.1。
4. **Trace 的记录边界是否扩展到 ark-core 工具调用层？** 当前 `TraceRecorder` 挂在 `ark-agent` 的 `run_turn` 上，因此只有经过 Ark 自带 Agent 回环的对话留有运行轨迹；Claude Code、dsh、Codex 等直连 MCP 工具的调用不产生 Agent 运行轨迹，也无法进入现有 `case loop`。可能的路径是在 Core 工具分发处记录与 Agent 无关的工具调用证据（如 `.ark/tool-calls.jsonl`），代价是 Core 需要获得操作/调用边界；这类记录只能说明调用与返回，**不会包含外部宿主模型的正文和推理**。外部宿主是否需要单独的工具调用记录，仍按原触发条件讨论；本地 Agent Trace 的保留与调试不依赖该决定。
   - 下沉：在 ark-core 的工具分发处记一条与 agent 无关的调用记录（`.ark/tool-calls.jsonl`，或按宿主会话分文件，再让 `promote` 认它）。代价是 ark-core 目前不知道"轮次/会话"是谁，要么引入这个概念，要么让调用方把边界传进来；而且这样只能覆盖"调了什么、返回什么"，**模型正文与推理仍不可见**（那些只在 agent 回环里）。
   - 不下沉：外部宿主继续只留 `ark/feedback.jsonl` + commit 主体作为证据，接受"能证明做了什么，不能证明为什么"。
   
   **拍板的时机**：外部宿主真正常用起来（现在只有验收在用），或者出现一次"外部宿主答错、但现有证据无法归因"的实例。在那之前维持现状。

5. **是否投入本地转写 GPU 加速？** 当前 B 站本地转写在缺少 cuBLAS 时自动回退 CPU，功能可用但耗时较长。候选方案是在部署环境提供 `nvidia-cublas-cu12`、`nvidia-cudnn-cu12`，并让 `ark-bili` 定位其 DLL；或继续保持 CPU fallback，不增加部署依赖。待根据实际转写频率、目标机器的 NVIDIA 环境和额外依赖维护成本决定；未决策前不把 GPU 依赖设为必需项。

