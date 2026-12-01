# Ark 插件（M2b 已随 tasks 插件落地）

插件与 Ark 具有相同的进程权限：插件代码在 `ark serve` 进程内运行，不是安全沙箱。只启用自己编写或审查过的代码——这条提示同时显示在 `ark plugins`、`/v1/plugins` 与 Obsidian 设置页。代码目录在 Vault 外，不随笔记同步；插件数据是 Vault 内的普通 Markdown，可搜索和撤销。当前不承诺第三方接口兼容。

在 Vault 的 `ark.toml` 中手工配置，然后重启 `ark serve`：

```toml
[plugins]
enabled = ["tasks"]
data_dir = "Ark 工作区"
```

启用名单由用户手写，修改后重启生效；首版没有在线安装、热加载或界面启停开关。删除名单里的名字并重启即停用：停用会撤回该插件的工具、HTTP 接口、界面资产、设置页与通知接收，保留它的全部 Markdown 数据。零插件不影响 Core 与基础面板；任务的手工管理、查询与提醒也不需要聊天模型。

`ark plugins --config <vault>/ark.toml` 列出发现的插件、版本、启用状态和声明错误；Obsidian 设置页显示同一份运行状态（含加载错误）。加载失败会撤回该插件已完成注册并报告错误，不影响其他插件与基础功能。

## tasks 插件

数据放在 `<data_dir>/tasks/`，每项任务一个 Markdown 笔记；`list_tasks` 跳过保留的 `context.md`、`settings.md`、旧版 `scheduler.md`、`notifications.md` 与整个 `reviews/` 保留树（回顾笔记目录，见下）。例如：

```markdown
---
id: task-one
title: 阅读设计
status: doing
due_at: 2026-11-17T09:00:00+08:00
tags: [工作, 报告]
parent: null
---
手写描述。
```

- 状态为 `todo`（待办）、`doing`（进行中）、`done`（已完成），新建默认 `todo`；无截止时间或父任务时用 `null`。系统生成的任务 ID 形如 `t-20261118-1a2b3c4d`。
- 截止时间必须带 UTC 偏移（也可加引号），它就是提醒时间；无截止时间的任务不提醒。
- `start_at`（可选，可空，须带 UTC 偏移）是跨日窗口的显示起点，只在显式传入时写入（更新时 `null` 清除、键缺省不动）；plan/split 不推断它；它不触发任何提醒与调度，提醒合同仍只看 `due_at`。
- `parent` 指向同插件的任务 ID；父任务必须存在，自引用与成环被拒绝。父子状态互不级联。
- `tags`（可选字符串列表）是自由标签，原样保留不裁剪：HTTP 和 MCP 创建时省略不落 frontmatter 键，显式 `null` 写为 `tags: null`，列表写入时去重保序；plan/split 不写此键。更新时 `null` 清除、键缺省不动。手工写入的非法值（非列表、空白字符串或非字符串元素）按笔记路径和字段在 `problems` 中报告，不改写原值；其余字段有效的任务仍参与列表、父子关系、今日、未按标签筛选的回顾与提醒。缺键、`null` 或手写非法值在响应中均为 `tags: null`，不匹配标签、不计入标签分布。经 API 显式传入非法值则拒绝请求且不写入。
- 重复 ID、无效字段、缺失父任务和循环作为问题（`problems`）报告，不改写笔记；编辑时未知 frontmatter 与手写正文保留。
- 当前文件始终权威：手工修改、撤销或删除笔记，在下一次查询、扫描或操作中生效。

入口（都写同一份 Markdown；每次独立请求或一轮对话对应一个快照，可整体撤销）：

- MCP 工具：`tasks_list_tasks`、`tasks_today`（今日到期与已逾期，只读、不调模型、不写入）、`tasks_create_task`、`tasks_update_task`、`tasks_plan_tasks`（按目标一次预算内模型调用生成一组待办）、`tasks_split_task`（把一个父任务拆成子任务）。外部宿主与自带 agent 共用同一组工具。
- 插件 HTTP：`GET /v1/plugins/tasks/tasks` 列表、`POST` 创建、`PATCH` 编辑；创建 body 省略 `tags` 时不落 frontmatter 键，显式 `null` 写入 null；编辑 body 键缺省不变、`null` 清除。列表写入去重保序。
- Obsidian 任务视图：三列看板、拖动改状态、创建表单、编辑表单（标题/截止时间/父任务/标签/描述）、打开笔记，卡片显示父任务标记与标签徽章；看板与工作台回顾各自带独立过滤器（标签 chips + 关键词搜索，互不影响，关键词为大小写不敏感子串匹配）；完成清单按周收敛——done 列只显示本周（ISO 周）完成，更早（有完成时间）的完成收敛为指向工作台月/年视图的提示；工作台提供周/月/年完成视图、完成热度与"精力流向·标签分布"面板。
  表单中用逗号分隔普通标签；标签内含逗号、引号或需要保留的首尾空白时，把该标签写成一个 JSON 字符串，例如 `"North, East", Work`。
- 今日上下文：未完成且有截止的任务按「今日到期 / 已逾期」写进 `context.md`，`resume` 时以常驻层剩余预算注入各宿主；随任务操作与每分钟扫描（UTC cron）同步，内容未变不写入。
- 回顾笔记（周报 / 月报 / 年报，手动生成）：`POST /v1/plugins/tasks/reviews`，body 为 `{"period": "week" | "month" | "year"}`，可再带可选 `tags`（字符串列表，任务须全部带有，AND 语义）与 `query`（按大小写折叠后的标题与描述子串）：参数缺省、`null` 或按 Python `str.isspace()` 规则裁剪后为空白时不约束，非法类型拒绝请求；Tasks 视图从现有资源响应读取当前 Python runtime 的大小写折叠与空白规则，与后端导出命中相同任务，不依赖浏览器 Unicode 版本。筛选激活时正文带一行「回顾筛选」口径说明，未筛选不出现。以当刻时钟现算并覆盖写 `<data_dir>/tasks/reviews/<周期>.md`（周报如 `2026-W48.md`，月报如 `2026-11.md`，年报如 `2026.md`），响应返回笔记的 vault 相对路径；周报与月报覆盖刚完整结束的一个 ISO 周 / 日历月（与原自动调度同一口径），年报为当前自然年的全年聚合（本年完成清单 + 当前逾期与现势，可随时重新生成覆盖）。完成清单按任务 `completed_at` 自身 UTC 偏移换算的日历日归期，正文条目是可点击的 `[[任务ID|标题]]` 链接；每次生成恰好一个可整体撤销的快照，重复生成即覆盖旧文件（正文确定性，仅 `generated_at` 更新）。没有 `day` 周期，也不调模型；自动调度已移除，手工放入 `reviews/` 的文件不受影响。
- 提醒：到期的未完成任务在 Obsidian 提醒一次，正文含标题与带偏移的截止时间，可打开笔记位置；按 `任务ID@截止时间` 去重并确认，确认后不再重复；停服期间错过的提醒在重启后合并补发一次，Obsidian 离线时保留为待展示、重连后交付一次。

`plan_tasks` 与 `split_task` 需要聊天模型与 `[budget.agent]` 预算，用量计入与对话共享的预算；未配置模型或预算耗尽时明确报错，不产生虚假成功。手工创建、编辑、查询与提醒不依赖模型。

## collect 插件

除插件 HTTP 外，Collect 也通过共享 MCP 工具提供最小采集入口：`collect_submit(url, title?, template?)` 提交网页文章或 B 站视频，返回 `{"entry": <与 HTTP 相同的公开条目>, "created": boolean}`；重复来源返回原条目且 `created=false`，不会再次处理。`collect_status(id)` 只读回传 `{"entry": {"id", "title", "status", "note_path", "error", "summary"}}`（未定的笔记路径、错误或摘要为 null），未知 id 报工具错误，不触发处理或重试。HTTP 仍返回完整的公开条目。状态以 `entry.status` 为准：仅 `success` 表示采集已完成并关联摘要笔记，`failed` 读取 `entry.error`，`pending`/`processing` 可用 id 继续查询。两工具复用同一条目文件、来源身份与处理管线。

采集条目存为 `<data_dir>/collect/` 下的笔记，每条一个 Markdown 文件，frontmatter 记 `id`、`url`、`title`（非空）、`source`、`status`、`created_at`（带 UTC 偏移），以及 `summary`（一句话摘要）、`note_path`（关联摘要笔记的 vault 相对路径）、`error`（失败原因）——三者未定时为 null——`transcribe_job`（B 站本地转写任务号：转写等待（`pending`）中的条目记当前任务号；任务被消费的条目——转写完成续出摘要的成功条目、或转写失败/重启失败落 `failed` 的条目——保留最后一次使用的任务号作溯源，成功不抹任务号，重启转写把任务号更新为新任务；与转写无关的条目为 null 或无键，存量无键文件照常解析）、`lifecycle`（`active`/`archived`/`discarded`，新建即写；缺键或为 null 视同 `active`，存量无键文件照常解析）、`category`（引用的分类名或 null，见「分类与标签」，存量无键文件照常解析）、`tags`（自由标签的非空字符串列表，新建即写 `[]`，缺键视同 `[]`）与 `template`（本次生成用的笔记模板名，新建即写；缺键或为 null 视同「简要摘要」，存量无键文件照常解析；重试与自动续接沿用条目上记录的模板，见「笔记模板」）——正文为空；所有笔记都按条目解析，解析失败的进 `problems` 报告、不改写。`id` 与文件名为 `c-<建档时身份串 sha256 前 12 位>`，重试不移动条目文件、id 不变（重试学到规范身份后条目改按规范链接建档，见「重试」）；保留文件与文件夹：分类定义 `categories.md`（见「分类与标签」）、旧版调度进度 `scheduler.md`（仅迁移读取）与笔记模板文件夹 `模板/`（见「笔记模板」，整个子树跳过）——都不当条目枚举也不进 `problems`。

- 来源身份：网页文章按规范化链接识别——scheme 与 host 大小写归一、空路径归一为 `/`、去掉页内片段与跟踪参数（`utm_*` 前缀及 `fbclid`、`gclid`、`msclkid`、`igshid`、`mc_cid`、`mc_eid`、`_ga`），其余查询参数保留且与顺序无关；跟踪参数集合只按公认的广告追踪名扩充，不猜测。B 站链接按 `bili:<BV号>:p<N>` 识别：BV 取自链接路径，分 P 取自 `p` 查询参数（只在 `bilibili.com` 域名的链接上生效——短链的查询参数在扩展自身的短链解析里就被丢弃），未指定、非数字或非正数的 `p` 视同第 1 个分 P，跟踪参数与页内片段同样忽略；`p=2` 与无 `p` 是两条来源。拿不到 BV 的 bili 链接（尚未解析的短链）什么都没学到，身份串退化为规范化链接本身，与文章预取失败的规则一致。身份串每次从存量的 `url` 现算，规范化规则的演进自动生效。
- 处理管线（提交即处理）：`POST /entries` 与 `collect_submit` 共用提交管线；不需本地转写的条目在请求内完成。文章：经 `ctx.call_tool("article_fetch")` 从 ark-article 扩展取回正文与元数据。B 站：经 `ctx.call_tool("bili_meta")` 取 BV 号、标题、UP 主、发布时间与分 P 列表（`p` 超出分 P 数按失败处理，条目记在请求的分 P 身份上），再经 `ctx.call_tool("bili_transcript")` 按分 P 取字幕（CC 优先、其次 AI）；没有可用字幕时经 `ctx.call_tool("bili_transcribe_start")` 启动可选本地转写。两者取到文本后同走：按条目上的笔记模板（issue 09，见「笔记模板」）做 `ctx.llm.complete` 一次预算内模型调用，产出 `{"summary", "note", "tags"}`（整份输出校验后才使用，不合格式按失败处理），经 `ctx.call_tool("write")` 把摘要笔记写进 `收件箱/采集/<标题>-<身份串哈希前 12 位>.md`（正文 = 模板填充结果，frontmatter 沿用 summarize 惯例的 `source`/`type`/`author`/`published`/`collected`/`tags`，视频 `type: video`、`published` 取日期部分，`mode="create"` 不覆盖已有文件；文件名带来源身份哈希，标题撞名不会撞文件），条目落定 `success` 并记 `summary`（一句话摘要照旧写条目，卡片/详情可用）与 `note_path`。请求内的写入属于同一次插件操作；转写后的自动续接属于后续调度操作。`processing` 表示条目已被领取，正在处理。
- 转写衔接（异步等待）：`bili_transcribe_start` 启动成功后条目落 `pending`，`error` 位记「本地转写已启动（任务 <job>），完成后自动生成摘要」，任务号同时写进 `transcribe_job`。提交请求不轮询；Collect 服务端用插件调度器每分钟检查待转写条目，停机窗口在启动后合并补跑。任务仍运行时不改条目；转写完成且有文本时，用条目记录的模板续接摘要与笔记写入，无需打开 Obsidian。自动续接与手动重试共用领取保护：开始处理前复核条目状态、任务号和生命周期，已被领取或变更的条目不重复处理。任务失败、无可用文本或服务重启后任务丢失时，条目落 `failed` 并记原因，不自动重开任务，可手动重试。启动转写失败（如未装可选依赖）也落 `failed`，并同时保留字幕失败与启动失败原因。
- 转写状态端点（只读，给前端等待展示用）：`GET /v1/plugins/collect/transcribe-status?id=<条目 id>`（id 走 query 参数——插件路由按字面量路径匹配，query 不参与匹配）。纯读零写入：请求内没有任何 Vault 写入，也不落快照（GET 与重试的零写入返回同规则：无写入即无 commit）。未知 id 与缺失/空白 id 一律 400 `{"error": ...}`；非 `pending` 或没有 `transcribe_job` 的条目返回 `{"id", "job": null}`（非等待条目没有可问的状态）。`pending` 且记有任务号的条目经 `bili_transcribe_status` 查询扩展后返回 `{"id", "job": {"state", "progress"?|null, "failure"?}}`：`running` 带 `progress`（`{stage, fraction}`，fraction 可为 null，原样透传）；`failed` 带 `failure`（扩展自己的原因）；`done` 只回 state——transcript 正文被剥掉，留给服务端续接或手动重试取用，状态端点永远不携带转写正文。扩展重启丢了内存任务（工具报未知任务）时返回 `{"id", "job": {"state": "lost"}}`，不作为 500——lost 是等待的一种状态，前端引导重试重新开始；ark-bili 扩展未启用（无 `bili_transcribe_status` 工具）时同样返回 `job: null`。
- 转写处理中断：Core 持有知识库实例锁后，先把上次未完成操作中内容未变的写入保留为恢复快照。Collect 在 Core 实例锁内、调度与请求开放前，将遗留的 `processing` B 站条目标记为 `failed`，无论任务号是否已写入；保留已有任务号，不自动重试，也不假报成功。若中断前已经生成笔记，笔记原样保留但未关联到条目；失败提示请用户先检查 `收件箱/采集/`，重试前检查预期摘要路径，若已存在则拒绝重新生成，不覆盖已有文件。
- 规范链接复核：文章按 article_fetch 返回的 `canonical_url`（页面未声明时回退提交链接）复核；B 站按 `bili_meta` 返回的 BV 号与解析出的分 P 复核——meta 的规范 BV 就是权威身份，短链提交会落在解析出的 `bili:<BV号>:p<N>` 上。取回成功后的条目一律按规范身份建档：文章 `url` 记规范链接，B 站 `url` 记 `https://www.bilibili.com/video/<BV号>`（分 P 大于 1 时加 `?p=<N>`）、标题用真实标题（提交时的 `title` 只作提取失败时的展示兜底，缺省从链接路径推导）；提取失败（未取回内容）按用户提交链接原样建档。短链接与规范链接重复提交都会在取回后复核到同一条记录，`created: false`，不产生第二篇笔记、不再调模型。
- 重试（在原条目上续跑）：`PATCH /v1/plugins/collect/entries`，body `{"id", "action": "retry"}`，可重试的是 `failed` 与 `pending` 条目；返回本次重试后的条目。重试领取条目后落 `processing`，再在同一个请求操作内复用来源管线：文章重跑 `article_fetch`，B 站重跑 `bili_meta`；生成沿用条目 frontmatter 记录的笔记模板（`template` 键，存量无键条目视同「简要摘要」），不接受换模板。学到规范身份时条目「收养」它——`url`/`title` 改记规范值（与首次提交取回成功后的建档规则一致），条目文件与 `id` 不动，身份去重从规范链接继续生效；规范身份已被另一条条目占有时重试落 `failed` 并说明（不写第二篇笔记）。已有任务号的 B 站条目重试先查 `bili_transcribe_status`：转写完成且有文本则直接续摘要（不再取字幕）；仍在转写则零写入返回（响应带 `transcribing: true`，避免无意义快照）；任务失败、丢失（扩展重启）或无结果时重新 `bili_transcribe_start`，能启动则更新任务号保持 `pending`（`error` 记上次失败与重启说明），不能则落 `failed` 带新原因。重试成功更新原条目并关联恰好一篇摘要笔记（`mode="create"` 防撞）；再次失败保留来源与条目、`error` 覆盖为最新原因。拒绝：`success`（已有笔记，重试只会制造第二篇）、`processing`、已归档/已丢弃（恢复后才能重试）、未知 id——一律 400 且不写入、不留快照。领取时发现条目已被自动续接领取或状态已变化，也返回 400，不另起一轮处理。
- 去重与并发：重复提交返回既有记录，响应带 `created: false`，不创建第二份笔记、不触发采集、不伪报摘要；并发提交的原子性由「身份串即文件名 + Core `write mode="create"` 在写入锁内的存在性检查」保证，写入被拒的一方回读并返回胜者的记录。
- 失败路径：扩展未启用（`article_fetch` / `bili_meta` 等工具不存在）、B 站视频不存在或上游不可达、分 P 超出范围、无可用字幕且本地转写不可用、正文不可提取（登录墙、反爬、非文章页、HTTP 错误）、模型未配置或预算耗尽、模型输出不合格式、摘要笔记写入失败（如目标文件已存在）——条目都保留并记具体失败原因（`error`），不写摘要笔记、不伪造成功摘要；重复提交定位到原失败条目，不重复处理。
- 拒绝路径：非 http(s) 链接、缺失或空白 `url`、空白 `title` 一律 400 `{"error": ...}` 且不写入。拒绝请求不留快照。
- 状态枚举 `pending`/`processing`/`success`/`failed` 与来源枚举 `article`/`bili` 已进 schema；同步处理落 `success` 与 `failed`，B 站本地转写启动成功落 `pending`（见转写衔接），重试把 `failed`/`pending` 条目重新落定到终态或带回 `pending`（见「重试」），`processing` 是请求内从认领到落定之间的瞬态，也是重试的并发闸门。
- 生命周期：`lifecycle` 一键与处理状态正交，值 `active`/`archived`/`discarded`。归档或丢弃把条目移出主列表，但不抹来源、失败原因、摘要与 `note_path`，也不删除条目文件、原始来源或摘要笔记；恢复只把键改回 `active`，不重新采集、不重写笔记。迁移走 `PATCH /v1/plugins/collect/entries`（body `{"id", "action": "archive"|"discard"|"restore"}`；PATCH 形态与 tasks 的「部分修改一条记录」一致——插件路由按字面量路径分发，没有 `/entries/{id}` 模板可挂；`action: "retry"` 走同一路由，分派给重试管线，见「重试」）。未知 id/action 一律 400 `{"error": ...}` 且不写入；目标态已是该状态时是空操作，不写不落快照。`GET /entries` 全量返回各生命周期的条目（每条带 `lifecycle` 字段），视图划分由前端做。重复提交已归档/已丢弃来源（含规范链接复核路径）照常定位原记录并返回 `created: false` 与其当前 `lifecycle`，不自动恢复、不重试、不写第二篇笔记。
- 分类与标签（Collect 局部元数据，不触碰插件数据目录之外的任何笔记）：分类定义集中在保留名文件 `<data_dir>/collect/categories.md`——frontmatter 只有 `categories: [<名>, ...]` 一个列表，顺序即创建顺序（改名保位、删除移除）；文件不存在即没有分类，存在但格式坏则在分类路由上按 400 `{"error": ...}` 报出，不被静默读空。条目用 `category: <名|null>` 按名引用（人可读、grep 可见；不存 id，所以改名即改引用）。四个路由：`GET /categories` 列出；`POST /categories`（body `{"name"}`）创建，重名、空白、超 80 字符、非字符串一律 400；`PATCH /categories`（body `{"from", "to"}`）改名——在同一个请求操作内重写定义文件并把所有引用条目的 `category` 键同步改成新名（恰好一个快照），改到重名或来自不存在的名字一律 400 不写入，改名前后同名是空操作；`DELETE /categories`（body `{"name"}`）删除——同一操作内移除定义并把引用条目的 `category` 置 null（条目、标签、笔记全部保留），不存在的名字 400。`all` 是普通合法分类名，可创建、可指派、可筛选；它与前端的「所有分类」空态是两回事，区分由前端做（见下）。改名/删除与条目元数据编辑共享一把进程内锁，读改写不会互相交错（同一 vault 只有一个 serve 实例，跨进程无竞争）；每次请求仍恰好一个 git 快照，作为撤销边界。
- 条目元数据编辑：`PATCH /v1/plugins/collect/entries`，body `{"id", "action": "set_meta", "category"?: <名|null>, "tags"?: [<非空字符串>, ...]|null}`。三态语义照 tasks 的 `changes` 惯例：键带上值即写入；`category: null` 显式置为未分类；`tags: null` 与键省略都是不改，`tags: []` 清空；`category` 与 `tags` 两键都不带是 400。`tags` 照 tasks `parse_tags` 校验：非空字符串列表、去重保序、原样保留用户的写法。`category` 必须是已存在的分类名（`set_meta` 在与改名/删除同一把锁内校验并写入，并发改名/删除不会留下悬空引用），未知名字 400「没有名为「<名>」的分类，请先创建」。只写请求涉及的键，其他 frontmatter 与正文不动；新值与存量相同时是空操作，不写不落快照；未知 id 400。
- 笔记模板（issue 09，摘要笔记的提示词与骨架都来自用户可编辑的模板文件）：模板存放在保留名文件夹 `<data_dir>/collect/模板/`（Vault 内，Obsidian 文件树可见可改；`list_entries` 按子树跳过，同 `categories.md` 先例），一个 `.md` 文件即一个模板，文件名（去 `.md`）= 模板名（只列顶层；子目录里的文件不是模板）。文件格式：frontmatter（可选 `description`，进入列表展示）+ 正文（提示词引导 + 笔记骨架；正文里的 `{{source}}`/`{{title}}`/`{{author}}`/`{{published}}` 占位符在生成时由后端机械替换为真实值，其余 HTML 注释是给模型的分节填写引导）。预置：文件夹缺失或为空（没有任何 `.md`）时写入两个默认模板——「简要摘要」（历史默认行为的三节结构：一句话摘要/要点/值得追问的问题）与「详细学习笔记」（定位、按内容类型选写法的内容拆解、关键细节与好句子）——幂等：文件夹里已有任何模板文件（含用户改过的预置）就一个都不写、不改名；本次什么都没写的请求不落快照。`GET /v1/plugins/collect/templates` 预置后列出可用模板为 `{"templates": [{"name", "description"}]}`（按名排序；读不了、缺 frontmatter 或正文为空的文件跳过不报——列表只提供真正能用于生成的模板）。`POST /entries` body 增加可选 `template`（非空字符串或省略/null=默认「简要摘要」；空白或非字符串 400），处理时读条目记录的模板文件填进模型调用的 user prompt（system 提示统一说明：按模板与 HTML 注释引导填写，回答 JSON `{"summary", "note", "tags"}`，summary 不超过 50 字，忠于素材），模板在处理时不存在（文件夹非空，被删的预置不会被重建）、损坏或为空 → 条目落 `failed` 带具体原因，不静默回退默认；模型没花（模板先读后调）。文章与 B 站都走同一模板机制（文章素材=正文 markdown，视频素材=字幕）。条目 frontmatter 记 `template`，重试与自动续接沿用，不接受换模板。
- 依赖：文章采集需要 vault 的 `ark.toml` 里 `[core] extensions` 配置 `ark-article`，B 站采集需要配置 `ark-bili`（B 站凭据在其 `.env` / `BILI_SESSDATA` 等，游客可取 CC 字幕、AI 字幕需登录态），改动后重启 serve；本地转写另需 ark-bili 的可选依赖组 `transcribe`，未安装时无字幕视频落 `failed` 并说明。摘要需要聊天模型与 `[budget.agent]` 预算。未配置时提交不报 500，而是落为带原因的失败条目。Collect 后端经 `ctx.call_tool` 直调扩展与 Core 写边界，不经 agent 确认卡片（确认流程只作用于 `/v1` agent 会话的工具调用）。
- 插件 HTTP：`GET /v1/plugins/collect/entries` 列出条目（`entries` 最新在前、同刻按 id，附 `problems`；条目含 `path`（条目笔记自身的 vault 相对路径，前端可直接用于打开与展示）、`summary`/`note_path`/`error`/`transcribe_job`/`lifecycle`/`category`/`tags`/`template`，含归档与丢弃条目），`POST /v1/plugins/collect/entries` 创建并处理或定位（body `{"url", "title"?, "template"?}`，`title` 可空且键总在；`template` 可省略=默认），`PATCH /v1/plugins/collect/entries` 迁移生命周期、重试或编辑分类/标签（body `{"id", "action"}`，返回 `{"entry"}`；重试仍在转写时加 `transcribing: true`），`GET /v1/plugins/collect/transcribe-status` 查询一条转写等待的实时状态（见「转写状态端点」，纯读零写入），`GET /v1/plugins/collect/templates` 列出笔记模板（见「笔记模板」；首次调用可能顺带写入预置，恰好一个快照，之后纯读）。`GET/POST/PATCH/DELETE /v1/plugins/collect/categories` 管理分类定义（见「分类与标签」，响应统一为 `{"categories": [...]}`）。所有路由一律返回 vault 相对路径，前端不反拼数据目录前缀。
- MCP 工具：`collect_submit` 与 `collect_status` 是 Collect 的共享提交/查询入口，外部宿主与自带 agent 共用同一条目、来源身份、去重和处理管线；不另建宿主专属采集路径。
- Obsidian 采集视图按已验收原型排成三区：顶部是提交流（「粘贴链接」大输入框 + 强调色「开始采集」按钮，标题可选输入收为行内小输入，标题旁一个「笔记模板」下拉（issue 09：选项来自 `GET /templates`，默认选中「简要摘要」，模板列表读取失败时保留下拉只有默认项并在问题行提示一次；提交时所选模板名随 POST 的 `template` 键发送，模板不是筛选维度，侧栏与卡片不因此增加复杂度）；链接必填，网页文章与 B 站视频链接都可提交——B 站建议用 bilibili.com 直链并带 `?p=` 指定分 P，短链上的 `?p=` 不生效；Enter 提交，提交期间按钮显示「采集中…」）；主体是侧栏 + 中央列表 + 右侧详情的三栏工作区（容器查询按视图面板的实际宽度断点，Obsidian 面板窄于窗口时同样生效）。侧栏自上而下四组：「采集」视图组——全部条目（即全部 `active`）/ 待处理 / 处理中 / 成功 / 失败 / 已归档 / 已丢弃，一次选择 = lifecycle+status 组合视图（中间四项 = active+对应状态；已归档/已丢弃 = 对应 lifecycle 全状态），每项带按当前条目算出的计数与选中高亮；「分类」组 + 「管理」入口——所有分类（不过滤，值为空串）与各分类（令牌色圆点 + active 条目计数），名为 `all` 的分类是其中一个具体选项，与「所有分类」空态不同；「常用标签」chips——按全部条目的使用频次聚合（前 9 个），可多选、全部命中才算匹配、大小写不敏感；「来源」chips——B 站 / 网页，点选切换、再点还原。中央列表区：视图名大标题 + 「N 条」可见计数 + 副标题；工具行只剩搜索（标题、链接、来源、分类名与标签都可搜）、排序下拉与「列表/卡片」分段切换（`aria-pressed` 标注激活态，卡片模式为默认，两种渲染读同一筛选、排序与选中状态，切换不改任何筛选值，选中高亮类名 `.ark-collect-card-selected` 两模式一致）；其下的状态 tabs 是全部 / 待处理 / 处理中 / 成功 / 失败——与侧栏状态视图互为镜像（任一侧操作，两侧高亮同步），并在当前 lifecycle 内细分状态（已归档/已丢弃视图内同样可用）；窄容器（面板宽 ≤900px）时侧栏整体隐藏，视图切换由 tabs 承接（已归档/已丢弃两项此时并入 tab 行）。页面挂载期间用一个 20 秒定时器观察带任务号的 `pending` 和 `processing` 条目。对 `pending` 条目只读查询转写状态；任务结束或状态端点返回 `job: null` 时刷新列表。对 `processing` 条目直接刷新列表。`running` 显示「转写中」，`done` 显示「正在生成摘要」；列表与筛选按服务端的实际条目状态更新。前端不自动发重试请求；视图卸载停止轮询，不影响服务端处理。列表行按原型排布：来源徽标（哔哩/WEB）+ 标题 + 「host · 采集时间」meta 行 + 分类 chip + 标签 chips + 状态（彩色圆点 + 文案）+ 行尾操作；卡片模式为自动换列的卡片网格（头部来源徽标 + 标题 + 时间，正文摘要/等待/失败原因，底部分类/标签 chips 与状态点，操作按钮右下）。失败与等待的 `active` 条目在行、卡片与详情都带「重试」，已归档/已丢弃条目不带（后端拒绝其重试，恢复是明确的回程）；行与卡片都可 Tab 到达并以 Enter/Space 选择，行内按钮点击不改变选中；`active` 行/卡片附「归档」，已归档/已丢弃附「恢复」。详情面板按原型分区：头部（来源 · 采集时间，右侧操作位——归档/丢弃或恢复、失败与等待条目的「重试」、窄布局的「关闭详情」）→ 来源行 → 大标题 → 原文链接 → 状态 meta（状态 · 来源，非 active 带生命周期徽标）→ 摘要笔记区（成功条目的一句话摘要 + 「打开笔记」（`ctx.openNote(note_path)`，笔记缺失时如实说明）+ 笔记路径小字；失败条目改为着色失败盒显示具体原因，无摘要、无笔记按钮；`pending` 条目着色等待盒显示服务给出的等待信息，同样无摘要、无笔记按钮；转写等待条目的等待盒由轮询结果驱动——`running` 显示「转写中：<stage>」（fraction 非 null 时附百分比，如「转写中：下载音频 42%」），`done` 显示「转写已完成，等待服务生成摘要」，`failed` 显示「转写失败：<failure>，可重试」，`lost` 显示「转写任务已丢失（服务重启过），点「重试」重新开始」，首次轮询响应前显示服务原等待文案；手动「重试」始终保留（见「重试」），盒内文案引导）→ 「整理」区：分类下拉（「未分类」为空态值）与标签编辑（既有标签逐个带移除按钮，「添加标签」输入 + 添加按钮，Enter 等价）——每次编辑只发送被改的键（`{id, action: "set_meta", category|tags}`），分类与标签保存失败时下拉/标签回弹为服务存量值并在问题行显示「分类保存失败/标签保存失败：<原因>」，不先展示虚假的已保存状态。分类管理是侧栏「分类」组标题旁「管理」展开的内嵌面板（无浮层）：逐项「改名」（行内编辑，预填原名，Enter 或「保存」提交）与「删除」，底部输入加「新建分类」；改名成功后当前分类筛选跟随新名、条目引用由服务端同步改写；删除成功后其下条目变为未分类，指向被删分类的筛选回到「所有分类」，提示写明「已删除分类「<名>」，其下条目已变为未分类」。归档/丢弃/恢复失败时保留原状态并在问题行显示「归档失败/丢弃失败/恢复失败：<原因>」。窄容器（面板宽 ≤640px）时列表与详情收为单列：详情变为可关闭的详情层——用户点按或键盘选择条目时打开，焦点移入详情区（`tabindex="-1"`，Tab 首个控件是「关闭详情」），「关闭详情」按钮或 Escape 关闭后焦点回到原选中条目所在行并滚回视野；程序性选中（初始加载、重复提交定位、筛选回退）不打开层，层开着时可见集清空则随选中一起关闭；详情层是视图内普通文档流区域（不用 `position:fixed`，不挂 body）；列表行在窄宽度按原型移动端形态重排（meta 分组换行，不散排）。重复提交显示「已存在相同来源的采集条目，已定位到原记录（<状态>）」，命中已归档/已丢弃条目时自动切换到对应视图并选中（提示含「已切换到<视图>」「未恢复」），不自动恢复（清除遮挡筛选时分类与标签筛选一并清除）；提交失败保留输入并显示服务返回的原因；读取失败给出可读原因（分类定义读取失败单独提示、不阻塞条目展示）——已有条目时保留已显示的条目，首次读取未成功时列表区以明确的错误态替换加载占位（不把错误渲染成空库），空列表有明确空态（各视图的空态文案区分「库里没有条目」「该视图没有条目」「该状态视图没有条目」与「无匹配」，空库文案写明网页文章与 B 站视频链接都可开始）；空态不渲染可见盒（关闭的管理面板与空问题容器都不占位）。

## gardener 插件

知识园丁把一批指定的碎片笔记整理成成熟笔记，并把整理报告交回页面。它没有模型可见的专用工具，也不写自己的数据目录：一次整理就是一个后台异步作业（见下节），写入由作业内的模型经 Core 的 `write` / `patch` 完成，整次整理合为一个可撤销快照。

- 页面入口：启用后在 Obsidian 工作台出现「知识园丁」页（`plugin:gardener/workbench`）。表单提供三种材料入口——目录、标签、手动多选笔记——加一个可选的「并入已有笔记」目标，一个「开始整理」按钮；再加一个「主题 / 任务 / 问题」输入框与一个「全库规划」按钮，两者都提交 `plan` 作业。作业列表（排队中 / 运行中 / 已完成 / 失败 / 已中断）与选中作业的报告在下方，规划作业的簇列表在「主题规划」区：每簇显示名称、一句话说明与可勾选的候选笔记（可取消、可补路径），带「确认」（提交一个 `synthesize`）与「丢弃」；确认或丢弃后该簇从列表消失，所以确认多簇即多次确认、多个作业。点报告里的笔记路径或来源路径用 `ctx.openNote` 在 Obsidian 中打开。页面只在还有排队中 / 运行中的作业时轮询，视图卸载即停。报告合格时，删除建议区每条显示来源路径、吸收它的成熟笔记、理由和一个勾选框，底部是「执行删除」（未勾选时禁用）；执行后每条的勾选框换成结果（`已删除` / `未选`），执行按钮不再出现——已决定的建议是事实，不再是一次选择，所以重复点执行无从发生。报告不合格时该区**根本不渲染**：显示模型原文与「报告格式无效，删除建议不可执行」，没有任何勾选框——无效分支构造自己的子树并直接返回，不与合格分支共用能发出勾选框的渲染路径，这条安全属性因此是结构性的、不是巧合。`plan` 不合格时同理：显示原文与「规划格式无效，没有可确认的主题簇」，**没有任何确认按钮或勾选框**。
- 设置项：`folder`（字符串，默认 `整理/`），即新建成熟笔记写入的文件夹。保存写进本插件数据目录的 `settings.md` frontmatter，可手改、可撤销；读取时统一规整为「去空白 + 恰好一个结尾 `/`」，所以写 `整理` 与 `整理/` 是同一个文件夹。改值后**新提交的作业**的指令与写入目标都用新值——文件夹在提交时快照进作业 `input`，已开始的作业不会被改到。
- 作业种类：`synthesize`（把一批来源整理成成熟笔记）与 `plan`（只读元数据，规划主题簇）。`synthesize` 的输入是 `{prompt, entry, folder, material, target, sources}`——`sources` 是 `[{path, content_hash}]` 的提交时快照，`folder` 与 `target` 也一起快照，所以改设置或改目标笔记都不会反过来改到已经排队的作业；`entry`（`folder`/`tag`/`paths`）与 `material` 只用来说明这次材料是从哪个入口来的。`plan` 的输入是 `{prompt, scope, text, candidates}`：`scope` 为 `vault` 时 `text` 为 `null`，`candidates` 是提交时 `query_notes` 读到的可见笔记路径快照（上限 300 篇），解析时按它再过滤一次。`ctx.jobs` 按提交方定义的 `kind` 原样接受，不需要宿主改动。
- 作业状态：记录只有 `queued` / `running` / `succeeded` / `failed` / `interrupted` 五个状态，前两个非终态、后三个终态；同时最多 2 个 `running`，其余按提交顺序排队。页面按这几个状态显示，只有 `failed` / `interrupted` 可重跑；`succeeded` 的作业即使报告不合格也不可重跑（它已经写过了，重跑会写第二遍），要再整理就提交新作业。
- 规划（`plan`）：作业只读元数据——标题、目录、标签与标题大纲。工具表由 `ctx.jobs.submit(..., allow_tools=...)` **限定为** Core 的 `query_notes` 与 `outline` 两个工具，加 Agent 自己的本地工具 `ark_plan`；其余一切（`read`、`search`、`recall`、全部写工具、两个挂载工具 `ark_enable_toolset` / `ark_load_skill`、批注组）都不在模型能看到或能调用的集合里。这里是 **allowlist 而不是排除法**：排除法只能减掉它知道的名字，而工具组是挂载的单位——批注组声明了 `keywords: ("批注", "改稿", "revise")`，规划提示词又逐篇带着候选笔记的**标题**，所以一篇名为 `笔记/批注写法整理.md` 的笔记曾让 `ark_annotations_list`（把笔记正文以 `原文：「…」` 引回）与 `ark_annotations_resolve`（一次 vault 写入）出现在规划作业的工具表里；两者都不是 `external_write`，排除法从未点名它们。allowlist 没有这个洞：新工具、新组、命中的关键词都不能把三个名字的表撑大。过滤发生在宿主构建工具表的地方，不靠提示词。候选笔记在提交时由 `query_notes` 一次读出并快照进作业 `input.candidates`（上限 300 篇），提示词只携带这些行（路径、标题、目录、标签），不含任何正文。
- 规划结果约定：最终回答末尾附一个 ``` ```gardener-plan ``` 围栏代码块，内容是 `{"clusters": [{"name", "description", "notes"}]}`。顶层恰好一个键 `clusters`，其值是非空数组；每簇恰好三个字段——`name`（能自己说清内容的短标题）、`description`（一句话说明这一簇在讲什么）、`notes`（候选笔记路径的非空数组，只能来自作业指令给出的候选清单）。宿主只解析**最后一个**这样的代码块；缺失、JSON 坏、键或字段不对、或过滤后一簇不剩，都算不合格：作业仍记 `succeeded`，记录的 `result` 保持 `null`，页面显示模型原文并注明「规划格式无效，没有可确认的主题簇」，**不出现任何确认按钮或勾选框**。全库规划最多 12 簇；主题入口只保留第一簇（`plan` 的一种，产出一个簇）。
- 规划过滤：解析时再过滤一次——每个候选路径必须落在作业提交时快照的可见笔记集合里，`[core] ai_exclude` 前缀下的笔记与 frontmatter `ark_ai: false` 的笔记不会出现在任何候选清单或主题簇里；一簇里被过滤空的簇整簇丢弃。
- 确认与提交：`POST /v1/plugins/gardener/confirm`，body 为 `{"cluster": "<簇名>", "text"?: "<原主题文本>", "paths": ["<笔记路径>", ...]}`。`paths` 是用户在簇内勾选、增补、取消之后的最终清单（必须非空；路径不在库内或被 AI 排除时 400 且不落作业记录），每个路径经 `outline` 取内容哈希后写进新作业的 `input.sources`；提示词在 `/gardener` 行之后带上簇名与原主题，其余规则与整理相同。**每个确认的簇各自提交一个 `synthesize` 作业**（各自的操作、快照与报告），确认多个簇就是多个独立作业。
- 流程与写法由 `skills/gardener/SKILL.md` 规定，作业启动时经提示词首行的 `/gardener` 强制装载（服务端在第一次模型调用前把正文放进系统区，不依赖模型主动 `ark_load_skill`）。Skill 的硬性要求：成熟笔记不设固定模板，形式由材料决定；每篇末尾逐条列出来源清单；关键结论标注 `[[笔记名#小标题]]`（来源没有小标题时写 `[[笔记名]]`）；问题型任务建议「实证结论 / 多源矛盾 / 资料空白」三段；新建写进设置的文件夹；并入已有笔记用 `patch` 并带 `expected_hash`（内容哈希）；**不改动来源笔记**；删除建议只针对已被某篇成熟笔记完整吸收、没有独有信息的来源，每条写明吸收它的成熟笔记与理由，不按主观「价值低」建议删除。
- 报告格式约定：最终回答末尾附一个 ``` ```gardener-report ``` 围栏代码块，内容是 JSON `{"created": [...], "modified": [...], "deletions": [...]}`。`created` / `modified` 每项是 `{"path", "sources"}`（`path` 为 vault 相对路径，`sources` 为该篇用的来源路径数组）；`deletions` 每项是 `{"path", "absorbed_by", "reason"}`。三个键都必须在、值都是数组，其余键一律不合格。宿主只解析**最后一个**这样的代码块；缺失、JSON 坏、缺数组或数组里元素字段不对，都算不合格：作业仍记 `succeeded`，记录的 `result` 保持 `null`，页面显示模型的原文并注明「报告格式无效，删除建议不可执行」，不出现任何删除选项——宿主不凭正文猜报告。
- 报告校验丢弃不可删的建议（issue 05）：解析合格后逐条核对每个删除建议，指向**不存在**的笔记、`[core] readonly` 前缀下（默认 `raw/`）的笔记、或**被 AI 排除**的笔记（`[core] ai_exclude` 前缀，或 frontmatter `ark_ai: false`）一律**静默丢弃**，其余建议原样保留、`created` / `modified` 不受影响。校验在结束回调里做（写入记录的 `result` 之前），`report` 为已过滤结果，所以页面看到的每条建议都是库当时允许删的；读取路径若退化为从 `result_text` 现算，也走同一个过滤函数。
- 执行删除（issue 05）：`POST /v1/plugins/gardener/delete`，body 为 `{"job": "<作业 id>", "selected": ["笔记/甲.md", ...]}`——作业 id 走 body 而不是 query，因为所选路径是列表、长度取决于模型建议了几条。服务端要求作业已 `succeeded` 且 `result` 非空（否则 400 且错误文本恰为「报告格式无效，删除建议不可执行」），把 `selected` 与记录里的建议求交（不属于该作业建议的路径 400 拒绝，这条路由不是无限制删除），然后经 `ctx.call_tool("delete", {"paths": [{"path", "replacement": absorbed_by}, ...]})` **一次调用**执行：整次删除与全部入链改写合为一个快照，指向被删来源的链接改指向该条建议的 `absorbed_by`，一次 `undo` 全部还原，提交信息在历史页可见。未勾选的建议记 `未选`、不传给工具。
- 执行结果与幂等（issue 05）：一次执行的逐条结果（`已删除` / `未选`）持久记在插件数据目录的 `deletions/<作业 id>.md`（frontmatter 的 `results` 列表 + 正文里工具自己的摘要），因为 `ctx.jobs` 只是读客户端 + 提交/重跑，插件不能改写作业记录。作业视图的 `execution` 字段就是它（`null` 表示还没执行过），`report.deletions[*].outcome` 在同一次执行后带上相同结论。**重复点执行不会再次删除**：已有执行记录时该路由只回答问题、不再调 `delete`，返回 `executed: false` 与同一份结果。
- 作业过滤：提交时经 `ctx.jobs.submit("synthesize", input, exclude_tools=("delete",))` 排除 `delete`，并且作业本身不挂载任何 `external_write` 工具。因此作业内的模型**永远拿不到** `delete`，即使它凭名字发起调用也会被拒绝、不执行；删除只在「用户勾选后」路径里、经 `ctx.call_tool("delete", …)` 由插件执行。
- 结束回调：报告解析用 `ctx.jobs.on_finish(...)` 的**持久**注册，不是提交时的 `on_finish` 参数。提交时的回调只活在提交它的那个进程里，服务重启把作业变成 `interrupted` 时它就没了；持久注册在每次启动时重新登记，宿主会补投上一个进程欠下的终态作业（ADR 0007），所以被重启打断的那次整理，报告照样会在下次启动时解析进记录的 `result`。
- 来源只读：所有来源笔记在整理后字节不变。Skill 明令禁止改动来源，宿主侧也没有为它们提供任何写路径；测试逐字节比对整理前后的文件。
- 插件 HTTP（`GET/POST`，沿用既有 Bearer 与 Host/Origin 校验）：`POST /v1/plugins/gardener/jobs` 提交一次整理，body 为 `{"entry": "folder"|"tag"|"paths", "folder"?, "tag"?, "paths"?, "target"?}`——`entry` 决定用哪个字段，缺来源、路径不存在、目标笔记不存在、标签/目录查不到任何笔记都是 400 `{"error": ...}` 且**不落作业记录**（空材料不该先花掉一次模型调用）。成功返回 `{"id", "entry", "folder", "source_count", "sources", "target"}`。`POST /v1/plugins/gardener/plan` 提交一次规划，body 为 `{"scope": "vault"}` 或 `{"scope": "topic", "text": "<主题 / 任务 / 问题>"}`（`scope` 缺省即 `vault`），返回 `{"id", "scope", "text", "candidate_count"}`；`scope` 不合法、主题为空白、库里没有任何可见笔记都是 400 且不落作业记录。`POST /v1/plugins/gardener/confirm` 把一个簇变成一个整理作业（见上）。`GET /v1/plugins/gardener/jobs` 列出本插件的作业（最新在前）与当前 `folder`；`GET /v1/plugins/gardener/job?id=<作业 id>` 单条（走 query 参数，因为插件路由按字面量路径匹配）。每条作业含 `id`、`kind`、`status`、`entry`、`folder`、`material`、`target`、`sources`、`source_count`、`report`、`report_is_valid`、`execution`、`result_text`、`error`、`commit`、`usage`、三个时间戳；`plan` 作业另有 `scope`、`text`、`clusters`、`plan_is_valid`、`candidate_count`、`cluster_count`，且 `report` 恒为 null、`execution` 恒为 null。`report` / `clusters` 在回调已写入时取 `result`，否则由 `result_text` 现算（同一个纯函数，所以轮询落在哪一刻都不会把一份好报告读成「格式无效」），两条路径都经过「丢弃不可删建议」的过滤；`execution` 是已记录的执行结果（`null` 表示还没执行过）。`POST /v1/plugins/gardener/delete` 执行勾选的删除建议（见上）。`GET /v1/plugins/gardener/notes` 列出库内笔记 `{path, title}` 供手动多选——只读、走索引，被 AI 排除的笔记天然不出现。所有路由返回 vault 相对路径，前端不反拼数据目录前缀。
- 依赖：需要聊天模型与 `[budget.agent]` 预算；作业默认用 `deep` 档，未配置时按既有回退规则用对话模型。
- 通知：作业进入 `succeeded` / `failed` / `interrupted` 时经 `ctx.notify` 投递到 Obsidian，记录恰好是 `{id, body, path}` 三个字段。`id` 是 `<作业 id>:<终态>`——每个终态的通知身份唯一，所以「同一作业同一终态只弹一次」由通道自身的 pending/confirmed 状态保证，插件不再维护第二份去重。`body` 说明是哪次整理（材料入口）与结果如何；失败与中断的正文带上记录里的 `error` 原文，所以预算用尽读作「预算用尽」。`path` 是 `ark://plugin/gardener/workbench?job=<作业 id>`：通知的位置若只是笔记路径，接收端只能用 `workspace.openLinkText` 打开**笔记**，打不开插件页面，所以这个 scheme 是接收端合同的一部分（见下条）。投递轮由 `* * * * *` 的定时任务驱动（`catch_up=True`），不是挂在插件 HTTP 请求上：作业在提交它的那个请求结束很久之后才完成，人可能根本不在页面旁，而 Obsidian 壳每 15 秒轮询一次通道；停机窗口由 `catch_up` 合并成一次补投，重启变 `interrupted` 的作业就是这样被报出来的。**先**在 `setup` 里跑一次投递轮，顺带注册接收协议 `GET/POST /v1/plugins/gardener/notifications`。
- 通知的位置路由（shell 合同）：`ark://plugin/<插件名>/<视图 id>?<key>=<value>` 表示「打开这个插件视图并定位到 `key`」。Obsidian 壳在 `notifications.ts` 的 `viewTargetOf` 里解析这个 scheme，`PluginViews` 把它交给 `ArkMainView.revealPluginView`：先 `switchTab` 到该视图（挂载即开始取数），再调视图可选的 `reveal(payload)`。园丁视图据此选中 `job` 指的那条作业并渲染它的报告。`notificationElement` 的第三个参数 `openView` 是**可选**的，两参调用保持既有行为（仍走 `openNote`），所以 tasks 的提醒不受影响。插件已停用或视图 id 不在当前目录里时，壳弹出提示而不是静默失败；视图没有 `reveal` 则照常打开该页面、落在它的默认状态（没有可定位的东西不是错误）。
- 作业列表：每一行显示状态（含 `failed` / `interrupted`）、材料入口与创建时间、**该作业的模型用量**（`usage` 的 `输入 入 / 输出 出`，两者都为零时不显示）；失败与中断的行另显示失败原因原文。`interrupted` / `failed` 的行有「重跑」按钮：`POST /v1/plugins/gardener/jobs/<作业 id>/rerun` 返回 `{"id"}`，页面重新读取列表并选中新作业。三种拒绝都是 400 `{"error"}`，页面翻译成中文提示：`unknown job`（找不到这个作业）、`already succeeded`（已经成功，没有可重跑的）、`still running`（还没结束）。

## 插件设置

插件在代码中声明设置项（类型限 string/number/boolean，含默认值与说明），宿主自动提供 `GET/PUT /v1/plugins/<name>/settings`；Obsidian 设置页按声明生成输入块。保存写入本插件数据目录的 `settings.md` frontmatter，可手改、可撤销；笔记缺失或类型不符时读取默认值。程序不改写 `ark.toml`。tasks 首版未声明任何设置项。

## 开发一个插件

发现位置为仓库 `plugins/<name>/` 和 `~/.ark/plugins/<name>/`。未启用的插件只读声明，不执行代码；重名不会覆盖。声明示例见 `plugins/tasks/ark-plugin.toml`：`name` 必须匹配目录，`version` 为三段版本号，`requires_ark = "0.1"` 指当前草案接口版本，`backend = "backend.py:setup"` 与 `frontend = "view.js"` 可以只声明一项。额外公开文件须列在 `assets` 数组；目录外路径不允许。

可选 `[disclosure]` 段让插件自述其工具组，供自带 Agent 的渐进披露使用（插件名、能力简介与触发词都不需要在 `ark-agent` 源码里登记）：

```toml
[disclosure]
capability = "任务清单、今日到期与逾期"   # 必填，非空字符串：摘要行里的一句话
keywords = ["任务", "待办", "到期", "逾期"]  # 必填，非空字符串列表：首轮出现任一即预挂载
patterns = ["\\bDIG-\\d{4}\\b"]            # 可选，正则字符串列表：首轮命中即预挂载
```

发现阶段即校验字段类型与正则可编译性；任一不合规（缺 `capability`、`keywords` 为空、未知键、非法正则）把该插件标为清单错误，其余插件与服务照常启动。省略 `[disclosure]` 的插件完全向后兼容：它照常出现在摘要里，只是只有通用组名；它的工具仅靠既有 `url` 参数信号预挂载。内置采集扩展（`ark-bili`、`ark-article`）的等价声明在受信注册侧 `ark_core/extensions.py`，不写在扩展清单里。外部 `mcp.json` 服务自报的任何 `_meta`（含 `disclosure`）一律不可信、被完全忽略。

后端入口为 `setup(ctx)`：

- `ctx.vault.paths()/relative/read/write/set_props`：只能读写本插件数据目录内的 Markdown。`paths()` 列出目录内笔记的 vault 相对路径（用于打开与展示）；`read`、`write`、`set_props` 的 `path` 是本插件目录内的相对路径；`write` 与 `set_props` 返回写入笔记的 vault 相对路径（前端展示直接用它，不要反拼数据目录前缀）；`relative()` 把 vault 相对路径转成插件相对路径。写入走 Core 路径守卫，必须在操作作用域内发生（工具、HTTP、调度回调自动具备），来源记为 `plugin:<name>`。
- `ctx.tools(name, callback, *, description, side_effect)`：注册 MCP 工具，自动加插件名前缀，同名冲突报错。`side_effect` 必填，取 `read`、`vault_write` 或 `external_write`：宿主据此决定是否弹确认卡片、能否参与只读并发，没有默认值——插件不声明自己的工具做什么，就不会被当作无害工具放行。
- `ctx.call_tool(name, arguments)`：调用服务注册表中的一个工具——Core 工具或已加载采集扩展的工具（如 `article_fetch`）——在调用方的操作作用域内执行并返回其文本结果；经 Core 写工具的写入并入当前操作快照，与 `ctx.vault` 写入同一规则。工具不存在或工具报错时抛错并携带工具自身的错误文本，不伪造结果。两个稳定错误文本是公开合同，插件代码可以依赖：工具缺失统一报 `unknown tool: <name>`（可按它探测扩展是否启用），Core `read` 读不存在的笔记统一报 `note not found: <path>`（经 `ctx.vault.read` 抛出时携带同一文本）；其余错误文本属工具自身，原样透传、不承诺稳定。
- `ctx.http(path, callback, method="GET")`：注册 `/v1/plugins/<name>/...` 下的路由，路由冲突报错。
- `ctx.schedule(id, expression, callback, timezone="UTC", catch_up=False)`：注册定时任务（`expression` 是 croniter 的 cron 表达式）；`catch_up=True` 时停机窗口在启动后合并补跑一次，进度存于 Git 忽略的 `.ark/schedules/<插件>.json`，每次成功运行后持久化，不产生笔记或 Git 快照；旧版 `scheduler.md` 只在首次迁移时读取且不再更新；优雅退出不收束有过失败运行的注册（失败窗口的游标不动），丢失的窗口在重启后合并补跑一次（幂等）。
- `await ctx.startup(callback, summary=...)`：供异步 `setup` 在注册调度任务前执行启动写入，回调在一个 `plugin:<name>` 操作内运行；`summary` 用于快照说明，无写入不提交。
- `ctx.context(content)`：发布 `context.md` 供 `resume` 注入常驻层剩余预算；内容未变不写入。
- `ctx.notify(current)`：运行一次投递轮，把回调当前断言的记录合并进 `notifications.md`（pending/confirmed）；首次调用自动注册 GET/POST 接收协议。记录恰好是 `id`、`body`、`path` 三个字段，`path` 可以是笔记的 vault 相对路径或 `null`，也可以是 `ark://plugin/<插件名>/<视图 id>?<key>=<value>`——后者让 Obsidian 壳打开该插件页面并定位到 `key`（见「gardener 插件」一节的通知路由）。
- `ctx.settings({...})`：声明设置项并获得 settings 路由。
- `ctx.llm.complete(system, prompt)`：一次预算内的非流式模型补全（共享对话模型配置与 `[budget.agent]`）。返回文本已经统一 think 净化：推理模型输出里的 `<think>` 思考块不会出现在插件拿到的结果里。
- `ctx.jobs`：提交与查询后台异步作业（ADR 0007），见下节。
- `ctx.clock()`：宿主当前时刻（调度与到期判定统一取它）。

前端视图（`view.js`）不能 import 任何东西：它按原样以 Blob URL 加载，样式靠自己注入 `<style>`。所有 `--ark-*` 设计 token（`--ark-space-*`、`--ark-text-*`、`--ark-radius*`、`--ark-motion`）由 Obsidian 壳的 `styles.css` 在页面根上定义，插件视图只负责消费——不要在视图里写死色值、字号或间距，也不要指望没有壳的时候它们还在（`packages/ark-ui/src/tokens.css` 只定义颜色）。

每次注册返回清理函数，加载失败与退出时按反序撤回。Vault 内容通过 Core MCP 读写；宿主只有一个实例，服务于 HTTP 与 Agent。

## 后台异步作业（`ctx.jobs`）

一次作业是一次脱离前台连接的 Agent 运行：提交立刻返回作业 id，随后由宿主持有的后台 worker 在服务进程内驱动现有扁平回环跑完（同时最多 2 个，其余排队）。它有**自己的** Agent 与**自己的**会话，不复用前台对话，也不受"面板关掉/请求断开"影响——前台对话那一轮仍然断开即收尾，作业不受此限。作业引擎在宿主 `ark-agent` 里，是通用能力；知识园丁只是它的一个使用者。

```python
job_id = ctx.jobs.submit(kind, input, exclude_tools=("delete",), on_finish=callback)
job_id = ctx.jobs.submit(kind, input, allow_tools=("query_notes", "outline", "ark_plan"))
record = ctx.jobs.get(job_id)   # 另一个插件的作业 id 抛 ValueError("unknown job: <id>")
mine = ctx.jobs.list()          # 只含本插件提交的作业，最新在前
```

- `submit(kind, input, *, exclude_tools=(), allow_tools=None, on_finish=None)` → 作业 id（`str`）。`kind` 是非空字符串，由插件自己定义语义（园丁用 `plan` / `synthesize`）；`input` 是任意可 JSON 序列化的对象，原样存进作业记录，其中 `input.prompt` 必填且非空——它就是作业内模型读到的指令。提交方名字由宿主打上，插件不传也传不了。作业在提交后立即以 `queued` 持久化，`submit` 在任何模型调用发生之前返回。
- `get(job_id)` → 作业记录（`dict`）。不存在的 id 或**另一个插件**的 id 一律抛 `ValueError("unknown job: <id>")`：插件只能看到自己的作业，报"不存在"而不报"无权限"，不泄露 id 是否存在。
- `list()` → 本插件作业记录的列表，最新在前。
- `rerun(job_id)` → 新作业 id（`str`）。只接受 `failed` 或 `interrupted` 的作业：以**相同 `input`**、**相同 `exclude_tools`** 与**相同 `allow_tools`** 提交一个新作业（新 id、新会话、新操作作用域），原作业记录一个字节都不改。`succeeded` 的作业没有可重跑的（它的写入已经是一个提交好的快照），`queued` / `running` 的还是别人正在跑的——三种情况都抛 `ValueError` 并说明原因。
- `on_finish(callback)` → `None`。注册本插件的**持久**结束回调（覆盖上一次注册），每个终态作业调用**恰好一次**。在 `setup` 里注册，或用 `await ctx.startup(...)`：回调本身过不了进程边界，所以重启后靠重新注册 + 宿主重放此前欠下的投递来兑现——`interrupted` 作业的回调就是这样在**下一个进程**里被调用一次。回调用 JobRecord 覆盖掉的注册是无法恢复的，因此注册要放在每次启动都会执行的位置。
- `exclude_tools`（**denylist**）：本次作业额外排除的工具名。写模型看到的全名（`mcp__ark-core__delete`）或裸名（`delete`）都可以，裸名对任何前缀生效。
- `allow_tools`（**allowlist**）：本次作业**只**允许这些工具名，其余一律不出现、也不能调用（裸名/全名规则同上）。`None`（默认）表示不设 allowlist，**空元组表示一个都不允许**。两者的区别不是风格：排除法只能减掉它知道的名字，而一个*工具组*是渐进披露挂载的单位——关键词或 Skill 可以挂上一个 denylist 从未点名的组，组里的工具就绕过了排除。要保证"这次运行只能碰这些工具"，用 allowlist：新加的 Core 工具、Skill 声明的组、命中的关键词都无法把它撑大。它只会**收窄**：`external_write` 规则无条件先行，把某个外部写工具写进 `allow_tools` 也不会放行。两个同时给时取交集。
- 提交时的 `on_finish`：本次作业专属的回调，收到终态的作业记录（`dict`）。回调返回 JSON 对象时，它被写进记录的 `result` 结构化槽；回调抛异常只记日志，不把已完成的作业改成失败。**它只活在本进程里**，所以跨重启的可靠性来自 `ctx.jobs.on_finish`；两者都注册时，提交时的那个优先。

**并发与排队**：同一时刻最多 2 个作业 `running`（常量 `MAX_RUNNING`，ADR 0007），其余保持 `queued`，按提交顺序取空位——提交顺序由宿主的 FIFO 队列保证，不是事件循环的调度顺序。

**重启**：服务启动时，之前遗留的 `queued` / `running` 记录一律改为 `interrupted`（终态，`error` 写明"服务重启，作业被中断"）。这些作业已写入的内容由 Core 的既有恢复规则（`recover_incomplete_operations`）收束成一个 `Incomplete turn from last session` 快照，恢复在标记之前执行，所以记录说"被中断"时工作区已经是干净的，不会留下未提交改动。

**预算用尽**：每日预算已用完时作业以 `failed` 结束，`error` 以"预算用尽"开头并附上追踪器自己的计量（如 `Daily token limit reached (500/4000)`）。这个措辞只属于作业记录，前台对话的 `ark.error` 文案保持不变。

**工具面**：作业的工具表里没有任何 `external_write` 工具（不会出现无人值守又无人确认的外部写），也一定没有 `exclude_tools` 里的工具；给了 `allow_tools` 时，表里**只有**它点名的工具。过滤发生在宿主构建工具表的地方，不靠提示词约束：模型拿到的 `tools` 数组里就没有这些 schema，即使模型凭名字发起调用也会被拒绝、不会执行。同一个过滤也管组挂载：一个组里每个工具都被拒绝时，该组不会被挂载（「已激活工具组」会把它当成不存在的组），所以 Skill 声明的组、关键词预挂载、`ark_enable_toolset` 都撑不大一张 allowlist。工具分类沿用 `ark_core.contract` 的 `read` / `vault_write` / `external_write`，外部 `mcp.json` 服务自报的元数据一律视为 `external_write`。

**运行参数**：单个作业最多 60 步（前台默认 20 步）；档位默认 `deep`，未配置 `[model] deep` 时按现有回退规则用对话模型；用量计入现有的每日预算 `[budget.agent] daily_tokens`，作业的会话用量记在 `job-<id>` 这个独立预算域里，不占前台会话的额度。

**写入**：整个作业在一个操作作用域内运行，可以新建和修改库内笔记；一次作业的全部写入合为**一个**可撤销快照，Git 提交来源是 `ark(plugin:<插件名>)`，一次 `undo` 全部还原。作业中途崩溃或被取消时，已写入的内容仍会被收束成快照（可撤销，不回滚）。

**作业记录**：存于知识库的 `.ark/jobs/<id>.json`，原子替换写入；`.ark/` 不进 Git、不进库内容，`search` / `query_notes` 也检索不到它。字段恰好这些：

| 字段 | 含义 |
| --- | --- |
| `id` | 作业 id |
| `plugin` | 提交它的插件 |
| `kind` | 作业种类，提交方定义 |
| `input` | 提交时的输入对象，原样 |
| `exclude_tools` | 提交时排除的工具名，原样保存（重跑据此还原同一份工具表） |
| `allow_tools` | 提交时的 allowlist，`null` 表示没设（与空数组「一个都不允许」不同）；重跑据此还原同一份工具表 |
| `status` | `queued` → `running` → `succeeded` \| `failed` \| `interrupted` |
| `created_at` | 提交时刻 |
| `started_at` | 开始运行的时刻，未开始为 `null` |
| `ended_at` | 结束的时刻，未结束为 `null` |
| `result_text` | 模型最后的回答正文 |
| `result` | 结构化结果槽，默认 `null`，由结束回调回写 |
| `error` | 失败原因，成功为 `null` |
| `commit` | 本次作业写入合成的那一个 Git 快照，无写入为 `null` |
| `usage` | 本次作业的模型用量 `{"input": n, "output": n}` |
| `session_id` | 作业自己的会话 id（`job-<id>`） |

状态只按 `queued → running → succeeded | failed | interrupted` 前进，终态（后三者）不再变化。记录是只读事实：HTTP 侧只有 `GET /v1/jobs`（列出）与 `GET /v1/jobs/<id>`（单条），沿用与插件接口相同的 Bearer 与 Host/Origin 校验；提交与重跑是插件的动作，不注册到外部 `/mcp`，也不新增任何模型可见工具。

**重跑的 HTTP 入口**：重跑是插件自己的状态变更动作，所以它挂在插件路径下（ADR 0007 让 `/v1/jobs` 保持只读）：

```
POST /v1/plugins/<插件名>/jobs/<作业 id>/rerun   →  200 {"id": "<新作业 id>"}
                                                 →  400 {"error": "<拒绝原因>"}
```

这是宿主统一提供的路由（不是 `ctx.http`——插件路由是字面量路径，带不了 `<id>`），鉴权与其它插件接口相同；`<插件名>` 必须是已启用的插件，且作业必须属于它：别人的 id 报 `unknown job: <id>`，`succeeded` 与未结束的作业各自说明原因。返回的是新作业 id，原记录不变。

前端是独立 ES module，导出 `setup(ctx)`。`ctx.registerView({id,label,icon,mount,reveal?})` 返回撤回函数，`mount(container)` 可返回视图清理函数；可选的 `reveal(target)` 由壳在切到本视图后调用（`target` 是 `ark://plugin/...` 位置里的查询参数对象），用来定位到通知指的东西，没有可定位的东西就不实现它。`ctx.request(path)` 访问自己的已鉴权接口，`ctx.openNote(path)` 打开笔记。后端与前端加载失败均撤回该次注册。插件清单、接口与声明资产使用同一 Bearer、Host/Origin 校验，不公开后端源码。
