# 测试

## 命令

在仓库根目录通过 uv 运行后端全量。`--all-packages` 加载 workspace 内的扩展及测试依赖。本机用 4 个 worker 建立可比较的基线，`-n` 由命令显式指定。

```bash
python -m uv run --all-packages --group dev python -m pytest packages -n 4
```

- **所有 pytest 命令都在仓库根执行**。在 `packages/<pkg>` 目录里跑，pytest 会拿那个目录当 `rootdir`，`packages/ark-core/tests/...` 这类路径直接解析失败（报 `file or directory not found`）；这不是路径写错，是工作目录错了。
- Windows PowerShell 运行前可设置 `$env:PYTHONUTF8 = '1'`，让 Python 子进程的中文 stdout 与测试端的 UTF-8 解码一致。
- 改动一处时，将 `packages` 换成相关文件或用例。全量剖析时追加 `--durations=30`，测量已同步依赖的工作树，避免将首次下载和安装算进测试耗时。
- 测试 ark-bili 的真实转写依赖时，额外同步可选依赖：`python -m uv sync --all-packages --group dev --extra transcribe`。不要改用 `uv sync --package ark-bili ...`：它会裁掉环境中其他 workspace 包，导致 serve 无法启动。**反过来也要注意**：不带 `--extra transcribe` 的 `uv sync` 会把转写依赖（`numpy`、`onnxruntime`、`yt-dlp` 等）从环境里移除，之后跑 ark-bili 会走"依赖不可用"的分支。改完 `pyproject.toml` 需要重新同步时，带上这个 extra。
- pytest 若显示 `no tests ran in 0.00s` 并以退出码 4 结束，先核对测试文件路径；不要让管道或 `;` 后续命令掩盖 pytest 的退出码。
- **管道会吞 pytest 的最终计数行**：本机 git-bash 下 `pytest ... | tail` 的输出常停在 warnings 段，最后的 `N passed, M skipped` 一行缺失，而进度点与 warnings 都完整。判定全量结果用 pytest 自身的退出码加落盘完整日志（`pytest ... > gate.log 2>&1`），不要靠 `| tail` 截取后找计数行；真实踩过：一次全量为此重跑。
- **`.pytest_cache` 的 `lastfailed` 是化石**：`addopts` 带 `-p no:cacheprovider`，缓存永不更新；残留条目（包括"整个文件级"的条目）来自禁用前的旧运行，且文件级条目不会被后续全绿运行清除。判定当前是否有失败只看退出码与本次日志，不看缓存。

## Windows 全量基线（2026-11-30）

本轮收口实测 **451.92 秒，1529 通过、4 跳过、0 失败**。四条跳过均因 Windows 创建符号链接权限不足。此次保留 3000 篇查询的两道性能门槛及完整路径矩阵。按 2026-11-30 的决定，5 分钟目标搁置，Spec 3b 可从此基线开始。

同一台机器用 `-n 4 --durations=30` 记录全量。规格里改造前的历史基线约为 40–45 分钟。Ticket 04 前一轮直接基线（`d44b8c3`）为 625.31 秒，1528 通过、4 跳过、1 失败。Ticket 04 的全量剖析为 **517.27 秒（8 分 37.27 秒）**，**1529 通过、4 跳过、0 失败**。四个跳过来自 Windows 符号链接权限限制。相比直接基线减少 108.04 秒（17.3%），距 300 秒目标还有 217.27 秒。

以下是此前 517.27 秒运行的 Top 10。这里记录 pytest 的单用例阶段耗时，并行运行时不能用这些耗时相加推算总耗时。

| 秒 | 测试文件 | 用例 |
| ---: | --- | --- |
| 65.33 | `ark-core/tests/test_query_notes_benchmark.py` | `test_query_notes_stays_interactive_on_3000_notes` |
| 30.43 | `ark-core/tests/test_path_guard_all_tools.py` | `test_every_path_parameter_refuses_ark_own_files` |
| 25.37 | `ark-agent/tests/test_collect_background_transcription_serve.py` | `test_restart_settles_an_interrupted_claim_without_overwriting_a_note[before-note]` |
| 18.87 | `ark-agent/tests/test_collect_retry_serve.py` | `test_bili_pending_retry_after_extension_restart_restarts_the_lost_job` |
| 17.86 | `ark-agent/tests/test_collect_background_transcription_serve.py` | `test_late_lost_job_cannot_overwrite_successful_manual_retry` |
| 16.72 | `ark-agent/tests/test_collect_background_transcription_serve.py` | `test_restart_settles_an_interrupted_claim_without_overwriting_a_note[after-note]` |
| 13.95 | `ark-bili/tests/test_credentials.py` | `test_credentials_never_appear_in_tool_results_or_the_log` |
| 13.80 | `ark-agent/tests/test_collect_background_transcription_serve.py` | `test_scheduler_continues_done_job_once_without_a_page` |
| 13.61 | `ark-core/tests/test_extract.py` | `test_at_most_fifteen_newest_rejected_examples_are_injected` |
| 13.22 | `ark-agent/tests/test_collect_retry_serve.py` | `test_bili_pending_retry_after_transcription_completes_links_one_note` |

3000 篇笔记基准的总耗时包含建库，SQL 中位数 20 ms 和 warm 查询中位数 150 ms 两道门槛只计查询。两次测量共用一份真实索引。其余热点主要覆盖路径拒绝、转写及重启恢复、凭据脱敏等独立行为。

## Serve 夹具

- `ark-core` 的 `start_ark` / `ark_server` 和 `ark-agent` 的 `start_serve` 默认在同进程后台线程启动真实 Uvicorn。它们与 `ark serve` 共用 `ServerRuntime`，经过真实 HTTP/MCP、认证中间件和插件生命周期。每个 pytest worker 预提交一份 Git 模板，每条用例从模板复制独立 vault，并使用随机端口。服务停止时还原环境变量、清理该 vault 的操作状态并释放端口和实例锁。
- 用 `start_ark_subprocess` / `start_serve_subprocess` 验证 CLI 入口、进程互斥、强制终止、子进程树清理和依赖子进程环境的扩展行为。通过 `files=` 提供 vault 内的 `.py` 替身时，夹具也会切换到子进程，使模块能从 vault 工作目录解析。
- 默认使用真实调度时钟。需要跨 cron 边界时，用 `start_serve(clock=...)` 通过 `Scheduler(clock=..., sleep=...)` 注入控制器。先等调度器注册睡眠，推进后等业务产物或提交落地，再推进下一步。

```python
from datetime import datetime, timezone

from virtual_clock import VirtualClock

clock = VirtualClock(datetime(2026, 11, 29, 12, tzinfo=timezone.utc))
server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', clock=clock)
clock.wait_for_sleepers()
clock.advance(minutes=1)
```

- 模拟服务停机跨过触发点时，依次执行 `server.stop()`、`clock.advance_to(boot_time)` 和 `server.restart()`，让停机结算使用旧时刻，启动补跑使用新时刻。一次大跳跃不会逐个重放跨过的 cron 边界。要验证多次静默扫描，应分别跨过各个边界。
- 真正的子进程测试通过子进程时钟夹具推进时间，例如强制终止补跑和 collect 后台续跑。终止用例会让任务保持运行直到进程被杀，测试无需等完整的挂起时间。

## 静态检查

```bash
python -m uv run --all-packages --group dev ruff check packages plugins evals
python scripts/check_subprocess_encoding.py
python scripts/check_preact_isolation.py
python scripts/check_button_cascade.py
python -m uv run --all-packages --group dev python -m pytest packages/ark-core/tests/test_docs_clean.py
```

`check_button_cascade.py` 挡住一类只在真机上才暴露的缺陷：按钮样式写在裸类上会被 Obsidian 的 `button:not(.clickable-icon)` 盖掉（高度固定为 30px、填充被覆盖）。`DESIGN.md` §4 用文字写过这条，但 Spec 3a/3b 期间同类缺陷仍然上线三次（`.ark-btn`、`.ark-ctx-chip`、`.ark-filter-chip`），每次都是靠手跑 Chromium 量出来才发现——所以改成机器检查：裸类只要声明了 `height`/`padding`/`background` 等宿主也声明的属性，就必须有 `button.<class>` 同级重申。

ruff 的规则在根 `pyproject.toml` 的 `[tool.ruff.lint]`（未用的导入和变量、重复定义、常见 bug 模式）。CI 的 `lint` 任务和 `.pre-commit-config.yaml` 跑上面两条。提交前先跑它们，比等全量测试快得多。

**编码这一条只在本机才会暴露**：读子进程输出时若写 `text=True` 而不给 `encoding`，Python 用**本机 locale** 解码。这台机器是 GBK，而 git、yt-dlp、`ark` 自己都会打印中文路径和标题——解码会在合法输出上抛 `UnicodeDecodeError`，且往往不被任何 `except` 捕获。同一个调用在 Linux CI 上通过，所以它只在 Windows 开发机炸。

真实案例：`ark_bili/asr.py` 用 `text=True` 读 yt-dlp 的 stderr，而它会把视频标题写进去；一次下载成功会变成"下载失败"的报错。

规则：读子进程输出一律给 `encoding="utf-8"`；输出是第三方诊断信息、只需要其中一行时再加 `errors="replace"`。`packages/ark-core/tests/test_subprocess_encoding.py` 另用 5 条用例钉住检查器本身——包括它必须忽略 `server.call(text=…)` 这类工具调用。

## 改文档

- 文档里的 Windows 路径含反斜杠。用 Python 改 Markdown 时用原始字符串（r 前缀），或直接用编辑工具；普通字符串会把反斜杠加 v、反斜杠加 a 变成控制字符，悄悄写坏文件。
- `test_docs_clean.py` 检查 README、GLOSSARY、`docs/`、`examples/`、`skills/` 下的 Markdown 没有 ASCII 控制字符。

## 约定

- 测试只通过 MCP 工具和 vault 文件、`git log` 观察结果，不导入 `ark_core` 内部。
- 夹具在 `packages/ark-core/tests/conftest.py`：`ark_server`（`.call`、`.text`、`.tools`、`.vault`、`.token`）和 `start_ark`（可传 `core_toml`，追加在 ark.toml 的 `[core]` 表之后；可传 `env`，追加到知识库的 `.env`，`ark serve` 启动时读入环境变量，例如 `start_ark(core_toml=toml, env=ENV)`）。
- 记忆抽取的测试用 `fake_model` 夹具：测试进程里的假 OpenAI 兼容端点（`FakeModel`）。把 `extract_api_base` 指向它的 `.api_base`；`.content` 是模型的回复（`.reply_with(候选列表)` 按抽取格式 `{text, kind, quote}` 生成），`.status` 设成 HTTP 错误码时返回错误，`.hang` 为真时一直不回答，`.tokens` 是它报告的用量，`.requests` 记录 Core 发来的每次请求（`headers`、`body`）。
- 环境变量 `ARK_EXTRACT_TIMEOUT_SECONDS` 仅用于测试：缩短抽取调用的超时（默认 30 秒），让假模型挂起的用例不必等满。通过 `start_ark(env=...)` 传入。
- 环境变量 `ARK_AGENT_PENDING_EXPIRY_SECONDS` 仅用于测试：缩短待确认写操作的过期时间（默认 900 秒，即 15 分钟），让过期用例不必等满。在 `start_serve(env=...)` 里传入；过期后该操作里已有的写入会被提交成一个快照，再决定该 id 返回 409。
- 环境变量 `ARK_PLUGIN_LLM_TIMEOUT_SECONDS` 仅用于测试：缩短插件 `ctx.llm` 模型调用的超时（默认 60 秒），让插件模型挂起的用例不必等满。在 `start_serve(env=...)` 里传入，见 `packages/ark-agent/tests/test_tasks_plan_serve.py`。
- 环境变量 `ARK_CLOCK_BASE` 仅用于测试：设为 ISO 时间戳后，调度器与插件上下文的时钟从该时刻起按真实速度推进（而不是墙钟），让跨日/临界时刻场景不必等到真实午夜。生产不设置它；`start_serve(env=...)` 传入，遗留用法见 `packages/ark-agent/tests/test_reviews_serve.py`。新的同进程边界测试使用上述 `VirtualClock`。调度时间计算的纯逻辑用注入时钟，见 `test_scheduling_logic.py`。
- `test_path_guard_all_tools.py` 对服务器发布的每个工具的每个路径参数（`path`、`src`、`dst`）尝试隐藏路径。新增带路径参数的工具会被自动覆盖；新增没有路径参数的工具要把名字加进该文件的 `NO_PATH_PARAMS`，否则测试失败。
- 自带 Agent 自己的本地元工具（`ark_load_skill`、`ark_enable_toolset`、`ark_plan`）不走 MCP 发布，因此不在 `test_mcp_contract.py` 的枚举范围内；它们的契约与 schema 由 `packages/ark-agent/tests/test_toolsets.py` 覆盖。新增本地元工具时同步这两处：`ark_agent.confirmation.LOCAL_TOOLS` 与 `ark_agent.toolsets.META_TOOL_NAMES`。
- **本进程工具分三桶，别混**：`LOCAL_TOOLS`（元工具，常驻且永不并发——`_parallel_batch` 视其为"本步就答"）、`META_TOOL_NAMES`（同上，常驻名单）、以及 `INPROCESS_TOOLS`（本进程发布但**按需挂载**的工具，如批注读写；不在前两张表里，否则会把一次普通 `read` 无谓串行化）。`AGENT_TOOLS` 是前两桶的并集，供 `side_effect_of` 判副作用。第三桶的"永不禁用即挂载"由发布方在 disclosure 里声明 `on_demand: true`，Agent 侧不维护组名清单——新增按需组只需在它的 `DISCLOSURE` 里加这个键。
- 渐进披露与 Skill 驻留分两层测：`packages/ark-agent/tests/test_toolsets.py` 测纯规则（组归属、激活、可用性、摘要行），`test_toolsets_serve.py` 用真实 `ark serve` + `FakeModel` 测黑盒行为（阈值两侧的挂载、URL/斜杠预挂、`metadata.ark_toolsets` 联动、`ark_enable_toolset` 跨步刷新、执行期复核、Skill 正文驻留与去重）。这些用例通过 `[agent] tool_disclosure_threshold` 把阈值压小，不需要堆几十个工具。
- 工具超时用例把 `[agent] tool_timeout_seconds` 设成 1 秒（`start_serve(toml=...)`），再让被测工具真的卡住：外部 `mcp.json` 假服务用 `create_fake_server(..., sleep={"工具名": 秒})` 在收到请求后停顿，插件工具则在 `ctx.tools` 里先写库再 `asyncio.sleep`。这样"请求已发出、结果不知道"是真实发生的，而不是被 mock 出来的。见 `packages/ark-agent/tests/test_tool_timeout_serve.py`。
- 并发与护栏分两层测：`packages/ark-agent/tests/test_guard.py` 测 `ark_agent.guard.LoopGuard` 的纯规则（规范化参数匹配、失败/折叠后允许重读、写入后失效、空检索计数），`test_parallel_guard_serve.py` 用真实 `ark serve` + `FakeModel` + 记录起止的插件工具测黑盒行为。**并发不靠墙钟断言**：插件工具在 `asyncio.sleep` 前后各写一行 `start:` / `end:` 到调用日志，断言"所有 start 都在第一个 end 之前"（并发）或"start/end 严格交替"（串行）；serve 子进程的启动与 LiteLLM 取价目表会让整体耗时抖动几秒，按秒比较必然假失败。步数上限用 `[agent] max_steps` 压到 2，预算不足的场景用 `[budget.agent] session_tokens` 卡住，两步的 usage 由 `FakeModel` 脚本显式给。

## 扩展包：stdio 子进程 + 假上游

ark-bili 这类采集扩展没有常驻服务，测试夹具在 `packages/ark-testkit`（独立包，各扩展包的 dev 依赖）：

- `FakeUpstream`：测试进程里的假 HTTP 服务，监听 127.0.0.1 的随机端口。`.url` 是根地址；`.route(path, Response.json(...) | Response.html(...) | Response.redirect(...) | 函数)` 登记响应，函数收到 `Request`（`.path`、`.query`、小写键的 `.headers`）；`.requests` 按顺序记录收到的请求，可断言扩展发了什么、没发什么。
- `StdioExtension(command, env, log)`：每次 `.call(tool, **args)` 拉起一个新的扩展子进程，经 MCP stdio 客户端调用并返回 `CallToolResult`；`.text(...)` 要求不是错误并返回文本；`.tools()` 列出工具；`.session()` 是上下文管理器，在块内保持同一个扩展进程，用于测只存在进程内存里的状态（如转写任务）；`.log_text` 是扩展 stderr 日志，用来断言日志里没有凭据。

`ark-core` 里的 `tests/test_extensions.py` 测 Core 对扩展的转发：用 `start_ark(core_toml='extensions = ["ark-article"]
', env=...)` 起真的 `ark serve`，让它拉起扩展，断言工具出现在 Core 的工具列表里、能被调用、扩展读不到 Core 的密钥、起不来的扩展被跳过。上游同样用 `FakeUpstream`，通过 `.env` 里的 `ARK_ARTICLE_UPSTREAM` 传给扩展。

每个扩展包在自己的 `tests/` 下写两样东西：一个 `fake_<服务>.py`（用 `FakeUpstream.route` 装上该服务的固定响应，一个场景一个标识）和一个 `conftest.py`（`upstream` 夹具启动假服务，`start_<扩展>` 夹具用 `sys.executable -m <模块>` 加指向 `upstream.url` 的环境变量拉起扩展）。ark-bili 的见 `packages/ark-bili/tests/`，ark-article（票 09）照此复用。

- 环境变量只传测试需要的，扩展不会读到开发机上的真实凭据。
- ark-bili 的上游根地址用 `ARK_BILI_UPSTREAM` 覆盖，仅用于测试，默认是真实地址。ark-article 同理用 `ARK_ARTICLE_UPSTREAM`：设置后所有文章都从这个根地址取，路径沿用传入链接的路径（`tests/fake_article.py`）。
- ark-bili 用 bilibili-api-python 17.4.2 的 WBI 签名工具（私有函数 `_enc_wbi` 和表 `OE`，已固定版本），因为该库写死了 `api.bilibili.com`，所有请求改由 httpx 发往可覆盖的根地址。升级该库时先跑 `packages/ark-bili`。
- ark-bili 的本地转写（`bili_transcribe_start/status`）自动测试从不下载模型、不跑 yt-dlp：`start_bili(transcriber=True)` 用环境变量 `ARK_BILI_TRANSCRIBER=fake_transcriber:transcribe`（仅用于测试）把真实流水线换成 `tests/fake_transcriber.py`，它等 `gate` 夹具的 `gate.open()` 才返回，所以测试能在任务运行中查进度。可选依赖（`transcribe` 组）不在 `--all-packages` 里，缺依赖时的“不可用”测试用 `skipif` 在装了依赖的环境里跳过。真实转写只做一次手工验证。

### 扩展故障矩阵与子进程替身

`packages/ark-core/tests/test_extensions_faults.py` 是 Core 内置扩展的故障矩阵，`packages/ark-agent/tests/test_external_mcp_lifecycle_serve.py` 是外部 `mcp.json` 的生命周期与断管矩阵。两者分别用 `start_ark_subprocess` / `start_serve_subprocess` 起真实服务子进程，**替身子进程自己写 PID**，所以「是不是同一个进程」「进程确实退出了」是断言而不是猜测。

- **假扩展模块放在知识库根目录**：`start_ark(files={"ark_article.py": ...})`。扩展子进程用 `python -m ark_article` 启动，工作目录是知识库，`-m` 先搜工作目录，所以这个文件会盖住已安装的包——不用 `PYTHONPATH`，也不影响其他测试。替身可以只是 `sys.exit(0)`（启动即退）或 `time.sleep(600)`（启动超时），也可以是真的 `MCPServer`（走到调用路径）。
- **替身的开关要走扩展自己的环境变量前缀**：Core 只把 `ARK_BILI_*` / `ARK_ARTICLE_*` 交给对应子进程，所以替身读的每个开关都要带那个前缀，否则永远读不到。
- **外部 MCP 替身的环境变量要在 `mcp.json` 里声明**：外部子进程只继承 MCP 客户端的最小默认环境，不继承测试进程。替身需要的路径通过 `mcp.json` 的 `"env": {"K": "${K}"}` 声明、在 `.env` 里给值，由 `read_mcp_config` 展开。这也顺便证明 Core 的密钥不会漏给外部子进程。
- **外部 MCP 工具没有受信声明**：`mcp.json` 的工具一律按 `external_write` 处理（票 05 的契约），调用会弹确认卡片。要让用例走到调用路径，在 `[actions] auto_approve` 里放行**具体那一个**工具名，别用 `mcp__*` 通配把正在被测的确认边界一起放行了。
- **`FakeModel.script` 的游标不会自动重置**：多轮用例要把每一轮的回复一次性铺进同一个 script，不要在循环里反复赋值（第二轮下标已经走过去了，就拿不到 tool_call）。
- **收尾用 `ServeHandle.stop()` / `ArkServer.stop()`**：它走的是和用户一样的终止路径，用来断言关闭时子进程被清理；`pid_alive()` 查活（Windows 用 `tasklist`）。

**两条硬约束**（改这块之前必读，票 10 的 `## Comments` 有完整记录）：MCP `Client` 是 anyio cancel scope，必须同一个 task 进出，所以长连接由专职 keeper task 持有（`ark_core/child_mcp.py`），不能挂在请求的 `AsyncExitStack` 上；子进程的错误文本若含命令行形状、绝对路径或凭据，**整条不转发**，对外只给稳定类别 + 下一步。

## 前端（ark-obsidian）

在 `packages/ark-obsidian` 下运行：`npm install`（新工作树先装）→ `npm test`（Vitest/jsdom）→ `npx tsc --noEmit` → `npm run build`（产出 `dist/`，esbuild 从包根 `styles.css` 拷贝样式）。部署与真机验收清单见 `docs/agents/deploy-checklist.md`。

### jsdom 盲区清单

jsdom/Node 与真实 Chromium（Obsidian）行为有差距，以下模式**测试全绿也可能真机炸**，写前端时直接用右列的安全形态，评审时按左列排查：

| 盲区 | 症状（真机） | 安全形态 |
|---|---|---|
| `fetch` 作为值传递（`const f = fetch` / 默认参数捕获） | `Failed to execute 'fetch' on 'Window': Illegal invocation` | `fetch.bind(globalThis)` 或方法内直接调用；vitest setup 已全局注入 receiver 契约替身（detached 调用必抛） |
| `position:fixed` 元素挂在视图容器内 | 被有 transform 的祖先劫持定位基准，浮层出现在错误位置或被裁切 | 浮层挂 `document.body`，按 `getBoundingClientRect` 视口坐标定位；卸载时回收 |
| 浮层/遮罩挂载点在容器内且容器 overflow:hidden | 内容被裁切、无法滚动 | 视图根或内容容器声明 `overflow-y:auto`（见 `.ark-content-scroll`） |
| `computed style` 断言 | jsdom 不展开 `overflow` 等简写 | 断言用长手属性（`overflow-y`）或类名存在性 |
| 动态创建的输入框在挂载时一次性绑定事件 | 后创建的元素永远收不到事件 | 事件委托（容器级 click + `closest`），或在创建时逐个绑定 |
| jsdom ≥30 的 `focus()` 会读 computed style：祖先链上任一 `display:none` 即不可聚焦，而 `@container` 覆盖不被 jsdom 计算（真实踩过：宽屏隐藏的关闭按钮在 jsdom 里恒为 `display:none`，对它断言焦点必失败） | 焦点断言落空、真机两套行为 | 焦点落点选在两种布局下都渲染的容器（如详情区挂 `tabindex="-1"`），或把焦点断言放在无 display 覆盖的元素上；容器查询内的可见性只留给真机验收 |
| 宿主对象按需切片传递（`{ workspace }` 代替整个 `App`/`Vault`） | 依赖切片外成员的原生组件（`Modal` 读 `app.vault`、部分 `Notice` 路径）在 `open()` 里抛错，而调用方 `try` 不到——按钮表现为「按了没反应」。真实踩过：`+ 整页` 按钮因此完全失效，jsdom 因注入了 fake prompt 而全绿 | 传完整宿主对象；确实只拿得到切片时，在使用点显式探测并降级（如回退浏览器 prompt）或 `new Notice` 报告，绝不静默吞掉 |
| 测试手写字段值，而生产端从不写该字段 | 字段在契约、测试、UI 三处都出现，唯独没有**生产者**：锚定规则的快路径、降级分支等整段逻辑成为死代码，测试却因手写「正确值」而全绿。真实踩过：`base_hash` 从未被服务端写入，锚定规则 1 在生产中永不触发 | 对每个跨层字段问「谁写它」，`grep` 写入点并确认落在真实调用路径上；测试构造值的同时要有一条**经过生产写入**的断言之 |

另：前端消费的每个响应字段都必须出现在该测试文件的响应夹具中——夹具缺字段会掩盖跨层合同错配（真实踩过：`body`/`description` 错配）。

### 真实宿主断言（Obsidian 1.15.1 原生 CLI）

jsdom 与真实 Chromium 工装（`packages/ark-ui/harness/`）之间原本还有一段只能靠人眼的空白：**元素真的挂在 Obsidian 里、被宿主 CSS 级联影响之后是什么样**。Obsidian 1.15.1 起自带的 CLI 能填上这一段。

证据阶梯因此是四级，写验收记录时说清楚在哪一级：

1. **自动化测试** —— pytest / Vitest / jsdom
2. **真实浏览器工装** —— `npm run harness`，真 Chromium 但不是 Obsidian（无宿主样式级联）
3. **真实宿主断言** —— Obsidian CLI 脚本化，在运行中的 Obsidian 渲染进程里量
4. **人眼实机验收** —— 只在判断审美、动效手感、真实模型行为时才必要

第 3 级的常用断言（`$env:PATH` 里要有 `F:\yingyong\Obsidian`，见 `docs/agents/deploy-checklist.md` 的 CLI 四坑）：

```bash
obsidian vault vault=accept-vault                          # 先确认 path 对，vault= 解析失败会静默回退
obsidian eval code="(app.plugins.plugins['ark']?'loaded':'DEAD')"
obsidian eval code="[...document.querySelectorAll('button[class*=ark]')].filter(b=>b.getBoundingClientRect().height>0).map(b=>Math.round(b.getBoundingClientRect().height)%4===0?'':'OFF-GRID '+b.className).join('')"
obsidian dev:errors limit=20                               # 退出码恒为 0，看 stdout
obsidian dev:css selector=".ark-nav-btn" prop="height"      # 命中规则 + 我们 styles.css 的行号
obsidian dev:screenshot path="<tmp>.png"
```

两个方法学陷阱：**`focus()` 读不到 `:focus-visible`**（Chromium 启发式，需先派发键盘事件）；**`dev:screenshot` 拍到临时选区**（按过 Shift 会有紫底高亮，刷掉再截图，否则会误报成渲染缺陷）。

能力边界与红线见 `docs/agents/deploy-checklist.md`：CLI 的 `eval` 是渲染进程 RCE，**读可以用，写必须走 Ark 的 MCP**（CLI 写盘绕开 `readonly`/`ai_exclude`/撤销/提交/审批全部护栏）。完整实测见 `docs/notes/2026-12-01-obsidian-cli-reference-study.md`。

## Skill 行为评测（evals）

`evals/` 在仓库根目录，不属于 pytest 收集范围（全量 pytest 不含它），用 `evals/gate.py` 单独跑。两套用例：

- `evals/run.py`：为每个用例建一个小 vault，起真实的 `ark serve`，用真实模型多轮对话，然后断言 SSE 工具调用、vault 文件、git 历史、记忆条目、`feedback.jsonl` 和用量文件，不断言回答措辞。用例：`ask`（引用来源、不写入）、`ark-protocol`（用户明确表态后才确认，摘录是用户原话）、`summarize`（总结段只加一次，再跑是替换）、`organize`（加链接、不擅自移动、内容保留）、`review-memory`（按用户反馈确认或删除，并记入 `feedback.jsonl`）、`extraction`（真实模型抽取：推断记忆带来源，用量被记录）。
- `evals/loop.py`：把一条真实运行（`.ark/traces/<turn_id>.json`）升格成 `evals/cases/<id>.json`，再用二元 rubric 回归。设计、rubric 字段和归因表见 `docs/eval-loops.md`。`evals/cases/` 为空时门禁自动跳过。
- `evals/gardener/`：园丁评测，**手动套件**（只在 `--only gardener` 时跑，不进 CI、不进 pre-push）。评测库是 `evals/gardener/fixture/` 里的真目录（布局与埋点见 `evals/gardener/vault.py`），五条必须项各一例、三种入口各至少一例；评分全部确定性（`evals/gardener/grades.py` 读作业报告与库内文件，不调评委模型）。需要真实模型，缺密钥按既有约定 `SKIP` 并退 0。详见 `docs/eval-loops.md` 的「手动套件：园丁评测」。

```bash
python evals/gate.py                     # 门禁：两套用例，一个退出码（0 通过/跳过，1 失败，2 没跑起来）
python evals/gate.py --only loop         # 只跑升格用例（pre-push 钩子跑的就是这条）
python evals/gate.py --strict            # 缺模型配置算失败，CI 用这个语义
python evals/run.py --list               # 手写用例清单
python evals/loop.py list                # 升格用例清单
python evals/loop.py promote <turn_id> --vault <vault>   # 轨迹 → 用例
```

**gate.py 必须经 uv 跑**（裸 `python` 缺 `ark_core`；`uv run --with httpx` 也缺——要用完整环境）：

```bash
python -m uv run --all-packages --group dev python evals/gate.py
```

需要的环境变量：`ARK_CHAT_MODEL`、对应服务商的 key，可选 `ARK_EXTRACT_MODEL`、`ARK_CHAT_API_BASE`、`ARK_EXTRACT_API_BASE`。也可以写在仓库根的 `.env.eval`（被 `.gitignore` 覆盖，不提交）。缺少模型或 key 时门禁打印 `SKIP` 并以 0 退出，所以没有 key 的环境里跑它安全；CI 会检查报告里的 `"skipped": true` 并发一条 warning，避免「绿但没证明任何事」。带真实 key 的运行结果记入 ticket 14 的验收。

`git push` 前的门禁由钩子跑：`python scripts/install-git-hooks.py` 装一次（`.git/hooks` 不进版本库），之后每次 push 自动跑 `gate.py --only loop`；`ARK_SKIP_EVALS=1` 或 `git push --no-verify` 可跳过。用 pre-commit 的话，`.pre-commit-config.yaml` 里的 `eval-gate`（`stages: [pre-push]`）等价。CI 的 `evals` job 见 `.github/workflows/test.yml`。

观测一侧：vault 的 `ark.toml` 里 `[core] trace = "summary" | "full"` 会为每轮写一条完整轨迹，用 `python -m ark_core trace list` / `show <turn_id>` 回放（`docs/eval-loops.md`）。

### 对着运行中的服务排查：`ark inspect`

需要知道"这个服务到底发布了什么、一次调用真的返回什么"时，用它而不是现写一个 MCP 客户端——`_meta` 的层位、SSE 的事件名这类细节，现写脚本每次都要重新踩一遍。

```bash
ark inspect tools                                  # 每个工具 + 它的受信契约（组、副作用、是否弹确认）
ark inspect call read path=收件箱.md               # 一次调用：结果正文与结果自带的 _meta
ark inspect call read path=收件箱.md range=[2,3]   # 参数值是 JSON，列表/数字按原类型传
ark inspect stream "你好"                          # 一轮的 SSE 事件骨架（只印 ark.* 事件）
```

三个容易踩的点，`inspect` 已经处理：工具的契约在 `_meta.ark`；**工具结果自带的 `_meta` 在 `CallToolResult.meta` 顶层**（不是嵌套在 `ark` 下，与传输层的 `io.modelcontextprotocol/serverInfo` 平级）；`checkpoint` 之类工具的 `thread` 名只接受 `a-z 0-9 - _`。

### 无密钥基线：语料剖析与离线检索

这两条都不需要模型或 key，在任意 checkout 里可直接跑，用来给调参立尺子：

```bash
python -m uv run --all-packages --group dev python evals/corpus.py --vault <vault> --out corpus.json
python -m uv run --all-packages --group dev python evals/retrieval.py --out baseline.json
python -m uv run --all-packages --group dev python evals/retrieval.py --vault <vault>
```

- `evals/corpus.py`：**只读**统计笔记数、字符数与行数的 P50/P90/P99、标签分布、一跳双链度数分布（出链/入链、孤立笔记、悬空目标）。它只走笔记文件，不建索引、不写数据库、不动 Git；对活 vault 跑也安全。
- `evals/retrieval.py`：对**真实 `ark serve`** 的 `search` 工具发查询，输出 `Recall@5`、`MRR@5` 与双字词命中率，并按 `two_char` / `multi_word` / `cross_note` 分列。默认跑版本化的合成 vault（`evals/retrieval/fixture/`，27 篇笔记）配 `evals/retrieval/cases.jsonl`（36 条查询），也可用 `--vault` 对真实知识库跑。阈值不参与判定：分数是维护者记录和横向对比的验收指标，完成测量就退出 0；只有「测不出来」才退出 2。

两份报告都带实验指纹（执行版本、`model`、生效 `config_snapshot`、`dataset_version`），指纹由 `evals/fingerprint.py` 统一产出。`dataset_version` 的来源：语料剖析是整库笔记内容的 sha256（`corpus` 传入），离线检索是 fixture 全量内容的 sha256，升格用例是 `evals/cases/` 的字节哈希。三者算法不同但都能回答同一个问题——这次和上次量的是一套数据吗。provider key 只记名字不记值。

当前基线（合成 vault，`dataset_version` 见报告）：`Recall@5` 0.889、`MRR@5` 0.847、双字词命中率 0.889；四条全落空的多词查询正是「多打一个修饰词就零命中」的现象，留给检索改造票对照。

## 在 Windows 上被跳过的测试

创建符号链接需要权限（WinError 1314），相关用例用 `pytest.skip` 跳过：`test_path_guard.py`、`test_path_guard_hidden.py`、`test_review_fixes_low.py`。它们只在 CI 的 ubuntu 和 macos 上真正执行（`.github/workflows/test.yml`）。Windows 文件系统不区分大小写，`readonly` 的大小写测试在这里无论修复与否都通过，同样依赖 macOS 的 CI。

## 本机已验证的基线形态（2026-12-02 在 `a146099` 复核）

- 此前 2026-11-30 记录的三条本机失败（`test_unreachable_site_fails_without_the_url_in_the_reason`、`test_plugin_security_and_current_markdown_validation`、`test_inspect_says_so_when_the_service_is_not_listening`）均已恢复通过（3/3 绿），不再作为已知失败豁免。
- **现行已知抖动（高负载 `-n 4` MCP 传输争用）**：单机跑全量 `-n 4`（尤其叠加其他并发进程时），偶发 `mcp.shared.exceptions.MCPError: Connection closed`（`jsonrpc_dispatcher.py`）或调度时序超时，成员每轮轮转（`test_concurrent_remembers_each_get_their_own_entry_and_commit`、`test_concurrent_writes_all_commit`、`test_collect_background_transcription_serve.py`、`test_simultaneous_executions_delete_one_snapshot_and_agree_on_what_happened`）。已在干净基线复现；判定方法为**隔离复跑该用例**，切勿在同一台机器上同时开两个全量 pytest 进程。
- **分层门禁约定**：单票开发与单票合并只跑受影响测试文件 + `test_contract.py` + 静态检查（1–2 分钟）；全量 `pytest packages -n 4`（~10 分钟）只在整批合入与审查修复全部完成后的最终集成门禁跑一次。新 worktree 初始化统一执行 `python scripts/setup_worktree.py`（一次装齐 `.venv` 与 `ark-ui`/`ark-obsidian` 的 `node_modules`）。
