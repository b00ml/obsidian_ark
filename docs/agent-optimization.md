# Ark Agent 架构演进与专项调优技术方案（v1.0）

> **状态**：已对齐定稿（经 `/grill-with-docs` 两轮决策收敛）  
> **关联文档**：`docs/design.md` · `docs/eval-loops.md` · `GLOSSARY.md` · `docs/adr/0001-single-host-state.md` · `docs/adr/0002-flat-agent-loop.md`  
> **适用范围**：`packages/ark-agent`、`packages/ark-core`（检索与上下文装配子系统）、`skills/`、`evals/`

---

## 0. 设计总纲：机制硬约束，阈值软标定

本方案围绕 `ark-agent` 的八个能力切面（**意图识别、规划与路由、工具/Skill/MCP、结构化上下文管理、长期记忆与思考断点、知识与数据、任务执行、观察与下一步**）展开系统性调优。全篇遵循两条最高准则：

1. **坚守 v2 减法哲学（架构不变量固定）**  
   判断一切架构改动的唯一标尺是：**「换一个更强的底层模型进来，应用层要改多少行——改得越少，越说明这一层是工程资产。」** 因此不设前置独立意图分类器、不引入重型多节点图编排框架（见 `ADR 0002`）、不破坏「Vault Markdown 唯一真源，`.ark/` 随时可删库重建」的底线。
2. **拒绝拍脑袋魔法常数（阈值参数化 + 实证标定）**  
   现有代码或早期文档中出现的具体数字（例如常驻层 `2000` / 按需层 `4000` token、单步截断 `10000` 字符、折叠阈值 `1200` 字符、工具数阈值 `15`、回环上限 `20` 步、检索字段权重等）**全部只是未经验证的初始默认值，绝非不可更改的设计铁律**。  
   在工程实现上，所有此类定量边界一律抽成**显式可配置参数（Config / 实验配置项）**；在定值方法上，必须先对真实个人知识库做分布剖析（笔记长度分位数、双链密度、真实提问跨度），再通过 `evals/` 基准集跑参数扫描（准确率 vs Token 开销 vs 响应耗时的帕累托前沿），用实测拐点决定最终默认值。

---

## 1. 现状代码库真实瓶颈诊断

基于 `packages/ark-agent` 与 `packages/ark-core` 当前源码逐行核查，定位出 6 处直接制约 Agent 质量、延迟与 Token 效率的根因：

| 编号 | 现象与根因 | 源码定位 | 实际后果 |
| --- | --- | --- | --- |
| **G1** | **会话首轮未预装配常驻层** | `ark_agent/agent.py:121-151` (`_prepare_messages`) | 新会话仅注入 `Available Skills` 列表；模型要么白花 1–2 个额外轮次去加载 `ark-protocol` 并调 `resume`（首响延迟翻倍），要么漏调导致失忆裸答。 |
| **G2** | **全量工具平铺直灌 & Skill 正文散落历史** | `ark_agent/agent.py:451-457, 706-776` | 每轮将 Core + 插件 + 外部 MCP 全部工具一次性传给模型；随工具增加，静态 Schema Token 膨胀且相似工具易混用；已加载的 Skill 混在普通 `tool` 消息中，易重复加载或在裁剪时丢失。 |
| **G3** | **单步粗暴切字符串 & 多轮历史零折叠** | `ark_agent/agent.py:290, 670-672, 789` | `_format_tool_result` 按固定字符数一刀切（可能切碎 JSON 或切掉笔记尾部结论且无行号提示）；历史轮次抓过的长网页、视频字幕、长笔记全文永久堆积在 `self.messages` 中每轮重发。 |
| **G4** | **执行回环无防死循环、无只读并发、超步直接报错** | `ark_agent/agent.py:459-607` | 模型重复发相同参数空搜时不拦截；同轮多个独立只读查询串行等待；跑满 `max_steps` 直接抛 `ark.error`，前序已查资料全部作废不给用户任何阶段性交代。 |
| **G5** | **`Agent.checkpoint()` 与 Core 契约脱节** | `ark_agent/agent.py:153-262` | 使用 `chat_model` 传入整段原始 `self.messages` JSON，让模型输出字符串 `"state_patch"`，且漏传 `base_rev` 与 `host="ark-agent"`，与 Core 要求的五段字典 + 乐观锁契约直接冲突。 |
| **G6** | **中文双字词失明、标题/标签未索引、无双链邻域** | `ark_core/index.py:60-125` | SQLite FTS5 使用 `trigram`（仅索引 `≥3` 字符），导致中文大量双字核心词（如「记忆」「断点」「双链」）退化为无排序全表 `LIKE`；`title` 与 `tags` 标为 `UNINDEXED` 搜不到标题与标签；空格分词硬 `AND` 多写一词即零命中；未联动 `links.py`。 |

---

## 2. 八大模块架构设计与工程规格

### 2.1 模块一 & 二：意图识别、规划与模型路由

#### 架构边界（已由 `ADR 0002` 固化）
- **不做前置独立意图分类器**：个人工作台的真实高频输入是跨动作复合指令（例如：*“搜一下上周采集的二元 Rubric 笔记，把结论更新进评测线程，再建一个周五复盘任务”*）。独立单/多标签分类器无法表达工具间依赖顺序，且会在底层模型升级时成为束手束脚的瓶颈。
- **不引入重型 Plan-and-Execute 多节点图**：日常简单查证须保证 1–2 轮低延迟直出；不为简单问题支付固定 Planner 税。

#### 具体实现机制
1. **显式斜杠指令确定性直通（Explicit Slash Dispatch）**
   - 当用户消息以 `/<skill_name>` 开头（如 `/summarize https://...`、`/organize 笔记/a.md`、`/ask ...`）时，服务端在组装首轮请求前**直接同步读取对应 `SKILL.md` 正文挂载至当轮系统区**，省去模型第 1 轮调用 `ark_load_skill` 的一次完整模型往返。
2. **快慢模型双轨路由（Fast / Reasoning Model Split）**
   - **主推理轨（`[model] chat`）**：独占承担用户可见的对话推理与工具编排回环。
   - **后台衍生轨（`[model] extract`，未单独配置时回退至 `chat`）**：承担 `Agent.checkpoint()` 的五段状态提炼、`ark_core/extract.py` 的记忆候选抽取等结构化后台任务，降低主模型配额消耗与后台延迟。
3. **复杂任务内联自规划协议（Inline Step Discipline）**
   - 不建外部 Planner 节点；通过在核心系统提示词与 Skill 中约定：当请求跨越 `≥2` 类动作（如「先查多篇笔记 → 修改文档 → 建待办」）时，模型在第 1 步 `content` 中先用 2–4 行极简短句列出执行步骤再并发发出首批只读工具调用，兼顾可解释性与零额外轮次开销。

---

### 2.2 模块三：工具 / Skill / MCP 表面治理与渐进披露

#### 工具分组模型
将 `ark-agent` 可见工具划分为两级：
- **常驻核心集（Standing Core Tools）**：`ark-core` 的基础笔记与记忆/断点工具（`search`、`read`、`links`、`recall`、`search_memory`、`remember`、`confirm`、`edit`、`forget`、`resume`、`checkpoint`、`threads`、`write`、`patch`、`set_props`、`move`、`undo`、`history`）+ 本地 `ark_load_skill` 与 `ark_enable_toolset`。
- **按需扩展组（On-Demand Toolsets）**：
  - `collect_ext`：`ark-bili`、`ark-article` 及 `collect` 插件工具；
  - `plugin:<name>`：如 `plugin:tasks`（任务创建、拆分、规划、更新、查询）；
  - `mcp:<server>`：用户配置的外部 MCP 服务（如邮件、日历、第三方 API）。

#### 三合一渐进激活机制（当总工具数超过可配置阈值 $T_{\text{tools}}$ 时启用；未超阈值则全量直挂）
1. **确定性信号零轮预挂**：首轮扫描用户输入文本——匹配 URL / `BV` 号自动激活 `collect_ext`；匹配斜杠技能或任务/周期回顾特征词自动激活对应插件组。
2. **Skill 联动激活**：`SKILL.md` frontmatter 支持可选字段 `toolsets: [collect_ext, ...]`；一旦该 Skill 被加载（斜杠直通或调用 `ark_load_skill`），关联工具组自动并入当前会话的已激活集合 `active_toolsets`。
3. **元工具兜底（`ark_enable_toolset`）**：尚未激活的工具组在系统提示词中仅占一行组目录（`组名: 一句话能力范围与工具数`）。长尾场景下模型调用 `ark_enable_toolset(groups=[...])`，下一步立即获得该组完整 JSON Schema。

#### 会话级已加载 Skill 驻留与工具表面打磨
- **Skill 系统区驻留**：`Agent` 实例维护 `loaded_skills: dict[str, str]`。模型首次调用 `ark_load_skill("ask")` 后，其正文写入 `loaded_skills` 并固定渲染在系统提示词的 `Active Skills` 区块，原 `tool` 消息仅保留简短回执 `"Skill 'ask' activated in system context."`——彻底杜绝同一会话重复加载同一 Skill，且不受后续历史工具折叠影响。
- **工具描述消歧与可行动报错（LLM-Agent Surface）**：
  - 明确区分易混工具边界：`search`（查笔记关键词与标题/标签） vs `recall`（按预算同时取记忆与笔记片段） vs `search_memory`（仅查记忆条目）；`patch`（局部替换或改某标题下内容，优先使用） vs `write`（新建或整篇覆写）。
  - 所有 `ToolError` 报错文本必须包含**失败原因 + 下一步合法操作提示**（例如 `patch` 未唯一命中时返回命中次数与建议先 `read` 核对精确行区间）。

---

### 2.3 模块四：结构化上下文管理（审计层与送模视图层解耦）

#### 核心架构：存储保真，视图按预算投影
彻底解耦两份数据：
- **持久审计层（`self.messages` / `TraceRecorder` / `session_store`）**：保留完整原始对话与未折叠的工具输出（受单步安全包络保护），用于轨迹回放、问题定位与评测判分。
- **模型投影视图（`_build_model_conversation(...)`）**：每次调用 `litellm.acompletion` 前动态投影生成，分为三区：

```
┌─────────────────────────────────────────────────────────────┐
│ 区 1 · 系统常驻区（System Standing Block）                   │
│   - 基础行为边界与防幻觉引用规范                             │
│   - 首轮服务端预装配的常驻层（confirmed 记忆 + 断点 + 今日） │
│   - Skill 目录索引 + 未激活工具组一行摘要 + 已激活 Skill 正文│
├─────────────────────────────────────────────────────────────┤
│ 区 2 · 历史折叠区（Aged Turns / Aged Steps）                 │
│   - 用户与助手的自然语言对话保留                             │
│   - 陈旧且超长（> L_fold）的只读工具输出确定性替换为结构存根 │
├─────────────────────────────────────────────────────────────┤
│ 区 3 · 近期活跃窗口（Recent Active Window）                  │
│   - 当前轮最近 W_keep 步内的所有工具输出保持完整未折叠       │
└─────────────────────────────────────────────────────────────┘
```

#### 确定性工具存根折叠（Observation Masking，零额外模型调用）
- 当一条只读工具返回满足「位于过往用户轮次，或距当前步数 `> W_keep`」且「字符长度 `> L_fold`」时，在投影视图中替换为确定性单行/短块存根：
  - 对 `read`：`[已折叠旧读取: read(path="笔记/x.md", range=[1, 120], total_lines=260) · 如需核对原文细节请重新按行区间调用 read]`
  - 对 `search` / `recall`：`[已折叠旧检索: search(query="...") → 命中 K 条: 路径1, 路径2, ...]`
  - 对网页/字幕采集：`[已折叠旧采集素材: article_fetch(url="...") · 标题《...》 · 原长 N 字符]`
- **单步超长结构感知信封（取代硬切 `[:10000]`）**：
  - `read` 工具返回结果显式附带文件总行数与当前展示行号范围；
  - 通用超长文本超过单步上限 $L_{\text{cap}}$ 时，若为合法 JSON 优先按条目数组裁剪并标记 `"truncated": true, "omitted_items": M`；若为纯文本则保留**头部主体 + 尾部收束段 + 中间省略字符/行数说明**，绝不静默丢弃文末结论。

---

### 2.4 模块五：长期记忆抽取与思考断点契约统一

1. **自家 `ark-agent` 首轮服务端预装配常驻层**
   - 会话第 1 轮进入 `run_turn` 时，`Agent` 通过进程内 MCP 自动调用一次 `resume(budget=B_stand)`，并将返回的 `rev` 存入 `self.active_thread_rev` 与 `self.active_thread_slug`：
     - **情况 A（0 个或 1 个活跃话题线程）**：将已确认记忆、当前线程五段断点（若有待合并更新 `pending` 则高亮提示）与插件今日上下文直接格式化注入系统常驻区；模型第 1 轮即可带完整个人背景直接作答或调业务工具。
     - **情况 B（多个活跃话题线程 `candidates`）**：将候选列表（slug、标题、最后更新时间、待合并数）注入系统区，如果用户本轮问题是通用独立问题可直接回答，如果涉及接续某个话题则按协议请用户确认选哪个线程后再调 `resume(thread=...)`。
   - 当轮内若模型或用户主动调用了 `checkpoint` / `undo`，同步刷新 `self.active_thread_rev`。
2. **彻底修复 `Agent.checkpoint()` 契约错位**
   - 模型路由：优先使用 `config.extract_model`（未配置时回退 `config.chat_model`），并使用 `extract` 预算池记账（与 `UsageTracker` 对齐）。
   - 输入瘦身：不再传入 `json.dumps(self.messages)` 原始工具大文本，只传入清洗后的「用户原话 + 助手最终结论 + 发生写入的文件路径摘要 + 原断点五段基线」。
   - 输出强契约：严格校验五段字典键集合 `{"当前假设", "未决问题", "待定决策", "下一步", "已确认"}`（未变化段落可省略），调用 Core `checkpoint` 时显式传入 `base_rev=self.active_thread_rev` 与 `host="ark-agent"`，正确处理返回的 `saved` 或 `pending` 状态。
3. **压低 `excerpt` 抽取噪声**
   - 强化 `ark_core/extract.py` 抽取提示词的负向边界：单次临时任务指令、寒暄、针对某篇外部文章的客观转述**一律返回空数组 `[]`**；仅抽取跨话题长期有效的个人偏好、固定身份背景、明确决策原则与人物/项目关系，追踪「抽取候选确认率 / 驳回率」指标。

---

### 2.5 模块六：知识与数据（无依赖 CJK 加权检索 + 双链一跳邻域）

在不引入任何外部 Embedding 模型或第三方重型分词库的前提下，重写 `ark_core/index.py` 的派生索引结构（版本号写入 `PRAGMA user_version`，升级后首次查询自动毫秒级重建 `.ark/index.db`）：

1. **中英混合轻量分词函数（Zero-Dep CJK Uni+Bigram Tokenizer）**
   - 对拉丁字母/数字/路径段保留完整词元（小写规范化）；
   - 对连续中日韩（CJK）字符序列：
     - 长度 `= 1`：输出单字词元；
     - 长度 `≥ 2`：输出**相邻双字词元（Bigram）+ 单字词元**（例如 `思考断点` → `思考 考断 断点`；`双链` → `双链 双 链`）。这样既彻底解决 FTS5 `trigram` 下所有中文双字词失明的致命缺陷，又无需词典即可稳定切中任意中文术语。
2. **多字段加权 FTS5 表与两级召回排序**
   - 建表将 `title_tok`、`tags_tok`、`path_tok`、`body_tok` 全部设为可索引列（同时保留原始 `path, title, tags, mtime, body` 供精确片段截取），使用 SQLite 原生 `bm25(notes_fts, w_title, w_tags, w_path, w_body)` 打分。
   - **两级查询策略**：
     - **Tier 1（高精度）**：查询词项 `AND` 匹配，按加权 BM25 升序（SQLite BM25 越小越相关）取前 `limit` 条；
     - **Tier 2（高召回回退）**：若 Tier 1 命中数 `< limit` 且查询包含多个词项，补充执行词项 `OR` 匹配，按「命中的独立词项个数降序 → 加权 BM25」排序补齐（去重），消除“用户多打一个修饰词立刻返回 0 条”的脆弱性。
3. **双链一跳邻域指针（1-Hop Graph Pointers）**
   - 在 `search` 与 `recall` 排名前 $K_{\text{top}}$ 的笔记结果上，调用 `links.py` 附带 `related_links` 字段（包含最多 $K_{\text{links}}$ 条直连的 `outgoing` 与 `backlinks` 笔记路径和标题，排除已在本次直接命中列表中的笔记）。
   - **严格预算红线**：`related_links` 只传路径与标题指针，**绝不自动把邻居笔记全文塞进按需检索预算**，防止目录型索引笔记（MOC）冲垮上下文窗口。

---

### 2.6 模块七 & 八：任务执行三道护栏与导航式观察

在 `ark_agent/agent.py` 的 `_run_steps` / `_run_queue` 内落地三项确定性控制机制：

1. **同轮只读工具并发执行（Read-Only Parallelism）**
   - 维护确定性只读免确认工具集合（`search`、`read`、`links`、`recall`、`search_memory`、`threads`、`history`、`tasks_list_tasks`、`tasks_today`、`collect_status` 等）。
   - 当单步 `state.queue` 长度 `> 1` 且队列内**全部**工具均属免确认只读集合时，使用 `asyncio.gather` 并行调用，并严格按原始 `tool_calls` 下标顺序生成 `ark.tool_call` / `ark.tool_result` 事件与 `conversation` 回填消息；一旦队列含任何写工具或需确认工具，保持现有严格串行逻辑不变，确保 Git `operation` 写入顺序与 `ark.pending_action` 暂停恢复语义 100% 兼容。
2. **重复调用熔断与零命中搜索引导（Loop Guard）**
   - `TurnState` 记录本轮已执行的 `(tool_name, canonical_json_args)` 计数表与连续空检索计数：
     - **完全重复只读调用**：同一参数组合在本轮第 2 次出现且期间未发生任何写入工具调用时，直接短路不调底层 MCP，返回结构化纠偏消息：`"[LoopGuard] 本轮已用完全相同的参数调用过该工具，结果已在上方上下文中。请直接基于已有信息作答，或调整查询词/路径区间。"`
     - **连续空检索引导**：连续 $N_{\text{empty}}$ 次检索返回空列表时，在结果后追加提示：`"[SearchHint] 连续未命中：可尝试拆短关键词、用 tags 过滤，或如实告知用户知识库中暂无相关记录。"`
3. **步数上限优雅收尾（Graceful Final Synthesis）**
   - 当回环运行至最后一步（`state.step == self.max_steps`）且仍有未竟趋势时，不再直接抛 `max_steps reached` 错误丢弃前序结果，而是注入一条临时收尾指令并以 `tools=None` 发起最后一次流式生成：要求模型基于目前已获取的全部证据给出阶段性答复、标注出处，并明确列出尚未核实的部分；`TraceRecorder` 记录 `"stop_reason": "max_steps_graceful"`。

---

## 3. 参数化清单与实证标定方法论（拒绝硬编码假设）

所有阈值均收纳至配置结构（`ark.toml` 的 `[context]` / `[agent]` / `[search]` 可选表，未填时取经基准集标定后的默认值），并在 Phase 0–3 中按以下实验方法标定：

| 参数符号 | 配置键（拟） | 初始探测区间（待实测标定） | 标定依据与观测指标 |
| --- | --- | --- | --- |
| $B_{\text{stand}}$ | `context.standing_budget` | `1500` – `4000` tok | 统计真实 Vault 已确认记忆 + 活跃线程断点 + 今日任务长度的 `P95`，确保日常不触发无谓截断且占单轮输入比可控。 |
| $B_{\text{recall}}$ | `context.recall_budget` | `2500` – `8000` tok | 在多跳问答集上扫描 `B_recall` 对端到端 Rubric 通过率与单题 Token 成本的边际收益拐点。 |
| $T_{\text{tools}}$ | `agent.tool_disclosure_threshold` | `12` – `24` 个工具 | 对比全量直挂 vs 按组渐进挂载在复合任务集上的「首轮选准率」与「静态 Schema Token 节省量」。 |
| $W_{\text{keep}}, L_{\text{fold}}$ | `agent.keep_recent_steps`, `agent.fold_char_threshold` | `2–5` 步，`800–3000` 字符 | 观测多轮长文会话的「二次重读率（Re-read Rate，折得太狠会导致模型反复重读同一文件）」与「输入 Token 降幅」，取重读率 `< 5%` 的最小保留窗口。 |
| $L_{\text{cap}}$ | `agent.max_tool_result_chars` | `6000` – `16000` 字符 | 统计真实 Vault 笔记字符数 `P90/P99`，保证 90%+ 常规笔记一次 `read` 完整读完，仅超大采集字幕/长文触发头尾信封。 |
| $(w_t, w_g, w_p, w_b)$ | 检索列权重（内部可调常量） | 标题 `6–12`、标签 `4–8`、路径 `2–5`、正文 `1` | 在离线检索集上网格搜索最大化 `Recall@5` 与 `MRR@5` 的权重组合。 |
| $K_{\text{top}}, K_{\text{links}}$ | 双链附带范围 | 前 `2–5` 条命中，每条最多 `3–8` 个邻居指针 | 验证跨双链多跳题目的二级页面命中率增益。 |
| $S_{\text{max}}$ | `agent.max_steps` | `10` – `25` 步 | 统计正常成功任务在 Trace 中的步数 `P99`（通常 `≤ 8` 步），留足复杂复合任务余量同时截断失控消耗。 |

---

## 4. 双层评测基准与分阶段实施路线图

严格遵循 **「先立尺子测基线 → 单模块改造 → 跑分留档」** 的工程纪律推进：

### Phase 0 · 语料剖析与双层基准集构建（立尺子）
- **交付物**：
  1. `scripts/profile_vault.py`（只读统计脚本：输出指定 Vault 的笔记数、字数/行数 P50/P90/P99、标签与双链度数分布，为第 3 节参数标定提供真实数据分布）；
  2. **离线检索评测集**（`evals/retrieval/`，35–40 条真实查询 → 标准目标笔记路径列表，零模型开销秒级运行，输出 `Recall@5`、`MRR@5`、双字词命中率）；
  3. **端到端 Agent 基准集**（扩展 `evals/cases/` 至 40–50 例，按 6 类场景分层：① 单跳精准问答、② 跨双链多跳推演、③「检索+改写+建任务」复合指令、④ 零命中诚实拒答、⑤ 长文多轮上下文折叠、⑥ 外部不可逆动作确认拦截），跑出改动前的完整 Baseline 报告（通过率、首轮工具选准率、平均输入 Token、平均步数、耗时）。

### Phase 1 · 断点契约修复与首轮常驻层预装配（消硬伤 & 降首响轮次）
- **改动范围**：`ark_agent/agent.py`（`_prepare_messages` 首轮预装配、`/skill` 斜杠直通、`Agent.checkpoint()` 五段字典契约 + `base_rev` + `extract_model` 路由）、`ark_core/extract.py`（抽取负向边界提示词）。
- **验收标准**：`checkpoint` 单元测试覆盖五段合并与过期 `base_rev` 落 `.pending`；普通问答首轮无需额外消耗 `resume` 工具轮次，端到端集平均步数显著下降。

### Phase 2 · CJK 双字词加权检索与双链邻域扩展（提召回率）
- **改动范围**：`ark_core/index.py`（CJK 单双字切分、四列加权 BM25、`AND → OR` 两级回退）、`ark_core/context.py` & `ark_core/links.py`（Top 命中附带 `related_links` 一跳指针）。
- **验收标准**：删掉 `.ark/index.db` 可 100% 自动重建；离线检索集跑完权重网格扫描，锁定最优权重并记录 `Recall@5` 与 `MRR@5` 提升幅度。

### Phase 3 · 工具渐进披露、确定性存根折叠与执行三护栏（提长链稳定性 & 降 Token）
- **改动范围**：`ark_agent/agent.py`（工具分组激活、`ark_enable_toolset`、已加载 Skill 系统区驻留、`_build_model_conversation` 确定性存根折叠、结构感知截断信封、只读并发、`Loop Guard`、`max_steps` 优雅收尾）、`ark_core/*`（工具描述消歧与可行动错误提示）。
- **验收标准**：完成折叠窗口与工具阈值扫描实验；在 40–50 例端到端基准集上输出优化前后的四维对比表（`Pass Rate`、`First-Step Tool Accuracy`、`Avg Input Tokens`、`Avg Steps`），超步硬报错率降至 `0%`。

### Phase 4 · 回归门禁收口与对外工程证据沉淀
- **改动范围**：将离线检索基准并入 `evals/gate.py` 常态门禁；输出一份完整的实验复盘报告（`docs/notes/`），同步更新仓库 `README.md`、个人博客 `/projects/ark-workbench` 指标表以及求职简历中的 Ark 量化战绩。
