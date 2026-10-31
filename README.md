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

**状态：待验收。** 下面的示例在手动验收（提问并核对引用、资料不足时回答"没找到"、按要求写一篇笔记、撤销这次写入）通过之前，不标记为"已支持"。

本仓库根目录本身就是一个 Claude Code 插件：`.claude-plugin/plugin.json` 是清单，`.mcp.json` 连接本机 Core，`skills/ask/SKILL.md` 是所有宿主共用的 `ask` Skill。

依赖就绪后（已 `uv sync --all-packages`，已装 Claude Code，已有一个知识库目录），五步：

1. 在知识库目录运行 `ark init`，生成 `ark.toml` 和 `.env`（内含 `ARK_TOKEN`）。`ark` 在本仓库 `.venv` 里，也可用 `uv run --project <本仓库路径> ark init`。
2. 在知识库目录启动 Core 并保持运行：`ark serve --config <知识库>/ark.toml`。要开机常驻见 [docs/autostart.md](docs/autostart.md)。
3. 让 `ARK_TOKEN` 在启动 Claude Code 的环境里可见。Git Bash：`export ARK_TOKEN=$(grep '^ARK_TOKEN=' .env | cut -d= -f2)`；PowerShell：`$env:ARK_TOKEN = (Get-Content .env | Where-Object { $_ -like 'ARK_TOKEN=*' }).Substring(10)`。没设置时，Claude Code 会把字面的 `${ARK_TOKEN}` 当 token 发出，连接返回 401。
4. 在同一个终端运行 `claude --plugin-dir <本仓库路径>`。
5. 输入 `/mcp`，确认 `ark-core` 已连接，然后直接提问；也可以用 `/ark:ask` 显式触发。

### 核对依据

2026-10-31 对照 Claude Code 官方文档核对，本机 Claude Code 2.1.263：

- 清单路径与必填项：`.claude-plugin/plugin.json`，清单本身可省略，`name` 是唯一必填项；`skills/`、`.mcp.json` 放在插件根目录而不是 `.claude-plugin/` 里。[plugins-reference](https://code.claude.com/docs/en/plugins-reference)
- 插件内 MCP：根目录 `.mcp.json`，顶层键 `mcpServers`，HTTP 服务用 `"type": "http"`、`url`、`headers`；`url`、`headers` 支持 `${VAR}` 和 `${VAR:-default}`，未设置且无默认值时原样保留文本。`ARK_TOKEN` 不在被读作空值的凭据名单里。[mcp](https://code.claude.com/docs/en/mcp)
- 插件 Skill 命名空间：`/<插件名>:<skill 名>`，即 `/ark:ask`；插件 MCP 工具全名形如 `mcp__plugin_ark_ark-core__search`。[skills](https://code.claude.com/docs/en/skills)、[mcp](https://code.claude.com/docs/en/mcp)
- 本地加载：`claude --plugin-dir <目录>`，只对当前会话生效，不写入设置。[plugins/create](https://code.claude.com/docs/en/plugins/create)
- 清单检查：`claude plugin validate .`（通过，只对缺少 version、description、author 给出警告，这些都是可选项）。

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

