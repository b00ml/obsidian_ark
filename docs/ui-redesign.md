# Ark 面板 UI/UX 改版与会话管理设计

状态：设计稿，待评审（2026-11-16）
范围：`packages/ark-obsidian` 的界面，加上为界面服务的最小后端改动（SSE 字段、会话存储与 API）
不范围：`ark-bili`、`ark-article` 不动。更正（2026-11-18）：本稿原先把 M2b 写成「记忆抽取/线程自动化」，与实际不符——M2b 实际交付的是调度器、Ark 插件宿主与任务管理插件（`docs/design.md` §10.3），其界面为任务看板（三列 todo/doing/done、拖动改状态）、任务创建/编辑表单、插件设置页与提醒通知的呈现，全部经 ark-obsidian 的插件视图机制（`pluginViews.ts`）动态加载，不在本稿范围；本稿只覆盖聊天、历史、记忆、设置四个基础面板。

配套原型：`.scratch/ui-proto/index.html`（自包含静态页，可点，深/浅两套）

---

## 0. 一句话

把面板从「一个聊天窗口」改成「编辑器旁边的一页工作记录」：**少一点 chrome，把过程折起来，状态说人话，对话能续上**。

---

## 1. 现状与问题

### 1.1 面板结构（现状）

| 位置 | 现状 |
|---|---|
| `mainView.ts` | `TabId = 'chat' \| 'history' \| 'memory' \| 'settings'`；`render()` 清空 `containerEl.children[1]`，画导航 + 当前页 |
| `mainView.ts` 导航 | 四个 `ark-nav-btn`，文字带 emoji（💬 对话 / 🕒 历史 / 🧠 记忆 / ⚙️ 设置） |
| `chatView.ts` 工具栏 | 六个平级文字按钮：总结这篇笔记 / 整理这篇笔记 / 询问这篇笔记 / 停止 / 撤销本轮 / 新对话 |
| `chatPanel.ts` | 每条工具调用一张 `ark-tool` 卡片，逐张铺在消息流里 |
| `chatView.ts` 确认 | `ark-pending-action-args` 直接 `setText(action.arguments)`，即原始 JSON |
| `chatView.ts` 错误 | `ark-error-code` + `ark-error-message` 两行 |
| `historyView.ts` | 行文本 `${date}  [${source}]  ${summary}`，diff 是未着色的 `<pre>` |
| `memoryView.ts` | 按 kind 画 `h4` 分组，每张卡三个常亮按钮 |
| 会话 | `chatView.ts:45` `private sessionId: string \| null = null`，只活在内存里；切页/重载即丢 |

### 1.2 五个真实问题

1. **chrome 压过内容**。工具栏 6 个按钮 + 4 个 emoji tab，在 760px 宽的面板里，首屏有 40px 给按钮、43px 给 tab、46px 给「针对当前笔记」的动作，真正的内容只剩一半。且「停止」「撤销本轮」大部分时间是死按钮却常驻。
2. **过程盖过结果**。一次回复里 5 次工具调用 = 5 张卡片，答案被推到屏幕外。用户要看的是「它做了什么、改了什么」，而不是 5 个 JSON。
3. **状态不说人话**。确认卡片贴 `mcp__demo__append_record({"text":"验收测试通过"})`；用户不知道点了会写哪个文件。错误只给 `code` 和 `message`，不告诉人下一步做什么。
4. **没有历史形态**。历史页把来源塞进方括号、diff 不上色；记忆页用 `h4` 把列表切碎。两个页都在「把结构化数据当纯文本渲染」。
5. **对话是易失的**。`sessionId` 只在内存，`SessionManager` 的会话 30 分钟空闲就 `checkpoint()` 后丢弃（`packages/ark-agent/src/ark_agent/sessions.py:77-88`），重开 Obsidian 就从零开始。**用户明确要求「新建会话 / 使用之前的会话」，这是本次唯一新增的能力，其余都是改渲染。**

---

## 2. 设计原则

1. **内容优先**：任何常驻元素都要为内容让位。能收进「按需出现」的，就不常驻（上下文动作条、会话抽屉、hover 操作）。
2. **过程可折叠，结果不可折叠**：模型的答案永远完整显示；工具轨迹默认折成一行，展开才看细节。
3. **状态给出口**：每一个失败状态都要回答「发生了什么」+「点哪里能修」，不只是贴一个 code。

---

## 3. 信息架构

### 3.1 面板骨架

```
┌ 标题栏  Ark ●已连接 ─────────────── ＋ ⋯ ┐
├ 导航    对话 · 历史 · 记忆 · 设置 ────────┤
├ 上下文条（仅对话页，且仅在打开笔记时）      │
│                                         │
│ 内容区（唯一滚动容器）                    │
│                                         │
├ 输入区（仅对话页，钉底）                   │
└─────────────────────────────────────────┘
```

- **标题栏**（新增）：产品名 + 连接状态点 + 「新对话」+ 溢出菜单（撤销本轮、会话列表、设置）。
- **导航**：四页不变，emoji 换成 16px 线性图标，选中态用 2px 底部强调条。记忆页未确认条数挂 badge。
- **上下文条**（新增，取代三个「…这篇笔记」按钮）：`针对 笔记/三体.md` + 总结 / 整理 / 询问 三个 chip；没有活动笔记时整条不渲染。
- **内容区**：每页自己管滚动；对话页只有消息区滚，输入区固定。
- **输入区**：`textarea` + 发送键（流式中变停止）+ 一行小字提示。

### 3.2 各页元素

| 页 | 元素（自上而下） |
|---|---|
| 对话 | 上下文条 → 消息流（用户气泡 / 助手正文 + 轨迹）→ 确认卡片 → 错误条 → 状态预览（仅原型）→ 输入区 |
| 历史 | 过滤行（来源分段控件 + 路径输入 + 撤销已选）→ 时间线（徽章 + 摘要 + diff）→ 空状态 |
| 记忆 | 过滤行（状态分段控件 + 搜索 + 降级全部）→ 卡片列表（状态色条 + 引用 + hover 操作）→ 空状态 |
| 设置 | 服务器卡（状态 + 地址 + pid + 重启/停止）→ 模型卡 → 预算卡 |
| 会话（抽屉） | 搜索 → 列表（标题 / 轮次 / token，时间只在悬停提示里）→ 新建对话；每项 hover 出现重命名、删除 |

---

## 4. 视觉系统

### 4.1 颜色

全部走 Obsidian 的 CSS 变量，暗/亮只换 token，不改结构。落地时可直接抄原型里的 `[data-theme]` 两段。

| token | 深色 | 浅色 | 用途 |
|---|---|---|---|
| `--ark-bg` | `#1e1e1e` | `#ffffff` | 面板底 |
| `--ark-bg-secondary` | `#232323` | `#f7f7f7` | 卡片、代码、输入框底 |
| `--ark-bg-elevated` | `#2a2a2a` | `#ffffff` | 悬浮按钮 |
| `--ark-border` | `#3a3a3a` | `#e2e2e2` | 主边框 |
| `--ark-border-soft` | `#303030` | `#ededed` | 分隔线 |
| `--ark-text` | `#dadada` | `#222222` | 正文 |
| `--ark-text-muted` | `#a3a3a3` | `#666666` | 次要 |
| `--ark-text-faint` | `#6f6f6f` | `#9a9a9a` | 时间、提示 |
| `--ark-accent` | `#8b7cf6` | `#6c5ce7` | 主色（跟随 Obsidian 紫） |
| `--ok` / `--warn` / `--danger` | `#3fb27f` / `#d9a441` / `#e5534b` | 同 | 状态 |

语义规则：**颜色只表示状态，不表示装饰**。绿=已确认/成功，黄=待确认/推断，红=错误/危险操作，紫=可交互的 Ark 动作。来源徽章用三种低饱和色区分宿主，但不用来区分重要程度。

### 4.2 字号与行高

| 角色 | 字号 | 行高 | 字重 |
|---|---|---|---|
| 面板标题 | 14px | 1.4 | 650 |
| 导航 | 12.5px | 1 | 500 |
| 正文（消息、卡片正文） | 14px | 1.65 | 400 |
| 次要文字（meta、提示） | 11.5–12px | 1.5 | 400 |
| 微标签（徽章、pill） | 10.5px | 1.6 | 600，mono |
| 代码 | 11.5–12px | 1.55 | mono |

**取消 10.5px 全大写 letter-spacing 的 role 标签**（`.ark-message-role`）。中文界面里全大写英文标签既不本地化也不易读；用气泡形状和缩进区分角色即可，需要时 hover 出时间。

### 4.3 间距与圆角

- 间距阶梯：4 / 6 / 8 / 10 / 12 / 14 / 18 / 20。
- 圆角：`--r-s: 6px`（按钮、输入框、代码块）、`--r-m: 10px`（卡片、轨迹、确认卡）、`--r-l: 14px`（面板）、气泡 14px/4px（贴角）。
- 面板内边距：导航 6/8，内容 14，消息区 20/18，输入区 10/14。

### 4.4 图标

- 统一 16px 视框、`stroke-width: 1.8`、`fill: none`、`currentColor`，内联 SVG（不引第三方图标库，Obsidian 插件不应带图标字体）。
- 需要：对话、历史、记忆、设置、文件、加号、更多、发送、方块（停止）、警告、勾、叉、加载。

### 4.5 动效

- 只有**新出现**的消息淡入 250ms（`ark-message-fade-in`，`translateY(6px)` + opacity），已有内容不动。
- 展开/收起用 150ms 的 height 变化或直接切换（不做复杂动画）。
- `@media (prefers-reduced-motion: reduce)` 下全部取消。
- 流式输出**不做**打字机光标闪烁（会让整块内容每帧重绘）。

### 4.6 键盘与焦点

| 键 | 行为 |
|---|---|
| `Enter` | 发送（输入框内） |
| `Shift+Enter` | 换行 |
| `Esc` | 关闭抽屉 / 取消确认 |
| `Tab` | 焦点顺序：导航 → 内容 → 输入区；抽屉打开时焦点锁在抽屉内 |
| `Ctrl/Cmd+Enter` | 在确认卡片上等于「批准」 |

所有可点元素必须是 `button` 或带 `role`+`tabindex` 的元素，焦点环用 `box-shadow: 0 0 0 2px var(--accent-soft)`。

### 4.7 按钮：为什么必须写 `button.` 前缀

Obsidian 的 `app.css` 里有一条 `button:not(.clickable-icon)`，同时给出 `color: var(--text-color)`、`background-color: var(--interactive-normal)`、`box-shadow: var(--input-shadow)`，**还顺带在自己的元素上声明了 `--text-color`**。这意味着两件事：

1. 它比单个类选择器高一级，所以 `.ark-chip { color: …; background: … }` 从来没生效过——面板里所有按钮一直在穿 Obsidian 的灰底，只有恰好带了 `[aria-pressed]` / `:hover` 的少数几条看起来是设计过的。
2. 因为 `--text-color` 声明在按钮自己身上，**靠容器改 `--text-color` 没用**（元素上的声明永远赢过继承）。要覆盖就只能直接写 `color`，并且选择器要到同一层级。

所以样式表末尾有一段「按钮基线」：`.ark-chat-view button, .ark-history button, .ark-memory button, .ark-nav button`（层级与 Obsidian 那条相同、位置在后，因此胜出）统一成「无底、静音色」，再让真正需要强调的少数按钮用 `button.ark-xxx` 重申自己（发送键的强调色、按下的过滤 chip、危险 chip、空状态主操作、`.ark-btn`）。设置页是 Obsidian 自己的表单，不在这段基线里，保留原生观感。

这条坑在只填 CSS 变量的 mock 页里看不出来：`var(--interactive-normal)` 未定义 → 背景是透明的，看起来“没被覆盖”。必须把**真实的 app.css** 也 link 进来量。

---

## 5. 组件规格

### 5.1 标题栏 + 连接状态

- 结构：`[logo] Ark` `[●] 已连接` `flex:1` `[＋]` `[⋯]`。
- 状态三态：`已连接`（绿）/ `重连中`（黄，正在重试）/ `未连接`（灰，没有 `ark serve`）。hover 显示 `url · vault 名`。
- 探测：`GET /v1/models` 带 token，成功=已连接，401=`token 被拒绝`，网络错误=未连接。进入面板时探一次，之后每 30s 一次；失败时**不阻塞**聊天，只换灯。
- 「＋」= 新对话；「⋯」菜单：撤销本轮、会话列表、设置。

**实际实现（2026-11-16）**：这一行落在聊天页的工具栏里，而不是面板标题栏——连接状态和「更多」只在对话页有用，放到全局标题栏会把「今天这儿连不上」的提示摊到历史页去。结构变成：`[会话名] flex:1 [● 已连接] [＋] [⋯]`。灯光三态用 `data-state` 上色（绿 `--ark-ok` / 红 `--ark-danger` / 黄 `--ark-warn`），文字分别是「已连接 / token 被拒绝 / 未连接」，hover 是 `url · vault 名`；进入面板探一次、之后每 30s 一次，探测失败只换灯不挡输入。菜单里除上列五项外还有「设置」（有 `openSettings` 时才出现），点菜单外任意处关闭。`撤销本轮` 在菜单里按 `state.lastSnapshot` 显隐。

**上下文行（同一处补的）**：「总结 / 整理 / 询问」只对打开的那篇笔记有意义，所以它们不该和「新对话」挤在同一排。工具栏下面多了一行 `.ark-ctx-bar`：`[📄 笔记/方舟计划.md] flex:1 [总结] [整理] [询问]`——笔记名可点（打开该笔记），三个 chip 就是对这篇笔记的三个动作。没有打开笔记时整行 `display: none`，因为「总结」没有目标只能失败。这一行订阅 `file-open` / `active-leaf-change` / `vault rename`，只重画自己，不重画面板（否则会丢滚动位置和正在输入的内容）。

### 5.2 导航

- `button.nav-btn`，`aria-selected` 表示当前页；内容 = 图标 + 文字（+ badge）。
- 选中：文字色升到 `--ark-text`，底部 2px `--ark-accent`（`::after`，左右各 11px）。
- 未选中 hover：`--ark-hover` 背景。
- badge：记忆页未确认条数；为 0 时不渲染。

实际实现（2026-11-16）：活动条已落地（`.ark-nav-btn-active::after`，2px、左右各 9px、`bottom: -1px`），选中项不再有底色药丸——药丸像是在“按钮被按下”，活动条才是在说“你在这里”，腾出来的字重用来表示当前页。badge（§5.2 最后一条）**未做**，见 §8 状态。

### 5.3 会话抽屉

- 右侧滑出 320px，或（窄面板下）整页替换内容区。默认形态取抽屉，避免多一次导航。
- 列表项：标题（1 行截断）、`更新于 …`、`N 轮 · 12.3k tok`；当前会话左侧 2px 强调条。
- hover 显示：重命名（铅笔）、删除（垃圾桶，`--danger`，二次确认）。
- 底部固定「新建对话」。
- 空态：「还没有会话。发第一条消息就会自动建一个。」

实际实现（2026-11-16）：时间只在悬停提示里（`上次更新 …`），行内只留 `N 轮 · 12.3k tok`——用户把「几时」当成标题的一部分读，标题本身反而被忽略。

踩过的坑：行是 `button`，而 Obsidian 自带的 `button { height: var(--input-height) }`（30px）+ `justify-content: center` 会把两行内容压扁，带 `overflow: hidden` 的那行直接塌成 0 高——标题消失、只剩 meta。所以 `.ark-session-main` 必须显式 `height: auto`，两个子元素 `flex: none` 加自己的 `line-height`。校验方式是在**引入真实 app.css** 的页面里量 `title.clientHeight`，而不是在只填变量的 mock 里量（mock 里一直是对的）。


### 5.4 消息

| 角色 | 形态 | 说明 |
|---|---|---|
| 用户 | 右侧浅色气泡，`max-width: 74%`，圆角 14/14/4/14 | 保留气泡，因为用户消息短、需要和正文区分 |
| 助手 | 全宽，左侧 2px 竖线 + `padding-left: 14px`，**无底色** | 长回复不该被塞进 72% 宽的气泡；去掉底色后中文长段的行宽接近正文阅读宽度 |
| 轨迹 | 助手气泡之前（顶部） | 见 5.5 |
| meta | hover 才出现：时间、快照 id、复制 | 常驻信息只保留「已写入 1 个快照」这类结论性信息 |

助手正文里的 Markdown 由 `MarkdownRenderer.render` 渲染（现状已如此，`chatView.renderMarkdown`），笔记链接沿用 `linkifyNotePaths` 的文本节点替换；气泡/正文容器换结构不影响这两步。

### 5.5 运行轨迹（核心改动）

把「每次工具调用一张卡片」改成「一轮回复一个轨迹块」：

```
▸ 运行轨迹   4 步 · 5 次工具 · 5.2s · 23.3k/426 tok
```

展开后是时间线（左侧 1px 竖线 + 圆点）：

```
● 加载技能  organize                              12ms
● 读取  笔记/三体.md                              8ms
│ # 三体 / 刘慈欣的长篇科幻…（前 2 行，可展开全文）
● 检索  "三体"                                    31ms
│ 3 条：笔记/方舟计划.md:4 …
● 写入标签  set_props                             14ms
```

规则：

- 一行汇总的三个数字都有信息量：**步数**（模型调用轮次）、**工具次数**、**耗时**；token 可选（默认显示，因它直接对应预算）。
- 工具名显示**人话**（`search`→检索、`read`→读取、`patch`→补双链…），原始名放 `title`。
- 结果默认 2 行（`max-height: 3.4em`），点一下展开；超过 400 字在展开态也截断并显示「…共 N 字」。
- 失败步骤圆点变红、整块左侧加红边，错误文本默认展开（失败是必须看见的）。
- 确认中断（`ark.pending_action`）出现在轨迹末尾，不与轨迹混排。

数据结构：`AssistantMessage.toolCalls` 保持不变（数组），只是渲染层把它们装进**一个** `.ark-trace` 容器；`streamUpdate.planStreamAction` 的 `tool-call` / `tool-result` 分支改为「往当前轨迹里追加/更新一步」，不再 `appendMessage` 新气泡。

### 5.6 确认卡片

```
⚠ 需要你确认 · 外部工具
会向 外部工具记录.md 追加 1 行：「验收测试通过」。
这个工具不在免确认名单里。
▸ 原始调用
[批准] [拒绝]                    批准后写入 1 个文件，可在历史里撤销
```

- 标题固定结构：`需要你确认 · <类别>`，类别取 `外部工具` / `写文件` / `删除` / `撤销`。
- **一句话影响面**由后端给（见 §7.3）：`summary` 字段。前端不再自己拼。
- 原始参数收进 `<details>`，默认折叠。
- 按钮：批准=主色实心；拒绝=幽灵按钮（不抢焦点）；危险类操作（删除、涉及 `raw/` 的写）批准键改用 `--danger` 描边并加二次确认。
- 决策后卡片转成一行状态：`✓ 已批准 · 已写入 外部工具记录.md`（绿）/ `✕ 已拒绝 · 工具没有执行`（灰），不再保留按钮。

### 5.7 错误条

```
ⓘ 未配置对话模型
  在 ark.toml 的 [model] 里填 chat，然后重启服务。          [打开设置]
  404 no_chat_model
```

- 结构：图标 + 标题（人话）+ 一句做法 + 原始 code（mono，faint）+ 右侧动作按钮。
- 四类错误各有固定文案与出口：

| code | 标题 | 出口 |
|---|---|---|
| `404 no_chat_model` | 未配置对话模型 | 打开设置 |
| `403 no_agent_budget` | 未配置 agent 预算 | 打开设置 |
| `401` | token 被拒绝 | 打开设置（聚焦 token 输入） |
| `budget` | 会话预算用尽 | 新对话 |
| 其它 | 出错了 | 复制详情 |

- 颜色：左 3px 红边 + 6% 红底；警告类（预算）用黄。

### 5.8 撤销结果

- 一行：`已撤销 3c9f1a2（2 个文件）· 查看`，「查看」点开列出文件。
- 5 秒内可再点「重做」？——不做（undo 的逆操作在 git 里没有语义保证）。

### 5.9 输入区

- 单行起，随内容长到 5 行（`max-height: 140px`）后内部滚动。
- 发送键：默认向上箭头；`state.streaming` 时变成红框方块（停止），**位置不变**。
- 下方小字：左 `Enter 发送 · Shift+Enter 换行`；右 `本轮 3 次工具 · 5.2s`（有数据才显示）。
- 流式中再按发送 = 停止（不再需要单独的停止按钮）。

### 5.10 历史时间线

- 行首 7px 圆点，左侧 1px 竖线贯穿；首尾行做裁剪（`::before` 的 top/bottom 偏移）。
- 结构：`[徽章] 摘要 … 时间`，第二行 diff。
- 徽章：`obsidian`（紫）/`ark-agent`（蓝）/`deepseek-harness`（绿）/`claude-code`（青）——由 commit 的 `ark(<host>):` 前缀或 `source` 字段决定。
- diff：`+` 绿、`-` 红、`M/R/A/D` 灰；等宽，横向可滚。
- 勾选：整行可点选中，`撤销已选 (N)` 才可用。

### 5.11 记忆卡片

- 卡片结构：3px 状态色条（黄=推断 / 绿=已确认 / 灰=其它）+ 内容区。
- 内容区：`[pill 推断] 偏好 · 2026-11-16 · 来源 deepseek-harness` → 记忆正文 → 引用块（原话）→ hover 出现的操作（确认 / 编辑 / 删除）。
- 过滤：分段控件（全部 N / 推断 N / 已确认 N）+ 搜索框；取代按 kind 分组的 `h4`。
- 「降级全部」收进过滤行右侧的溢出（避免误触）。

实际实现（2026-11-16）：过滤 chip 已取代分组标题——chip 上的计数是同一份信息，但 chip 可以按下去缩小范围，标题只能被滚过去。状态过滤是纯前端（`private status`，不重新取数），渠道 chip 只在渠道数 >1 时出现，选中渠道时过滤行才长出「降级全部 (N)」。操作按钮从 `opacity: .55`（常驻半透明，像表格里的操作列）改成 `opacity: 0` + `pointer-events: none`，hover/focus-within 才显形——看不见的按钮不能吃点击。

### 5.12 空状态

统一组件：图标（26px，50% 透明）+ 一句说明 + 一个主操作。

| 页 | 文案 | 主操作 |
|---|---|---|
| 对话 | 问点什么，或让 Ark 改一篇笔记 | 不需要（输入框就在下面） |
| 历史 | 这个 vault 还没有 Ark 快照 | 看当前笔记 |
| 记忆 | 还没有记忆条目 | 从最近对话沉淀 |
| 会话 | 还没有会话 | 新建对话 |

实际实现（2026-11-16）：有主操作的是历史、记忆、会话三处，文案按“为什么空”分叉——有筛选时标题是「没有匹配的…」、动作是「清除筛选」，没有筛选时才是「还没有…」、动作是「刷新」。会话抽屉的空态还多一种：设置不全时标题「还连不上服务器」，动作是「打开设置」（没有回调就不渲染按钮，而不是渲染一个点不动的按钮）。图标那一条没做，只保留了文字层级。

---

## 6. 会话管理

### 6.1 目标

1. 面板里能**新建**会话，也能**列出并切回**以前的会话。
2. 切回后能继续对话，模型看到之前的上下文。
3. 重启 Obsidian、重启 `ark serve` 都不丢。
4. 跨宿主一致：Obsidian、dsh、Claude Code 看到的是同一批会话（都是这个 vault 的）。

不做：多设备同步、把会话导出成 Markdown、会话级分支/树。

### 6.2 为什么现在做不到

- 会话只在内存：`sessions.py:34` `self._sessions: dict[str, tuple[Agent, datetime]]`。
- 30 分钟空闲即 `checkpoint()` 后丢弃（`sessions.py:77-88`），只留下 `.ark/threads/*.md` 这种「任务状态」，不是对话记录。
- 插件侧 `chatView.sessionId` 也只在内存（`chatView.ts:45`）。
- 现成的 `.ark/traces/<date>/<turn>.json` **不能**当会话存储：它按 turn 组织、可选关闭（`[core] trace = "off"`）、可被 `ark trace prune` 清掉，且 full/summary 两种模式的正文粒度不同。

### 6.3 存储

新增 `.ark/sessions/<session_id>.json`（与 `.ark/traces/` 同级，已在 `.gitignore` 的 `.ark/` 下）：

```json
{
  "session_id": "3f0c…",
  "title": "整理《三体》笔记",
  "created_at": "2026-11-16T17:02:11+08:00",
  "updated_at": "2026-11-16T17:04:38+08:00",
  "turns": [
    {
      "turn_id": "4a708c37…",
      "at": "2026-11-16T17:02:11+08:00",
      "user": "帮我把《三体》这篇笔记整理一下",
      "assistant": "整理完了，改了两处…",
      "tools": [{"tool": "read", "ok": true}, {"tool": "patch", "ok": true}],
      "commit": "3c9f1a2",
      "files": 1,
      "usage": {"input": 23304, "output": 426},
      "error": null
    }
  ],
  "totals": {"turns": 2, "input": 41000, "output": 900}
}
```

设计取舍：

- **只存对话级信息**（user / assistant / 工具名与成败 / 快照 / 用量），不存工具结果正文——工具结果对下一次推理是过期数据，重放进去只会误导模型；需要细节就去 trace 查。
- 每轮结束（`_close`）整文件重写一次（`tmp.replace`），单会话量级 KB，写放大可忽略。
- 中文用 UTF-8 写，`ensure_ascii=False`。
- 保留策略：默认保留最近 200 个会话，`ark sessions prune --keep N` 手动清；**不自动删**（对话比 trace 珍贵）。

### 6.4 生命周期

| 场景 | 行为 |
|---|---|
| 新建 | 客户端不传 `ark.session_id`（或传空）→ 服务端 `uuid4()`，首轮结束后落盘 |
| 继续 | 客户端传已有 `session_id` → 服务端从磁盘水合 `agent.messages`，再跑这一轮 |
| 空闲超时 | 内存会话被清（现状保留），磁盘不受影响；下次带上 id 会自动水合 |
| 显式结束 | `POST /v1/sessions/{id}/end` 照旧（存 checkpoint + 清内存），**不再删盘上文件** |
| 删除 | `DELETE /v1/sessions/{id}` 删文件 + 清内存；trace 保留 |
| 服务重启 | 内存清空，磁盘会话仍可列出与恢复 |

水合规则（`Agent.resume_from(record)`）：把 `turns` 展平成 `[{role:user},{role:assistant},…]` 放进 `self.messages`，并把 `record.totals.input/output` 预置进 `usage_tracker` 的会话计数（否则恢复会话等于白送一次预算）。

### 6.5 标题

- 默认：首条用户消息去掉换行、截 24 个字符 + `…`；**不用时间**（日期说不出这段对话在聊什么，而且同一分钟的两段对话在抽屉里会长得一模一样）。没有可用内容时标题留空，由界面显示「未命名对话」，等下一轮有话说时再补上。
- 用户可改（抽屉里重命名），改过就不再自动覆盖（`title_source: "auto" | "user"`）。

### 6.6 API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/v1/sessions?limit=20` | 列表：`{data:[{session_id,title,updated_at,turns,tokens}]}`，按 `updated_at` 倒序 |
| `GET` | `/v1/sessions/{id}` | 全量记录（前端渲染历史消息用） |
| `PATCH` | `/v1/sessions/{id}` | `{"title": "..."}` → 200 |
| `DELETE` | `/v1/sessions/{id}` | 204；不存在 404 |
| `POST` | `/v1/sessions/{id}/end` | 现状，语义改为「结束这一轮并沉淀 checkpoint」，不删文件 |

CLI 对齐 trace 的做法：`ark sessions list | show <id> | rm <id> | prune --keep N`。

### 6.7 与其它机制的关系

- **checkpoint / threads**：会话是「聊了什么」，thread 是「做到哪了」。`end` 仍然会写 checkpoint（现状），两者不合并。
- **trace**：每轮一条 trace，`turn_id` 与会话里的 `turns[].turn_id` 相同，可以互相跳转（面板里「查看轨迹」→ `ark trace show <turn_id>`）。
- **预算**：会话级 token 计数按 `session_id` 累计；恢复了会话就恢复计数（§6.4）。

### 6.8 前端交互

- 标题栏「⋯」→「会话」打开抽屉，或直接点标题栏的会话名。
- 新建：`sessionId = null` + 清空消息；首条消息发出去后，收到 `ark.session` 即拿到真实 id（现状已有该事件）。
- 切换：若 `state.streaming` 为真，提示「先停止当前回复」并不切；否则拉 `GET /v1/sessions/{id}` → 重建消息列表（历史轮次渲染成只读气泡 + 轨迹摘要，不重新播放动效）。
- 恢复后的第一条新消息：请求体带 `session_id` 与**完整本地历史**（服务端忽略后者的重复内容，只取最后一条 user 消息；这个契约现状已如此，`agent.run_turn` 只在第一轮吃 `messages`）。
- 当前会话 id 存进 `settings`（`lastSessionId`），下次打开面板自动恢复列表高亮但不自动重放消息（避免误以为在续聊）。

### 6.9 实际实现（2026-11-16）

与上面写法的差别，都是落地时才看清的：

- **抽屉在 `chatView.ts` 内部**：`.ark-sessions` 挂在工具栏下方、消息列表上方，不是浮层，所以没有自己的滚动与焦点接管问题；高度上限 44%，超出自己滚。标题栏左侧的 `.ark-session-btn`（图标 + 会话名）就是开关，面板永远能回答「我在哪个会话里」。
- **切到流式中的会话不拦**：切换直接停掉当前流（`abort`）再换，比弹一句「先停止」少一次点击。已知取舍：正在跑的那轮会被打断，它的会话文件仍会由服务端在结束时写盘。
- **恢复的消息带轨迹计数、不带工具正文**：`restoreChatState` 把 `turns[].tools` 还原成「跑过几步、哪步失败」的轨迹（`result.result` 为空串），不还原参数与输出——那是 trace 的职责，也避免把过期的检索结果重新喂给模型。
- **会话名本地即时可见**：收到 `ark.session` 时若本地还没有标题，就用第一条 user 消息前 24 字顶上，不等下一轮服务端回填。
- **删除要两次点击**：第一次点垃圾桶把行内 meta 换成「再点一次删除；轨迹会保留」，避免误删。
- **一轮的对话来自会话自己的历史，不来自这次请求**：`run_turn` 原来用请求里的 `messages` 拼 prompt，于是「重启后继续聊」只恢复了文件，模型其实什么都没看见——实测两轮的首步 prompt 只差 5 个 token。改成 `self._prepare_messages(self.messages)` 后才真的接上：重启后问「我上一个问题问的是什么」，答回原句。插件仍每轮重发历史，不会重复（后续轮只追加最后一条 user）。trace 的 `prompt.messages` 同步改成记录真正发出去的那份（含 system prompt）。
- 端到端验证脚本 `.scratch/session_probe.py`：带固定 `ark.session_id` 真跑一轮 → `GET /v1/sessions` 出现该行（`turns: 1`、`tokens: 29803`）→ `GET /v1/sessions/{id}` 拿到 user/assistant/tools/usage → `PATCH` 改名成功；`.ark/sessions/<id>.json` 是 UTF-8、非 ASCII 转义、缩进 2。

---

## 7. 后端要补的字段（C 组）

### 7.1 `ark.tool_result` 增 `duration_ms`

`agent.py:_run_queue` 已经在 `trace.tool_result(..., duration_ms=...)` 里计时；把同一个值也放进 SSE 事件即可，轨迹的每步耗时才有的显示。

### 7.2 `ark.snapshot` 增 `step` / `duration_ms` / `usage`

现状 `ark.snapshot` 已有 `step`（`_run_steps` 里 `{"step": self.state.step, "session_id": …}`）与结束时 `{commit, files}` 两种形态。补齐：每步结束时给 `{step, duration_ms, usage:{prompt,completion}}`，结束时保留 `{commit, files}` 并追加 `totals`。前端据此显示「4 步 · 5.2s · 23.3k/426 tok」而不用等整轮结束。

### 7.3 `ark.pending_action` 增 `summary`

新增 `packages/ark-core/src/ark_core/describe.py`：

```python
def describe_action(tool: str, arguments: dict) -> str
```

- `write` → `会写入 笔记/三体.md（覆盖/新建）`
- `patch` → `会修改 笔记/三体.md 的正文`
- `set_props` → `会改 笔记/三体.md 的 frontmatter：tags, aliases`
- `move` → `会把 a.md 移到 b.md`
- `undo` → `会撤销快照 3c9f1a2`
- `remember/confirm/edit/forget` → `会改记忆条目 m-2026…`
- 外部工具（`mcp__server__tool`）→ `会调用外部工具 server/tool（不在免确认名单）`
- 兜底 → `会调用 tool`

`needs_confirmation` 判定为真时，agent 把它一起塞进 `ark.pending_action.summary`。纯函数，易测。

---

## 8. 实施计划

四批，每批可独立合并、独立验收。**A 组不做数据改动，先上；会话管理放最后，因为它依赖 7.x 的字段和抽屉 UI。**

### 状态（2026-11-16）

- 批次 1、2、3 已实现、已测、已部署：`6714143`（样式/导航/输入区/错误条）、`ae3df6d`（轨迹）、`b5a7d3f`（历史时间线 + 记忆卡片）、批次 3 见后端字段那一批的提交。
- 批次 4 后端已落地并有单测（`session_store.py`、`agent.py` 的 `_save_session` / `resume_from`、`sessions.py` 的水合、`v1.py` 的四条路由、`ark sessions list|show|rm|prune`）；抽屉做在 `chatView.ts` 内部而不是独立的 `sessionPicker.ts`（一个 100 行的列表不值得再开一个模块，且它要直接改 `this.state`）。
- 与计划的偏差：预算回填用 `UsageTracker.add_tokens`，没有新增 `seed_session`；`test_v1_sessions.py` 没写，路由由端到端脚本覆盖（见 §6.9）；`settings.lastSessionId` 只用来在抽屉里给上次的会话打一个「上次」标签，**不**自动恢复内容（自动恢复会让人以为对话还在继续）。
- 上下文栏按 §5.1 落地为聊天页工具栏的一行：会话名 + 连接灯 + 「＋」+「⋯」菜单，原来那五个文字按钮收进菜单。
- 按原型标注补齐的一轮（2026-11-16 晚）：① 导航活动条（§5.2）、③ 上下文行把「总结/整理/询问」从 ⋯ 菜单里请出来并挂上当前笔记名（§5.1）、⑪ 记忆页的过滤 chip 取代分组标题 + 操作按钮 hover 才显形（§5.11）、⑫ 空状态的主操作（§5.12）。同时修了一条横跨所有组件的 bug：Obsidian 的 `button:not(.clickable-icon)` 盖掉了类选择器的颜色与底色，见 §4.7 —— 面板里每个按钮之前都在穿 Obsidian 的灰底。
- **还没做的**（都不影响使用，写在这里免得被当成已完成）：§5.2 导航栏的未确认记忆红点、§5.4 消息 hover 才出现的 meta（时间/快照 id/复制）、§5.12 空状态里的图标、§5.9 抽屉打开时把焦点锁在抽屉内。

### 批次 1 · A 组：纯样式

改动：`styles.css`（新增 token 段与组件段，替换旧的 `.ark-message*` 规则）、`mainView.ts`（导航图标 + `aria-selected`）、`chatView.ts`（发送键状态类、错误条结构、撤销文案、键盘提示）。

验收：
- `npm run build` + 部署到 accept-vault，Obsidian 里四个 tab 目视无回归；
- 断言：`.ark-message-role` 不再出现；错误条含标题与「打开设置」；发送键在流式中带 `ark-send-btn--stop`；
- 单测：`chatView` 的错误/撤销渲染各 1 条。

### 批次 2 · B 组：渲染重构

改动：`chatPanel.ts`（助手正文容器、轨迹容器）、`streamUpdate.ts`（`tool-call`/`tool-result` 改为轨迹内追加）、`historyView.ts`（时间线 + 徽章 + 着色 diff）、`historyLineParser.ts`（解析 `M/A/D/R` 与 `+/-`）、`memoryView.ts`（色条 + chip 过滤 + hover 操作）、`emptyState.ts`（新）。

验收：
- jsdom 测试：一轮 5 次工具调用只产生 **1** 个 `.ark-trace`、5 个 `.step`；展开/收起只改一个 class；
- 历史 3 条记录渲染出 3 个 `.tl-row`、来源徽章颜色正确、diff 里 `+`/`-` 各有独立 class；
- 记忆过滤：点「推断」只剩 `.mem-row.inferred`。

### 批次 3 · C 组：后端字段

改动：`agent.py`（`duration_ms`、snapshot usage、`summary`）、`ark_core/describe.py`（新）、`chatClient.ts`（类型）、`chatModel.ts`（保存字段）、`chatPanel.ts`（显示）。

验收：
- `pytest packages/ark-agent -q` 全绿；新增断言：`ark.tool_result` 带 `duration_ms`、`ark.pending_action` 带中文 `summary`；
- `test_describe.py` 覆盖 8 个工具 + 外部工具 + 兜底；
- 真实跑一轮，轨迹显示真实耗时。

### 批次 4 · 会话管理

改动：`ark_core/session_store.py`（新）、`sessions.py`（恢复 + 落盘调用）、`agent.py`（`_close` 写 turn、`resume_from`）、`usage.py`（`seed_session`）、`v1.py`（4 条路由）、`cli.py`（`ark sessions`）、插件 `sessionPicker.ts`（新抽屉）、`chatClient.ts`（列表/读取/重命名/删除）、`chatView.ts`（接线）、`settings.ts`（`lastSessionId`）。

验收：
- 后端：`test_session_store.py`（写入/读取/排序/重命名/删除/prune）、`test_v1_sessions.py`（列表 200、404、204、恢复后 `agent.messages` 长度正确）；
- 端到端（脚本）：建会话 → 两轮对话 → 重启 serve → `GET /v1/sessions` 看到它 → 带 id 继续一轮 → 模型能引用上一轮内容；
- 面板：新建/切换/重命名/删除四步手工过一遍，切回后继续对话能接上。

---

## 9. 测试与验收

- 单测：`vitest`（面板 TS 逻辑，jsdom）与 `pytest`（后端），新增用例列在各批次验收里。
- 视觉：原型文件作为「期望形态」的对照物；实现后截图比对（宽 760 与 420 两档）。
- 不引入视觉回归工具（成本大于收益）；靠截图 + 清单。
- 门禁：`ruff check packages evals`、`pytest packages`、`npm run build`、`evals/gate.py --only loop`（改动没碰 skill 时可跳）。

## 10. 风险与回滚

| 风险 | 处置 |
|---|---|
| 会话文件里存了用户原话（隐私） | 与 trace 同目录、同 gitignore；文档写明；`ark sessions prune` 可清 |
| 恢复会话后模型「忘了」工具结果细节 | 设计如此；需要细节让它重新 `read`，成本可接受 |
| 抽屉与 Obsidian 自身侧栏冲突（窄宽度） | 宽度 < 700px 时改整页切换 |
| 轨迹合并后丢信息（原来每张卡可单独展开） | 轨迹内每步仍可展开结果，且失败步骤默认展开 |
| `diff` 解析在重命名/二进制上出错 | 解析失败退化为纯文本，不抛错（`historyLineParser` 返回 `unknown` 行类型） |
| 会话 id 与预算计数不一致 | `seed_session` 在恢复时调用一次；单测覆盖 |

回滚：每批一个 commit，样式批可单独 revert（不动逻辑）；会话管理批的表是**新增**文件与**新增**路由，回滚不影响旧数据。

## 11. 未决问题

1. 会话是否要跨 vault 合并？（当前设计：不跨，绑定 vault；跨 vault 会让 token 与路径语义混乱）
2. 恢复会话时要不要重放「最后一轮的工具轨迹」？（默认只显示摘要行，不重放）
3. 历史页的来源分段控件是否要从 `select` 改成四段？来源数量固定（obsidian / ark-agent / 宿主名），可以。
4. 是否需要「会话模板」（例如固定用 `/organize` 开场）？等真实使用后再定。

---

## 12. Spec 3a 落地的共享原语层与主题预设（2026-11-29，`ui-foundation-and-contract`）

本文档前 11 章写于 Ark v2 改版设计期；Spec 3a 把其中的「组件底座」部分落成了跨壳共享代码。此处记录**已交付的真实架构**（不是规划）。

### 12.1 ark-ui 共享原语层（`packages/ark-ui/`）

- **定位**：宿主无关的 Preact（~4KB）组件包，**零 `obsidian` 导入、零 Node 专属运行时 API**——Obsidian 插件壳与未来 `/app` 独立壳共用同一份组件与同一份 Preact（桶导出 `h`/`render`，宿主禁止直接 `import 'preact'`，第二份实例会静默断掉事件处理）。
- **原语清单**（以 `src/index.ts` 桶导出为准）：`SplitDiffView`（单文件/多文件红绿词级双栏对比 + 中英感知分词 + 请求代际防竞态 + 窄栏容器查询自动堆叠）、`ActionConfirmBox`（确认卡 + 可选附言 + 异常 `arguments` 容错）、`FilterBar`、`StatusBadge`（五色调）、`EmptyState`（必有恢复出口）、主题控制器（`applyTheme` / `normalizeTheme` / `ACCENT_PALETTE`）。
- **消费方式**：Obsidian 壳经相对导入进 esbuild 产物（无独立 npm 发布面）；历史页经 `mountSplitDiffView` 薄适配挂载，确认卡片内部委托 `ActionConfirmBox`。
- **样式归属**：`tokens.css`（`--ark-*` 语义 token + `[data-ark-theme]` 预设块）与 `splitDiff.css`（`ark-diff-*`）在 ark-ui 仓库内、由 esbuild 追加进 `dist/styles.css`；其余原语（`ark-pending-action-*`、`ark-filterbar`、`ark-badge`、`ark-empty-*` 等）由宿主样式表按 DESIGN.md §4 的 `button.<ark-class>` 规则提供样式。
- **视觉验收工装**：`packages/ark-ui/harness/`（`npm run harness` 构建，`harness/static/` 离线可开）在真实 Chromium 中集中实拍全部原语——浅/深色、4 种预设、强调色、宽 900px / 窄 320px（Obsidian 侧栏宽）、中英混排与多文件 diff、空/加载/报错态、hover 显隐与焦点环。

### 12.2 主题预设与主强调色

- **预设枚举**：`host`（默认，零覆写——Obsidian 原生主题原样生效）/ `neutral`（默认中性）/ `paper`（暖纸张）/ `contrast`（高对比）。预设是**绝对色板**而非宿主相对调整：在深色宿主上选 `neutral` 会把容器切成浅色中性面板，这是 `tokens.css` 的既定契约（预设块只被 `data-ark-theme` 属性激活，`host` 不存在对应规则）。
- **强调色**：可选克制色板（青碧/缥紫/赭石/竹绿/秋香）或自定义合法十六进制；以容器根上唯一一个内联 `--ark-accent` 生效，重置即移除、无残留。状态色（绿/黄/红/蓝）只表状态，不随强调色改变。

### 12.3 设计规范权威链

`AGENTS.md` → **`DESIGN.md`**（仓库根，前端设计铁律：4px 栅格、90:10 配色、禁盒套盒/废话副标题、次要操作 hover 显隐、Obsidian `button.` 选择器卫生、真实浏览器渲染是唯一视觉验收标准）→ **`packages/ark-ui/`**（缺原语先补原语，禁止就地手搓）。涉及前端样式的改动先读 `DESIGN.md`；外部通用 UI Skill 被明令禁止。

### 12.4 前后端契约门禁（Spec 3a 配套）

`packages/ark-agent/contract.schema.json` 是 `/v1/*` 与全部 10 种 `ark.*` SSE 事件的唯一权威快照；后端 `test_contract.py` 做 live-export 字节级比对，前端 `contractGate`/`contractFlow`/`fetchContract` 测试读同一份快照核对事件集合、必填字段与枚举词汇——字段名或枚举值漂移（未重导出快照）会**双端同时标红**（2026-11-29 实测验证：改 `failed_model` 字段名与 `FailoverCategory` 枚举值均被两门拦截，恢复后全绿）。部署与审查要点见 `docs/agents/deploy-checklist.md` 与 `docs/agents/review-checklist.md` 的 Spec 3a 小节。

> 注：总施工任务书（v1.3）在未纳入 git 的 `docs/notes/` 中，本次未更新、不提交；git 内记录以本文档与上述两份清单为准。
