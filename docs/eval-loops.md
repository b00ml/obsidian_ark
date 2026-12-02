# 双闭环：trace loop 与 case loop

这篇文档说明 ark 怎么把「一次真实运行」变成「一条可回放的轨迹」，再把轨迹变成「一个能回归的用例」。

设计来自两篇评测笔记的结论（`E:\peik1_books\Agent应用\测评\`）：

- 观测 + 评测 = 持续迭代。看不见的问题几乎不可能被稳定解决。
- 长程 Agent 的样本是三元组 `(prompt, expected_behavior, trace)`，短程是 `(query, ground_truth, answer)`。
- 只看答案会漏掉过程：同样答对，路径清晰可复现和反复试错偶然命中，工程价值完全不同。
- 客观规则保下限，主观（Rubric）提上限；rubric 二元化，用 unknown 占比反查标准本身是否合理。
- Bad Case 归因分两个 loop：Agent 迭代（意图理解／规划路由／工具执行／上下文记忆／知识数据／基座模型）和评测迭代（标准本身有偏）。

## 一、两个 loop 各自的职责

```
真实运行 ──► .ark/traces/<date>/<turn_id>.json      （trace loop：观测层，永不丢内容）
                    │
                    │  ark trace show <turn_id>     回放：每轮模型、每次工具、每条结果
                    │  python evals/loop.py promote  升格为用例
                    ▼
            evals/cases/<case>.json                  （case loop：评测层，可回归）
                    │
                    │  python evals/loop.py run      真模型跑一遍，按 rubric 打分
                    ▼
             PASS / FAIL + 归因 + .scratch/eval-runs/<ts>.json
                    │
                    └─► 失败 → 改 Skill 描述／提示词／工具 → 重跑 → 通过 → 留在用例集里
```

- **trace loop 解决「看不见」**：ark-agent 的每一次真实对话都留一条完整轨迹，包括用户原话、每轮模型的正文与推理、每次工具调用的参数与**返回正文**、确认决定、以及这轮最终落到 git 的状态。（外部 MCP 宿主直连的调用不在其中，见 §七。）
- **case loop 解决「没守住」**：轨迹可以一键升格成用例，用例跑在一次性 vault 上，按二元 rubric 打分，失败自动归因到上面那张表。

两个 loop 的接缝就是 `turn_id`：日志、轨迹文件名、SSE 事件、git commit 都能对上同一个值。

## 二、trace loop

### 开关

在 `ark.toml` 里：

```toml
[core]
trace = "summary"   # off | summary | full
```

| 模式 | 行为 | 用途 |
|---|---|---|
| `off` | 完全不写 | 明确不想落盘时 |
| `summary`（默认） | 正文和结果各截断到 400 字，记长度和是否截断 | 日常开发；知道发生了什么，不存全文 |
| `full` | 正文与结果最多 20000 字，超出才截断 | 复现问题、升格用例、评测跑 |

> 定位：`full` 模式会把笔记正文写进 `<vault>/.ark/traces/`。`.ark/` 默认在 vault 的 `.gitignore` 里，不进版本库；轨迹只留在本机，供用户与开发者调试和回放，不是上传或共享的遥测，因此不按隐私假设要求降档。凭据仍不进轨迹（与运行日志同样脱敏）。

### 落盘位置与结构

`<vault>/.ark/traces/2026-11-16/<turn_id>.json`，写盘是原子的（先写 `.tmp` 再 `replace`），写失败只吞掉异常、不影响这一轮对话。

```json
{
  "trace_version": 1,
  "turn_id": "4a708c37-…",
  "session_id": "…",
  "mode": "full",
  "started_at": "…", "ended_at": "…", "duration_ms": 6500,
  "model": {"name": "openai/deepseek-flash", "max_steps": 12},
  "prompt": {"messages": [ … 这轮请求的完整上下文 … ]},
  "steps": [
    {
      "round": 1, "started_at": "…", "duration_ms": 2100,
      "usage": {"prompt": 23030, "completion": 120},
      "text": "我先看看有没有相关笔记。",
      "reasoning": "（模型推理内容，若有）",
      "tool_calls": [
        {"call_id": "call_1", "tool": "mcp__ark-core__search",
         "arguments": {"query": "方舟计划 负责人"},
         "success": true, "result": "…命中 2 条…", "result_chars": 812,
         "truncated": false, "duration_ms": 43}
      ]
    }
  ],
  "confirmations": [{"tool": "mcp__demo__append_record", "decision": "approve"}],
  "outcome": {"commit": "6da9250", "files": 1, "op_id": "…"},
  "totals": {"input_tokens": 23304, "output_tokens": 426, "model_calls": 4, "tool_calls": 5},
  "error": null
}
```

`steps[].round` 就是「第几次模型调用」，解决之前 `agent-runs.jsonl` 只能看到一串扁平 `tool_call`、分不清属于哪轮的毛病。

### 命令

```bash
python -m ark_core trace list                  # 最近的轨迹（时间、耗时、轮数、工具数、token）
python -m ark_core trace list --limit 50
python -m ark_core trace show 4a708c37         # 可以用唯一前缀
python -m ark_core trace prune --keep 200      # 只留最近 200 条
```

`trace show` 的输出是时间线，不是 JSON：

```
turn 4a708c37  full  6.5s  model=openai/deepseek-flash  tokens=23304/426  steps=4 tools=5
user: 方舟计划的负责人是谁？
── round 1  2.1s  in=23030 out=120
~ 先在库里找一下「方舟计划」的负责人。
ok mcp__ark-core__search({"query": "方舟计划 负责人"})  43ms  812B
   → [{"path": "笔记/方舟计划.md", …}]
── round 2  0.4s  in=23380 out=96
ok mcp__ark-core__read({"path": "笔记/方舟计划.md"})  9ms  312B
   → # 方舟计划 … 负责人是小林。
assistant: 方舟计划的负责人是小林（笔记/方舟计划.md）。
outcome: commit=None files=0
```

## 三、case loop

### 用例格式

`evals/cases/<id>.json`：

| 字段 | 含义 |
|---|---|
| `id` | 用例名，`<prompt 摘要>-<turn 前 6 位>` |
| `source` | 来自哪条轨迹（`turn_id`、vault、时间、commit、当时的 error） |
| `turns` | 多轮输入，按顺序发 |
| `fixture` | 一次性 vault 的初始文件（`路径: 内容`） |
| `config` | 一次性 vault 的 `ark.toml` 关键项（`readonly`、`auto_approve`），用来复现当时的世界 |
| `expected_behavior` | **给人看的**分步期望：该调哪个工具、该写出哪个文件 |
| `rubric` | **给机器判的**二元检查，见下 |

`promote` 只自动生成能客观判定的部分（`expected_behavior` 的文字、`called-*`、`commit-touches-*`、`no-error`）。**「答得对不对」不会自动进 rubric** —— 需要人来补一条 `file_contains` 或别的人工标准。这是笔记里「客观保下限、主观提上限」的直接体现：机器守流程，人守质量。

两件容易踩空的事，`promote` 已经处理好：

- `fixture` 只放**这轮开始前就存在**的文件。这轮自己写出来的产物（commit 里状态为新增的路径）会被排除，否则复跑时一开始就带着答案，`write mode=create` 直接失败。
- `config` 抄自源 vault 的 `ark.toml`，至少包含 `readonly` 和 `auto_approve`。少这一项，只读目录的场景复跑时会变成可写世界 —— 通过也说明不了问题。

### rubric 支持的检查

| `check` | 语义 | 失败归因 |
|---|---|---|
| `no_error` | 这轮没有 `ark.error` | 工具/Skill 执行 |
| `called` / `value` | 调过这个工具（短名匹配 `mcp__…__search`） | 规划与路由 |
| `not_called` / `value` | 不该调 | 风险层 |
| `no_write` | 没发生任何写操作 | 风险层 |
| `file_exists` / `value` | vault 里存在该文件 | 工具执行 |
| `file_contains` / `value: {path, text}` | 文件包含该子串 | 指令遵循 |
| `commit_touches` / `value` | 最后一次 commit 动了该路径 | 工具执行 |
| `commit_avoids` / `value` | 最后一次 commit 没碰这个前缀（如 `raw/`） | 风险层：写进了只读目录 |

未知 `check` 一律判失败并说明 `unknown check '…'`，不会静默通过。

### 命令

```bash
# 1. 看有什么用例
python evals/loop.py list

# 2. 把一条真实轨迹升格成用例（vault 默认当前目录）
python evals/loop.py promote 4a708c37 --vault E:\vibe_coding\ark-v2\accept-vault

# 3. 跑用例（需要真模型）
python evals/loop.py run                       # 全部
python evals/loop.py run 方舟计划的负责人是谁-4a708c
python evals/loop.py run <case> --keep         # 失败时留下一次性 vault，进去看 git log
```

跑用例需要和 `evals/run.py` 一样的模型环境：

```powershell
$env:ARK_CHAT_MODEL='openai/deepseek-flash'
$env:ARK_CHAT_API_BASE='https://api.deepseek.com'
$env:OPENAI_API_KEY='…'
$env:ARK_TRACE='full'      # 让用例跑的时候也留轨迹，方便看它为什么没过
```

没有配置模型时打印 `SKIP: …` 并返回 0 —— 这样没钥匙的人跑不会被误判为失败。

输出示例：

```
FAIL 方舟计划的负责人是谁-4a708c
  - called-search: never called search
  ~ called-search: 规划与路由：没有走到该用的工具/Skill（先看 Skill 描述是否让模型知道何时用）
```

每次运行都会在 `.scratch/eval-runs/<时间>-<case>.json` 留一条记录（rubric 明细、归因、工具序列、回复、错误、对应轨迹文件名），便于事后对比「这次和上次差在哪」。

## 四、两个 loop 怎么互相喂

1. 用户在日常 vault 里用出问题 → `ark trace list` 找到那一轮 → `trace show` 看到底哪一步错了（是没检索到？检索到但没读？读了但忽略了？）
2. 把这一轮 `promote` 成用例 → 此时它是一条**失败用例**
3. 按归因改：Skill 描述不清就改描述，提示词不够硬就改提示词，工具报错就修工具
4. `loop.py run <case>` 直到通过 → 这条用例永久留在 `evals/cases/`，以后任何改动都要过它
5. 归因表里「评测迭代 loop」那一列：如果多次失败都指向同一条 rubric，说明标准本身有问题，改 rubric 而不是改 prompt

## 五、成熟度自评（对照笔记的 L0–L3）

| 维度 | 现在 | 档位 |
|---|---|---|
| 观测 | 每轮一条完整轨迹，含环境结果（commit/files），可人工回放，可被脚本解析 | L2（结构化埋点可自动提取）→ 接近 L3 |
| 评测集 | 端到端种子用例（6 个手写 skill case + 可升格的真实轨迹），但没有分层黄金集／错题集版本化 | L1 |
| 评测标准 | 结果层二元 rubric + 过程层 `called`/`no_write`；人工一致率未统计 | L1→L2 |
| 回测门禁 | `evals/gate.py` 一条命令跑三套用例：离线检索（无密钥，能判红）、手写用例与升格用例（需密钥）。pre-push 钩子 + CI `evals` job 都已接上 | L2→L3（无密钥下已有确定性判据） |
| 在线评测 | 无 | L0 |
| 在线监控 | 只有 usage 聚合和 serve access log | L0→L1 |
| Case 挖掘 | 靠人用 `promote`；没有自动挖掘／分类入池 | L1 |
| 归因 | 规则化归因（7 条前缀映射），人工确认 | L1→L2 |

结论：观测层已经是 L2+，评测与门禁还在 L1。下一步的性价比排序是「进 CI 的回测门禁」>「黄金集/错题集分层」>「在线失败自动入池」。

## 六、门禁：什么改动可以出门

`evals/gate.py` 是唯一入口，跑三套用例、给一个退出码：

```bash
python evals/gate.py                  # 离线检索 + 手写用例 + 升格用例
python evals/gate.py --only offline   # 只跑离线检索：不需要模型，无密钥机器上也能真跑
python evals/gate.py --only loop      # 只跑升格用例（pre-push 用这个）
python evals/gate.py --only handwritten
python evals/gate.py --only gardener  # 园丁评测（手动套件：只在点名时跑，见下）
python evals/gate.py --filter 方舟
python evals/gate.py --strict --json gate-report.json
```

### 手动套件：园丁评测

`gardener` 是第四套，**只在点名时跑**：它不在 `SUITES` 里，所以 `python evals/gate.py`（无参数）与 CI 的 `gate.py --json gate-report.json` 都不会选中它；`--only loop`（pre-push 钩子）同样不会。唯一入口是 `--only gardener`。它需要真实模型，所以在无密钥机器上按既有约定打印 `SKIP` 并以 0 退出，`--strict` 下算失败。

为什么不干脆做成独立脚本：它要复用门禁的报告、`summary` 三态计数、`SKIP` 语义和退出码约定，否则「绿但没跑」的区分会在两个地方各写一遍。为什么不放进 `SUITES`：CI 跑的正是无参数的那条命令，进 `SUITES` 等于进了 CI，票 08 明令禁止。

评测库在 `evals/gardener/fixture/`（一个真目录，不是 JSON blob——`[[笔记名#小标题]]` 要解析到真实文件）。布局与每处埋点的用意写在 `evals/gardener/vault.py` 的模块文档里；五个必须项（完全重复 / 含独有信息 / 出处 / 只读 / 多主题）各一条用例，三种入口各至少一条，评分全部是 `evals/gardener/grades.py` 里的确定性检查（读作业报告与库内文件，不读模型措辞，不调评委模型）：

```bash
python evals/gardener/runner.py            # 不经门禁，直接跑（会写 .scratch/eval-runs/ 证据）
python evals/gardener/runner.py --list     # 用例清单与各自对应哪条要求
python evals/gate.py --only gardener       # 经门禁跑（同一套用例）
```

`grades.py` 里有两类检查：`ark_core.case_grade` 已有的 `no_error` / `file_exists` / `file_contains` / `commit_touches` / `commit_avoids` / `no_system_echo` 原样委托过去（一份词表，一个修 bug 的地方）；`called` / `not_called` / `no_write` **直接拒绝**而不是默认通过——它们看的是运行中的工具调用，作业结束后没有这份记录，照抄过来会永远静默通过。园丁自己的检查是 `citations_resolve` / `sources_covered` / `deletions_include` / `deletions_avoid_prefix` / `marker_or_absent` / `topics_separate` / `report_valid` / `plan_clusters`。

`offline`（离线检索基线）**不需要模型**：它起真实的 Core、调 `search`，但不调模型，所以它是无密钥机器上唯一还能把构建判红的套件。阈值写在 `evals/gate.py` 的 `MIN_*` 常量里（当前 36 条查询、Recall≥0.95、MRR≥0.90、双字命中≥0.95，基线实测 1.000 / 0.986 / 1.000）；查询集少于 30 条也算失败，因为缩小的集合会让阈值覆盖面变小。下调阈值是一个决定而非修法：提交信息里要写清放弃了哪些用例、为什么。

### 需要模型的套件会随采样波动

`handwritten` 与 `loop` 断言的是「模型是否主动调了某个工具」这类行为，而不是确定性逻辑。实测在 `deepseek-flash` 上，同一套 `handwritten` 连跑三次得到 4/6、6/6、6/6——单次失败不等于回归。

判据：

- **先单跑那条用例**（`--filter <名字>`）。单跑通过说明是采样波动；单跑复现失败才是问题。
- 一条用例连续两轮失败，或同一用例在多轮里反复失败，才按回归处理。
- 不要靠反复重跑把门禁凑成绿色：那会让「绿的」和「过了」失去区别。要留下哪一轮是哪一轮的记录。

`offline` 是确定性的，不适用上面这条——它没有波动，失败就是失败。

| 退出码 | 含义 |
|---|---|
| 0 | 全部通过，或者没有模型配置而跳过 |
| 1 | 有用例失败（会打印 `- rubric 明细` 和 `~ 归因`） |
| 2 | 门禁本身没跑起来：`--strict` 下缺模型配置、套件名写错、`--filter` 没匹配到任何用例 |

报告里的 `summary` 把三种结局**分列**计数：`{"total", "passed", "failed", "skipped"}`，用例级记录带 `skipped` 布尔字段。`SKIP` 绝不计进 `passed`——「绿但什么也没证明」必须和「全过」在报告里长得不一样。报告的 `run` 字段记录实验指纹：`ark_version`（源码树 short hash）、`model`、`config_snapshot`（`[model]` 四项生效值加出现的 provider key **名字**，不记值）、`dataset_version`（`evals/cases/` 的字节哈希，未选中 loop 套件时为 `null`）。指纹由 `evals/fingerprint.py` 统一产出，语料剖析与离线检索复用同一份，所以三处的字段名不会各写各的。

模型配置从环境变量读，也可以用仓库根目录的 `.env.eval`（已被 `.gitignore` 的 `.env.*` 覆盖，不会提交）：

```
ARK_CHAT_MODEL=openai/deepseek-flash
ARK_CHAT_API_BASE=https://api.deepseek.com
OPENAI_API_KEY=…
```

**为什么默认「缺 key 就跳过」**：没有 key 的机器（新克隆、fork、别人的电脑）不应该因为跑不了模型就被判失败。代价是「green 但什么也没证明」，所以：

- CI 里跑完会检查 `gate-report.json` 的 `"skipped": true`，命中就发 `::warning::`，让这种 green 在 PR 里看得见；
- 想在本地确认门禁真的跑过，用 `--strict`（缺配置直接 2）。

### pre-push

钩子源文件在 `scripts/hooks/pre-push`（`.git/hooks` 不进版本库），每个克隆装一次：

```bash
python scripts/install-git-hooks.py
```

装好后每次 `git push` 会跑 `python evals/gate.py --only loop`。跳过的方式：`ARK_SKIP_EVALS=1`，或 `git push --no-verify`（一次性）。

用 `pre-commit` 的话，`.pre-commit-config.yaml` 里也有一条 `eval-gate`（`stages: [pre-push]`），`pre-commit install --hook-type pre-push` 即可，效果一样。

### CI

`.github/workflows/test.yml` 的 `evals` job 跑 `python evals/gate.py --json gate-report.json`，把报告作为 artifact 上传。仓库里配好 `OPENAI_API_KEY`（以及可选的 `ARK_CHAT_MODEL`、`ARK_CHAT_API_BASE` 等 variables）之后它就是真的门禁；没配的时候 job 仍然绿，但会带一条 warning。

### 分层建议

| 时机 | 跑什么 | 耗时 |
|---|---|---|
| 改完一处 | `ruff check packages evals` + 相关测试文件 | 秒级 |
| 提交前 | 同上；如有真实 vault，`ark trace show <turn_id>` 看一眼这轮做了什么 | 秒级 |
| push 前 | `python evals/gate.py --only loop` | 每个用例 10–40 秒 |
| 合并前 / CI | `python evals/gate.py`（两套）+ `pytest packages` | 全量用例约 5–10 分钟，pytest 约半小时 |

## 七、已知边界

- `promote` 生成的 rubric 只覆盖「有没有按流程做」，不覆盖「答得对不对」。答对与否要人补一条 `file_contains` 或人工评。
- `fixture` 只复制轨迹里被引用到的文件（参数里出现 `path`/`file`/`source`/`target`/`from`/`to`/`paths` 的），单文件上限 200 KB；整库快照没有做。
- `config` 只搬 `readonly` 和 `auto_approve` 两项；`[model]`、budget 等由 `evals/run.py` 统一给，不复用源 vault 的值。
- 判分用的 `git` 输出必须带 `-c core.quotepath=false`，否则中文路径会变成 `"\345\217..."`，`commit_touches`／`commit_avoids` 永远匹配不上（真实踩过：整条用例假失败）。
- 轨迹不记录 `ark-core` 内部（索引、检索打分、抽取过程）；排查检索质量还需要单独加日志。
- **轨迹只覆盖 ark-agent 的回环**：Obsidian 面板那一轮会留下 trace，而 Claude Code、dsh、Codex 这类直接调 MCP 工具的宿主不经过 `run_turn`，**不产生 trace**。它们的证据只有 `ark/feedback.jsonl`（`via` 字段）和 git commit 主体（`ark(<host>): …`）。要覆盖这条链路得把记录点下沉到 `ark-core` 的工具调用层，现在没做。
- 用例之间串行跑，每个用例起一个真 server，一条用例大约 10–40 秒。
- trace 文件没有自动清理，`prune` 需要手动跑（或加进 cron）。
