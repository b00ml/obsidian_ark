# Ark v2

个人跨设备、多源知识沉淀与持续思考复用系统。轻内核 + MCP 开放协议 + Git 事后回滚。

- 以 Obsidian vault 为唯一真源
- 可以独立使用（自带 agent 和 Obsidian 插件），也可以作为 MCP 服务给 Claude Code、AstrBot 等外部 Agent 调用
- 多个宿主共用同一套记忆和思考断点，换设备、换宿主都能接着想

当前阶段：设计。见 [docs/design.md](docs/design.md)。

## 运行测试

依赖 Python 3.12 和 [uv](https://docs.astral.sh/uv/)、git。在仓库根目录：

```
uv sync --all-packages
uv run pytest
```

每个测试在临时目录建一个带 git 仓库的知识库，以子进程启动真实的 `ark serve`（随机端口），用 MCP 客户端经 Streamable HTTP 调工具。夹具是 `packages/ark-core/tests/conftest.py` 里的 `ark_server`。

手动启动：在含 `ark.toml` 的目录运行 `uv run ark serve`，默认监听 `127.0.0.1:8650/mcp`，可在 `ark.toml` 的 `[core] listen` 里改。

## 接入 Claude Code

**状态：已支持（MCP 接入）。** 2026-11-01 在 Claude 桌面端的 Code 标签完成手动验收（Claude Code 2.1.304，模型 Opus 5.5），四步（提问并核对引用、资料不足时回答"没找到"、按要求写一篇笔记、撤销这次写入）全部通过。桌面端的 MCP 只支持 stdio，验收时用 `mcp-remote` 0.15.2 把 Core 的 HTTP 地址桥接成 stdio，`ask` Skill 以用户级 Skill 装在 `~/.claude/skills/ask`。下面的 `--plugin-dir` 插件路径只验证了清单（`claude plugin validate .`）和连接，没有跑完四步，不属于本次"已支持"的范围。

本仓库根目录本身就是一个 Claude Code 插件：`.claude-plugin/plugin.json` 是清单，`.mcp.json` 连接本机 Core，`skills/ask/SKILL.md` 和 `skills/ark-protocol/SKILL.md` 是所有宿主共用的 Skill（`ark-protocol` 规定何时恢复线程、保存断点、写入和确认记忆；它的 Claude Code 实机验收清单见 [docs/acceptance-claude-code-m1.md](docs/acceptance-claude-code-m1.md)，**尚未验收**）。

依赖就绪后（已 `uv sync --all-packages`，已装 Claude Code，已有一个知识库目录），五步：

1. 在知识库目录运行 `ark init`，生成 `ark.toml` 和 `.env`（内含 `ARK_TOKEN`）。`ark` 在本仓库 `.venv` 里，也可用 `uv run --project <本仓库路径> ark init`。
2. 在知识库目录启动 Core 并保持运行：`ark serve --config <知识库>/ark.toml`。要开机常驻见 [docs/autostart.md](docs/autostart.md)。
3. 让 `ARK_TOKEN` 在启动 Claude Code 的环境里可见。Git Bash：`export ARK_TOKEN=$(grep '^ARK_TOKEN=' .env | cut -d= -f2)`；PowerShell：`$env:ARK_TOKEN = (Get-Content .env | Where-Object { $_ -like 'ARK_TOKEN=*' }).Substring(10)`。没设置时，Claude Code 会把字面的 `${ARK_TOKEN}` 当 token 发出，连接返回 401。
4. 在同一个终端运行 `claude --plugin-dir <本仓库路径>`。
5. 输入 `/mcp`，确认 `ark-core` 已连接，然后直接提问；也可以用 `/ark:ask` 显式触发。

### 采集链接：summarize 与采集扩展

`skills/summarize/SKILL.md` 把一条 B 站视频或文章（含公众号）链接总结成 `收件箱/采集/` 下的一篇笔记。取内容的工具（`bili_meta`、`bili_transcript`、`bili_transcribe_start`、`bili_transcribe_status`、`article_fetch`）也由 `ark-core` 这一个 MCP 入口发布，宿主不用再配别的 server：`ark serve` 启动时按 `ark.toml` 里 `[core] extensions = ["ark-bili", "ark-article"]`（`ark init` 默认写入）把两个扩展作为子进程拉起，并转发它们的工具。扩展仍是独立进程，不写知识库、不导入 ark-core；Core 只把 `ARK_BILI_`、`ARK_ARTICLE_` 开头的环境变量交给对应扩展，模型密钥和 `ARK_TOKEN` 不会传过去。B 站登录态（`BILI_SESSDATA`、`BILI_JCT`、`BILI_BUVID3`）只写在知识库的 `.env` 里，不进插件文件。

不想用某个扩展，就从 `extensions` 里删掉它；扩展起不来时 Core 只记一条警告，其余工具照常可用。要用本地转写（没有字幕的视频），需要安装 `ark-bili` 的 `transcribe` 可选依赖（`uv sync --all-packages --extra transcribe`）。插件里的工具名形如 `mcp__plugin_ark_ark-core__bili_meta`。

这一部分的 Claude Code 实机验收清单见 [docs/acceptance-claude-code-m1.md](docs/acceptance-claude-code-m1.md) 的"summarize 与扩展"一节，**尚未验收**。

### 核对依据

2026-10-31 对照 Claude Code 官方文档核对，本机 Claude Code 2.1.263：

- 清单路径与必填项：`.claude-plugin/plugin.json`，清单本身可省略，`name` 是唯一必填项；`skills/`、`.mcp.json` 放在插件根目录而不是 `.claude-plugin/` 里。[plugins-reference](https://code.claude.com/docs/en/plugins-reference)
- 插件内 MCP：根目录 `.mcp.json`，顶层键 `mcpServers`，HTTP 服务用 `"type": "http"`、`url`、`headers`；`url`、`headers` 支持 `${VAR}` 和 `${VAR:-default}`，未设置且无默认值时原样保留文本。`ARK_TOKEN` 不在被读作空值的凭据名单里。[mcp](https://code.claude.com/docs/en/mcp)
- 插件 Skill 命名空间：`/<插件名>:<skill 名>`，即 `/ark:ask`；插件 MCP 工具全名形如 `mcp__plugin_ark_ark-core__search`。[skills](https://code.claude.com/docs/en/skills)、[mcp](https://code.claude.com/docs/en/mcp)
- 本地加载：`claude --plugin-dir <目录>`，只对当前会话生效，不写入设置。[plugins/create](https://code.claude.com/docs/en/plugins/create)
- 清单检查：`claude plugin validate .`（通过，只对缺少 version、description、author 给出警告，这些都是可选项）。

## 接入 Codex

**状态：已跳过，未验收。** 作者没有 Codex 环境，示例没有实机验证过，不标记为"已支持"。欢迎有 Codex 的人按下方"Codex 与 dsh 的手动验收"跑一遍并反馈。

原生示例是 [examples/codex/config.toml](examples/codex/config.toml)：`~/.codex/config.toml` 里一个 `[mcp_servers.ark-core]` 表，HTTP 服务用 `url`，token 用 `bearer_token_env_var` 指向环境变量名，文件里没有 token。`ask` Skill 与其他宿主共用 `skills/ask/SKILL.md`，不改内容。

1. 同 Claude Code 的第 1、2 步：知识库里 `ark init`，再 `ark serve --config <知识库>/ark.toml` 保持运行。
2. 把示例里的表并入 `~/.codex/config.toml`（已有 `[mcp_servers.*]` 时并列追加）；或运行 `codex mcp add ark-core --url http://127.0.0.1:8650/mcp --bearer-token-env-var ARK_TOKEN`。
3. 让 `ARK_TOKEN` 在启动 Codex 的环境里可见，命令同 Claude Code 的第 3 步。
4. 安装 Skill：把 `skills/ask` 整个目录复制到 `~/.agents/skills/ask`（用户级，任何目录下都生效），或复制到知识库仓库的 `.agents/skills/ask`。Codex 从当前目录向上到含 `.git` 的项目根逐级查找 `.agents/skills`。`SKILL.md` 改动后需要重新复制。Git Bash：`mkdir -p ~/.agents/skills && cp -r skills/ask ~/.agents/skills/`；PowerShell：`New-Item -ItemType Directory -Force $HOME\.agents\skills; Copy-Item -Recurse skills\ask $HOME\.agents\skills\ask`。
5. 在知识库目录运行 `codex`。`/mcp` 应列出 `ark-core` 的工具，`/skills` 应列出 `ask`；然后直接提问，或用 `$ask` 显式触发。

### 核对依据

2026-10-31 核对。本机没有安装 Codex，OpenAI 文档站（`developers.openai.com/codex/mcp`、`/codex/skills`）对命令行抓取返回 403，没能读到页面原文，以下以官方仓库 `openai/codex` 的 schema 与源码为准（最新发布 `rust-v0.166.0`，核对的提交 `67f0994`）：

- 配置表与键：`codex-rs/core/config.schema.json` 的 `mcp_servers`（键为服务名，每个值只允许 schema 列出的字段，含 `url`、`bearer_token_env_var`、`http_headers`、`env_http_headers`、`startup_timeout_sec`、`enabled`）。[config.schema.json](https://github.com/openai/codex/blob/main/codex-rs/core/config.schema.json)
- HTTP 与 token 语义：带 `url` 的条目是 Streamable HTTP，不能再写 `command`、`args`、`env`；`bearer_token_env_var` 是环境变量名，请求带 `Authorization: Bearer <token>`，密钥必须来自环境。[mcp_types.rs](https://github.com/openai/codex/blob/main/codex-rs/config/src/mcp_types.rs)
- 命令行写法与服务名字符：`codex mcp add <name> --url <URL> --bearer-token-env-var <ENV_VAR>`；服务名只允许 ASCII 字母数字和 `- _ : @ / .`。[mcp_cmd.rs](https://github.com/openai/codex/blob/main/codex-rs/cli/src/mcp_cmd.rs)
- Skill 目录：用户级 `~/.agents/skills`（旧位置 `$CODEX_HOME/skills` 已弃用），仓库级为项目根到当前目录之间每一级的 `.agents/skills`，项目根标记默认 `.git`。[host_roots.rs](https://github.com/openai/codex/blob/main/codex-rs/ext/skills/src/host_roots.rs)
- Skill 格式：`SKILL.md` 以 `---` 包围的 YAML 头，`name`（至多 64 字符）和非空 `description`，与 `skills/ask/SKILL.md` 一致。[parser.rs](https://github.com/openai/codex/blob/main/codex-rs/skills/src/parser.rs)
- 斜杠命令 `/mcp`、`/skills` 存在：[slash_command.rs](https://github.com/openai/codex/blob/main/codex-rs/tui/src/slash_command.rs)。`$ask` 显式触发来自官方文档的搜索摘要，源码里没有逐项核对。

## 接入 dsh

**状态：已支持（MCP 接入）。** 2026-11-01 验收，四步全部通过：dsh 0.1.0-rc.7，实际运行的是 Claude 桌面应用 44.7.0 内置的 dsh，模型 `mx/deepseek-flash`。验收走的是桌面应用的 `desktop` profile，不是下面第 3 步的 `dsh --profile web` 命令；原因见第 3 步的说明。

原生示例是 [examples/dsh/cordis.patch.yml](examples/dsh/cordis.patch.yml)：dsh 的 Cordis 补丁层，用 `insert` 追加一个 `@deepseek-ai/dsh-mcp-client` 插件实例，一个 MCP server 一个条目，`transport: streamable-http`。token 用 `!!js` 表达式在 dsh 进程里读环境变量 `ARK_TOKEN`，文件里没有 token。`!!js` 是 Cordis 的自定义标签，普通 YAML 解析器要注册该标签才能读。

1. 同 Claude Code 的第 1、2 步：知识库里 `ark init`，再 `ark serve --config <知识库>/ark.toml` 保持运行。
2. 让 `ARK_TOKEN` 在启动 dsh 的环境里可见，命令同 Claude Code 的第 3 步。没设置时表达式得到 `Bearer undefined`，服务返回 401。

   不想每次都导出环境变量时，让表达式退回读一个只有本机可读的文件（`chmod 600`，内容只有 token 一行），再退化到表达式里的字面量：

   ```yaml
   headers:
     Authorization: !!js '"Bearer " + (process.env.ARK_TOKEN || (() => { try { return require("node:fs").readFileSync(require("node:os").homedir() + "/.dsh/ark-token.txt", "utf8").trim() } catch (e) { return "<你的 token>" } })())'
   ```

   顺序是：环境变量 → `~/.dsh/ark-token.txt` → 字面量。补丁求值 `!!js` 时，上下文里不一定有 `require`（本机实测出现过服务端收到 `POST /mcp 401`，即前两级都没取到值），所以字面量不是"多余的一级"，而是保证能连上的那一级。换 vault 时改字面量或那个文件。补丁文件只在启动时读一次，改完要重启 dsh。

   同时建议给条目加 `reconnect`，服务比 dsh 晚启动时客户端会自己重连，而不是停在 `server is disconnected` 直到下次重启。**它必须是对象，不能写成布尔值**：

   ```yaml
   reconnect:
     enabled: true
   ```

   写成 `reconnect: true` 时 `Config` 校验直接失败（`Reconnect` 是 schemastery 对象，字段 `enabled` / `initialDelayMs` / `maxDelayMs` / `maxAttempts`），插件实例**根本装配不出来**——现象不是"连不上"，而是"既没有工具，也没有连接失败日志"，很容易误判成没配。整行省略也可以，默认就是启用、10 次重试。2026-11-16 在桌面应用上真实踩过一次。要核对本仓库示例是否还合法：`node examples/dsh/check-config.mjs`（它直接拿插件导出的 `Config` 校验这份 yaml）。
3. 带补丁启动：`dsh --profile web --patch <本仓库>/examples/dsh/cordis.patch.yml`。要长期使用，把条目并入 `$DSH_HOME/profiles/<profile>/cordis.patch.yml`（`DSH_HOME` 默认 `~/.dsh`）。`dsh --profile web --patch <文件> --dump-config` 可以先看合成后的配置里有没有 `mcp-ark-core`。

   如果这条命令一启动就报 `credentials-local: the value for "version" in ...\.dsh\.credentials.yaml must be a string`，说明 npm 版 `dsh` CLI（验收时是 0.1.0-rc.8 的 `dsh-credentials-local`）只认旧的扁平凭据格式，而 `~/.dsh/.credentials.yaml` 已被较新的 dsh 改成带 `version` / `refs` / `records` 的结构，这与 Ark 无关。两种做法任选其一：升级 npm 版 CLI；或不用 CLI，把同样的 `mcp-ark-core` 条目并入桌面应用的 `~/.dsh/profiles/desktop/cordis.patch.yml`，并从已导出 `ARK_TOKEN` 的终端启动桌面应用（本次验收就是这样做的）。
4. 安装 Skill：dsh 的 `dsh-skill-filesystem` 按顺序查找 `<项目>/.dsh/skills`、`<项目>/.agents/skills`、`~/.dsh/skills`、`~/.agents/skills`（可用 `DSH_AGENTS_HOME` 改），只认 `<目录>/<name>/SKILL.md`。把 `skills/ask` 复制到 `~/.agents/skills/ask` 即可，与 Codex 共用同一份；项目根是最近含 `.git` 的祖先目录。
5. 启动后工具名为 `mcp__ark-core__search` 等；提问，或让模型通过 `skill` 工具加载 `ask`。连接失败时 `failOnStartupError` 默认 `false`，dsh 不报错，只是没有这些工具，要看日志排查。若**连日志里的连接失败也没有**、插件在 `plugin_manager` 里根本不是 `active`，先查条目有没有通过 `Config` 校验（最常见的是 `reconnect` 写成了布尔值）。

### 采集链接：summarize 与采集工具

示例补丁只有 `ark-core` 一个条目：B 站、文章采集的工具由 Core 自己拉起扩展后一并发布（见"接入 Claude Code"里的"采集链接"一节）。凭据只在知识库 `.env` 里，示例文件不含 token 或 B 站登录态。`summarize` Skill 与 `ask` 一样复制到 `~/.agents/skills/summarize`。`summarize` 和采集工具还没有在 dsh 上实机验收，清单见 [docs/acceptance-dsh.md](docs/acceptance-dsh.md) 的"summarize 与采集工具"一节；dsh 上的工具名形如 `mcp__ark-core__bili_meta`。

### 核对依据

2026-10-31 核对，本机 dsh `0.1.0-rc.7`，随包的 `@deepseek-ai/dsh-mcp-client` `0.1.0-rc.8`，官方仓库 `deepseek-ai/deepseek-harness` master `ce7073d`：

- MCP 客户端配置：`transport`（`stdio` 或 `streamable-http`）、`serverName`（`[A-Za-z0-9_-]{1,32}`，唯一）、`url`、`headers`、`failOnStartupError`、`reconnect`；示例里 `Authorization: !!js '`Bearer ${process.env.MCP_TOKEN}`'` 的写法即本仓库示例所用。[mcp-client README](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md)
- 补丁层：profile 目录里的 `cordis.patch.yml` 是顶层数组，支持按 id 改配置和 `insert`；`--patch` 可叠加。`dsh --profile web --patch examples/dsh/cordis.patch.yml --dump-config` 已确认合成配置包含 `mcp-ark-core` 条目（只验证配置合成，没有连接 Core）。
- Skill 加载：`dsh-skill-filesystem` 与 `dsh-tool-skill` README（随 npm 包安装，目录 `@deepseek-ai/dsh/node_modules/@deepseek-ai/`）。web 档案默认合成的是 `standard` 预设，由预设挂载这两个插件；`headless` 档案直接启用。没有实机运行确认 `ask` 出现在技能目录里。

## 接入 AstrBot

**状态：待验收。** 示例按 AstrBot v4.29.4 源码核对，没有在真实的 AstrBot 上跑过，验收清单见 [docs/acceptance-astrbot.md](docs/acceptance-astrbot.md)。通过前不标"支持"。

示例在 [examples/astrbot/](examples/astrbot/)：`mcp_server.json` 是 MCP 配置（只有 `ark-core` 一个 server，用 `streamable_http` 加 `Authorization: Bearer`；采集工具由 Core 拉起扩展后一并发布），`persona.md` 是人格提示词。AstrBot 默认没有开 Computer Use，模型读不到 `SKILL.md`，所以人格提示词由 `ark-protocol`、`ask`、`summarize` 三个 Skill 的正文按固定顺序拼成；改了 Skill 后运行 `python examples/astrbot/build_persona.py` 重新生成，`test_host_examples.py` 在两边不一致时失败。部署前提（AstrBot 与 `ark serve` 同机、源码部署、不开 Computer Use）和配置步骤见 [examples/astrbot/README.md](examples/astrbot/README.md)。

## 接入 Obsidian（M2a）

**状态：待验收。** 自带 agent 与 Obsidian 插件已实现，手动验收清单见 [docs/acceptance-obsidian-m2a.md](docs/acceptance-obsidian-m2a.md)，通过前不标"支持"。

安装插件：

```
cd packages/ark-obsidian
npm ci
npm run build
```

把 `main.js`、`manifest.json`（有 `styles.css` 时一并）复制到 `<vault>/.obsidian/plugins/ark/`，在 Obsidian 里启用，设置 Core 地址（默认 `http://127.0.0.1:8650`）和 token（vault `.env` 里的 `ARK_TOKEN`）。

聊天面板需要在 `ark.toml` 配 `[model] chat`（可选 `chat_api_base`），API key 放 `.env`；不配时记忆面板和历史面板仍可用，聊天面板提示未配置对话模型。不在 `[actions] auto_approve` 名单内的外部工具会弹出确认卡片。外部 MCP 服务写在 `ark.toml` 旁的 `mcp.json`。


## 接入 Obsidian（M2a）

**状态：待验收。** 自带 agent 与 Obsidian 插件已实现，手动验收清单见 [docs/acceptance-obsidian-m2a.md](docs/acceptance-obsidian-m2a.md)，通过前不标"支持"。

安装插件：

```
cd packages/ark-obsidian
npm ci
npm run build
```

把 `main.js`、`manifest.json`（有 `styles.css` 时一并）复制到 `<vault>/.obsidian/plugins/ark/`，在 Obsidian 里启用，设置 Core 地址（默认 `http://127.0.0.1:8650`）和 token（vault `.env` 里的 `ARK_TOKEN`）。

聊天面板需要在 `ark.toml` 配 `[model] chat`（可选 `chat_api_base`），API key 放 `.env`；不配时记忆面板和历史面板仍可用，聊天面板提示未配置对话模型。不在 `[actions] auto_approve` 名单内的外部工具会弹出确认卡片。外部 MCP 服务写在 `ark.toml` 旁的 `mcp.json`。

## Codex 与 dsh 的手动验收

Claude Code、dsh 两个宿主通过 M0 验收并记录版本，是首次公开发布的前提，两者已于 2026-11-01 通过（见各自章节）；Codex 已跳过，不在前提内，通过验收前不标"已支持"。验收手动做，不进 CI。

在每个宿主上按下面做一遍，Skill 与连接都按上面各自的章节装好：

1. 提一个知识库里有答案的问题，答案里每个结论都标注笔记路径，路径指向真实存在的笔记。
2. 提一个笔记里没有答案的问题，回答"没找到"，不编造。
3. 让它写一篇新笔记，确认文件落盘，`git log` 里出现提交 `ark(<host>): write <路径>`，`<host>` 是 `codex` 或 `dsh`。
4. 让它撤销这次写入，确认笔记回到写入前的状态，`git log` 里能看到撤销的提交。
5. 把结果记在 `.scratch/m0-core-qa/issues/11-codex-and-dsh.md` 的 Comments：宿主版本（`codex --version`、`dsh --version`）、日期、上面四步各自的结果，失败时写现象和日志。

四步都通过后，才在 README 对应章节和 `docs/design.md` §10.2 的表里把该宿主标为已支持，并写上通过验收的版本。
## 评测：题集与打分脚本

回答质量用一套约 20 题的真实笔记题集评估。题集格式和打分脚本在本仓库的 `evals/`，题集内容含个人笔记信息，不进公开仓库。打分结果是验收指标，记录在任务 Comments 里，不接入 `pytest`，也不设门槛：分数再低，脚本也返回 0。

### 准备题集

题集是 JSONL，每行一题。把它放在被 git 忽略的位置，如 `evals/private/`（已在 `.gitignore`），或知识库目录内。

```
{"id": "q01", "type": "direct_lookup", "question": "...", "relevant_notes": ["笔记/某篇.md"], "rationale": "依据写在该笔记的哪一节"}
```

- `type` 四选一：`direct_lookup`（直接查找）、`cross_note`（跨笔记综合，至少标两篇）、`short_query`（一两个字的中文短查询）、`insufficient`（资料不足）。
- `relevant_notes` 是相关笔记的知识库相对路径，回答必须引用这些笔记。`insufficient` 题必须为 `[]`，其 `rationale` 写明"应当回答没找到"的原因。
- 每题都要有 `rationale`，说明为什么是这些笔记，或为什么知识库里没有答案。
- 各类题数量建议：每类至少 3 到 5 题，合计约 20 题。题型参考 v1 golden，但 v1 的结果不是可比的检索基线。

可以照 `evals/example/questions.jsonl` 写。那是一套虚构的示例题集，只用来演示格式和给脚本做测试。

### 取得回答

脚本不调用任何模型，也不连 Ark，只给已经产生的回答打分。让宿主（如装了 `ask` Skill 的 Claude Code）逐题回答，把结果存成 JSONL，每行 `{"id": "q01", "answer": "回答原文"}`。同一次比较里的各个版本必须用同一份题集、同一份知识库。

### 运行

```
python evals/score.py \
  --questions evals/private/questions.jsonl \
  --answers runs/answers-2026-11-01.jsonl \
  --materials "知识库 <路径>@<提交号>" \
  --ark-version "<版本或提交号>" \
  --model "<宿主所用模型>" \
  --out runs/report-2026-11-01.json
```

- `--materials`、`--ark-version`、`--model` 写进报告的 `run` 部分，另有时间戳和题集文件的 SHA-256；比较不同版本时，这些条件以及题集哈希必须一致。
- 每题记录：引用了哪些标注笔记（`cited`）、漏了哪些（`missing`）、是否拒答（`refused`）、是否通过（`passed`）。可回答的题要引用全部标注笔记才算通过；`insufficient` 题回答"没找到"才算通过。拒答用关键词判断（"没找到""未找到"等），报告出来后仍需人工抽查答案内容。
- 引用只核对笔记路径是否出现在回答里，不判断结论是否被笔记支持。
- `--out` 的 JSON 里还有按题型汇总的通过数。脚本只用 Python 标准库，不需要 `uv`。

脚本自身的逻辑测试在 `packages/ark-core/tests/test_eval_score.py`，只用合成数据。

### 回归门禁：trace 与 case 双闭环

上面的 `score.py` 是**测量**（分数再低也返回 0）。另有一套**门禁**，守的是"改动有没有把原来能用的弄坏"：

- 每轮真实对话可以留一条完整轨迹（`ark.toml` 里 `[core] trace = "summary"` 或 `"full"`），用 `python -m ark_core trace list` / `show <turn_id>` 回放：每次模型调用的正文、推理、用量、耗时，每次工具调用的参数与返回正文，以及这轮最终落到 git 的结果。
- 一条出过问题的轨迹可以升格成回归用例（`python evals/loop.py promote <turn_id>`），用例带二元 rubric，跑在一次性知识库上。
- 一条命令跑全部门禁：`python evals/gate.py`（退出码 0 通过/跳过、1 失败、2 没跑起来）。`git push` 前由钩子跑升格用例，装一次即可：`python scripts/install-git-hooks.py`。

改造一个 Skill 之前先看轨迹，改完跑门禁——设计、命令和边界见 `docs/eval-loops.md`。

