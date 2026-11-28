"""The projection view: what one model request carries, and what the buffer and trace keep.

Every observation is public: the request bodies the FakeModel receives, the session file and the
trace files. Nothing here imports `ark_agent.projection` or reads an `Agent` attribute, because the
promise is about what the model saw, not about how the view was built.
"""

import json
from pathlib import Path

import pytest

from ark_agent.agent import Agent
from ark_core import session_store
from ark_core.config import load_config
from ark_core.server import create_server

NOTE_LINES = 200
LONG_NOTE = "\n".join(f"第 {i} 行：方舟计划的第 {i} 段记录，用于测试折叠。" for i in range(1, NOTE_LINES + 1))


def toml(api_base: str, *, agent_table: str = "", core_table: str = "") -> str:
    return f'''vault = "."

[core]
listen = "127.0.0.1:8650"
{core_table}

[model]
chat = "openai/fake"
chat_api_base = "{api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 1000000

[agent]
{agent_table}
'''


def tool_call(name: str, call_id: str, **arguments) -> dict:
    """One scripted FakeModel reply carrying a single OpenAI-shaped tool call."""
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ]
    }


def read(call_id: str, path: str, **extra) -> dict:
    return tool_call("mcp__ark-core__read", call_id, path=path, **extra)


def tool_content(request: dict, call_id: str) -> str:
    """The tool message a request carries for one call, as the model received it."""
    for message in request["messages"]:
        if message.get("role") == "tool" and message.get("tool_call_id") == call_id:
            return message["content"]
    raise AssertionError(f"no tool message for {call_id}")


def traces(vault: Path) -> list[dict]:
    found = sorted((vault / ".ark" / "traces").rglob("*.json"), key=lambda path: path.stat().st_mtime)
    return [json.loads(path.read_text(encoding="utf-8")) for path in found]


def agent_for(vault: Path, config, session_id: str = "projection") -> Agent:
    return Agent(config=config, session_id=session_id, vault=vault, core_server=create_server(config, recover=False))


def make_vault(tmp_path: Path, api_base: str, *, agent_table: str = "", core_table: str = "") -> tuple[Path, object]:
    """A git vault with `ark.toml`, so a turn's writes commit like they do under `ark serve`."""
    import subprocess

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(toml(api_base, agent_table=agent_table, core_table=core_table), encoding="utf-8")
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "add", "-A"], cwd=vault, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-q", "-m", "initial"], cwd=vault, check=True, capture_output=True)
    return vault, load_config(vault / "ark.toml")


async def run_turn(agent: Agent, text: str) -> None:
    async for _ in agent.run_turn([{"role": "user", "content": text}]):
        pass


@pytest.mark.anyio
async def test_a_long_read_from_a_past_turn_reaches_the_model_as_a_stub(tmp_path: Path, fake_model):
    """The body stays in the buffer; the next turn's request carries a stub with its anchors.

    `full` tracing keeps both sides: the turn that read the note records the raw receipt, and the
    next turn's prompt records the folded stub the model actually saw.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ark.toml").write_text(
        toml(fake_model.api_base, core_table='trace = "full"', agent_table="fold_char_threshold = 500"),
        encoding="utf-8",
    )
    (vault / "长笔记.md").write_text(LONG_NOTE, encoding="utf-8")
    fake_model.script = [
        read("call_read", "长笔记.md"),
        {"content": "读完了。"},
        {"content": "第二次回答。"},
    ]
    config = load_config(vault / "ark.toml")
    agent = agent_for(vault, config)

    await run_turn(agent, "读一下长笔记")
    # The step that just read it still sees the body: it is inside the recent window.
    assert "第 1 段记录" in tool_content(fake_model.requests[1], "call_read")

    await run_turn(agent, "接着说")
    later = tool_content(fake_model.requests[-1], "call_read")

    assert "已折叠" in later
    assert "第 1 段记录" not in later
    # The anchors a re-read needs: which note, which lines of how many, and the original size.
    assert "长笔记.md" in later
    assert f"共 {NOTE_LINES} 行" in later
    assert f"{len(LONG_NOTE)} 字符" in later

    reading, answering = traces(vault)
    assert "第 1 段记录" in reading["steps"][0]["tool_calls"][0]["result"]
    folded_prompt = [m for m in answering["prompt"]["messages"] if m.get("role") == "tool"]
    assert "已折叠" in folded_prompt[-1]["content"]


@pytest.mark.anyio
async def test_a_folded_search_keeps_its_query_and_its_hit_paths(tmp_path: Path, fake_model):
    """A stub is only useful if it says what was asked and what came back.

    The model must be able to decide "I already searched that and these notes matched", instead of
    spending a step to rediscover it — and to re-run the same query when it needs the snippets.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base, agent_table="fold_char_threshold = 200")
    for index in range(4):
        (vault / f"方舟{index}.md").write_text(f"# 方舟{index}\n方舟计划第 {index} 条记录。\n", encoding="utf-8")
    fake_model.script = [
        tool_call("mcp__ark-core__search", "c1", query="方舟计划", limit=4),
        {"content": "搜到了。"},
        {"content": "再答一次。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "搜一下方舟计划")
    await run_turn(agent, "接着说")

    stub = tool_content(fake_model.requests[-1], "c1")
    assert "已折叠" in stub
    # The query, so the model knows what it already asked.
    assert "方舟计划" in stub
    # The hit paths, so it knows which notes matched without re-searching.
    for index in range(4):
        assert f"方舟{index}.md" in stub, index


@pytest.mark.anyio
async def test_a_loaded_skill_body_is_never_folded(tmp_path: Path, fake_model):
    """A Skill body is an operating instruction, not evidence: folding it would take the rules away.

    The body does not travel as a tool message (ticket 06 mounts it in the system area and leaves
    a short receipt), so the guarantee to pin is the one that matters: many turns later, the rules
    the model is given are still whole. Folding or trimming them would silently drop instructions.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base, agent_table="fold_char_threshold = 100")
    skill = "---\nname: demo\ndescription: 演示\n---\n" + "\n".join(f"规则 {i}：必须照做。" for i in range(60))
    (vault / ".agents" / "skills" / "demo").mkdir(parents=True)
    (vault / ".agents" / "skills" / "demo" / "SKILL.md").write_text(skill, encoding="utf-8")
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "ark_load_skill", "arguments": json.dumps({"name": "demo"})},
                }
            ]
        },
        {"content": "加载了。"},
        {"content": "再答一次。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "用 demo 技能")
    await run_turn(agent, "接着说")

    system = fake_model.requests[-1]["messages"][0]
    assert system["role"] == "system"
    assert "已折叠" not in system["content"]
    assert "规则 0：必须照做。" in system["content"]
    assert "规则 59：必须照做。" in system["content"]


@pytest.mark.anyio
async def test_the_session_record_never_holds_a_tool_body(tmp_path: Path, fake_model):
    """The record is the conversation, not the receipts: it stays readable and stays light.

    Replaying a stale search result into a later turn would mislead the model, so the session file
    keeps which tools ran, never what they returned.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base)
    (vault / "长笔记.md").write_text(LONG_NOTE, encoding="utf-8")
    fake_model.script = [read("c1", "长笔记.md"), {"content": "读完了。"}]
    agent = agent_for(vault, config)

    await run_turn(agent, "读一下长笔记")

    record = session_store.load(vault, "projection")
    assert record is not None
    turn = record["turns"][0]
    # The record names where the call aimed (the restart micro-summary's `target`), never a body.
    assert turn["tools"] == [{"tool": "mcp__ark-core__read", "ok": True, "target": "长笔记.md"}]
    assert "第 1 段记录" not in json.dumps(record, ensure_ascii=False)


@pytest.mark.anyio
async def test_a_folded_collected_article_keeps_its_source_and_title(tmp_path: Path, fake_model):
    """An article receipt's stub names where it came from and how long it was.

    A collected article is read once and then re-read from the saved note; the stub is what tells
    the model that the body it remembers came from this URL, under this title. A publish extension
    is not in this vault, so the stub itself is exercised — it is a pure function of the tool, its
    arguments, the receipt and Core's `_meta`, which is what makes folding free.
    """
    from ark_agent.projection import stub

    receipt = json.dumps(
        {
            "title": "方舟计划的三月",
            "author": "小林",
            "canonical_url": "https://example.com/方舟计划",
            "markdown": "正文" * 300,
        },
        ensure_ascii=False,
    )

    rendered = stub(
        "mcp__ark-core__article_fetch",
        {"url": "https://example.com/方舟计划"},
        receipt,
        meta=None,
    )

    assert "已折叠" in rendered
    assert "https://example.com/方舟计划" in rendered  # the source
    assert "方舟计划的三月" in rendered  # the title, so the note can be found again
    assert f"原 {len(receipt)} 字符" in rendered  # the original length


def outline_receipt(sections: int = 40) -> str:
    """An `outline` receipt shaped exactly like Core's: the numbers plus the heading tree."""
    headings = [
        {
            "level": 2,
            "title": f"第 {n} 节",
            "start_line": 3 * n,
            "end_line": 3 * n + 2,
            "char_count": 40,
        }
        for n in range(1, sections + 1)
    ]
    return json.dumps(
        {
            "path": "笔记/方舟计划.md",
            "total_lines": 319,
            "content_hash": "9f2c1a7b" + "0" * 56,
            "frontmatter_keys": [],
            "summary": None,
            "headings": headings,
        },
        ensure_ascii=False,
    )


def test_an_outline_stub_keeps_the_numbers_a_re_read_needs_and_drops_the_tree():
    """Folding an outline must not rebuild it: the stub is a pointer with the anchors to aim it."""
    from ark_agent.projection import stub

    receipt = outline_receipt()

    rendered = stub("mcp__ark-core__outline", {"path": "笔记/方舟计划.md"}, receipt, meta=None)

    assert "已折叠" in rendered
    assert "笔记/方舟计划.md" in rendered
    assert "共 319 行" in rendered
    assert "9f2c1a7b" in rendered  # the content hash, so the next write can pin it
    # A couple of heading anchors, ranges included, so one `read(range=...)` finds the section.
    assert "`第 1 节` [3, 5]" in rendered
    assert "`第 2 节` [6, 8]" in rendered
    assert "个" in rendered  # how many there are in total
    # Not a compressed outline: the tail of the tree is gone.
    assert "第 40 节" not in rendered
    assert len(rendered) < len(receipt) / 3


def test_an_outline_stub_is_the_same_text_every_time():
    """Determinism is what makes folding free: the same receipt always folds to the same stub."""
    from ark_agent.projection import stub

    receipt = outline_receipt()

    first = stub("mcp__ark-core__outline", {"path": "笔记/方舟计划.md"}, receipt, meta=None)
    again = stub("mcp__ark-core__outline", {"path": "笔记/方舟计划.md"}, receipt, meta=None)

    assert first == again
    # The `mcp__<server>__` prefix only names the tool; the anchors are the same either way.
    unprefixed = stub("outline", {"path": "笔记/方舟计划.md"}, receipt, meta=None)
    assert first.splitlines()[1:] == unprefixed.splitlines()[1:]


def test_a_receipt_that_is_not_an_outline_falls_back_to_the_generic_anchors():
    """An outline-shaped request that answered with something else must not crash the stub."""
    from ark_agent.projection import stub

    rendered = stub("mcp__ark-core__outline", {"path": "笔记/坏.md"}, "not json at all", meta=None)

    assert "已折叠" in rendered
    assert "笔记/坏.md" in rendered


@pytest.mark.anyio
async def test_a_read_inside_one_turn_stays_whole_until_the_recent_window_passes(
    tmp_path: Path, fake_model
):
    """`keep_recent_steps` is a step window, not only a turn boundary.

    In one long turn the model reads a note, then takes more steps. With
    `keep_recent_steps = 1`, the very next step still sees the body; two steps later it is a stub.
    """
    vault, config = make_vault(
        tmp_path,
        fake_model.api_base,
        agent_table="fold_char_threshold = 200\nkeep_recent_steps = 1",
    )
    (vault / "长笔记.md").write_text(LONG_NOTE, encoding="utf-8")
    fake_model.script = [
        read("c1", "长笔记.md"),
        read("c2", "长笔记.md", range=[1, 1]),
        read("c3", "长笔记.md", range=[2, 2]),
        {"content": "都读完了。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "读几行长笔记")

    # Step 2 is one step after the read: inside the window.
    assert "第 1 段记录" in tool_content(fake_model.requests[1], "c1")
    # Step 3 is two steps after it: outside the window, so the body is a stub.
    later = tool_content(fake_model.requests[2], "c1")
    assert "已折叠" in later
    assert "第 1 段记录" not in later
    # The read that just ran (step 2) is still whole in that same request.
    assert "第 1 行：方舟计划" in tool_content(fake_model.requests[2], "c2")


@pytest.mark.anyio
async def test_a_write_receipt_and_a_short_read_are_never_folded(tmp_path: Path, fake_model):
    """Only stale *read* receipts fold: a write is the evidence something happened, and a short
    receipt costs nothing. Both reach the later request as they were."""
    vault, config = make_vault(tmp_path, fake_model.api_base, agent_table="fold_char_threshold = 50")
    (vault / "短笔记.md").write_text("# 短\n有一句话。", encoding="utf-8")
    long_body = "正文" * 400
    fake_model.script = [
        {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "call_write",
                    "type": "function",
                    "function": {
                        "name": "mcp__ark-core__write",
                        "arguments": json.dumps(
                            {"path": "新笔记.md", "content": long_body, "mode": "create"}, ensure_ascii=False
                        ),
                    },
                },
                {
                    "index": 1,
                    "id": "call_read",
                    "type": "function",
                    "function": {
                        "name": "mcp__ark-core__read",
                        "arguments": json.dumps({"path": "短笔记.md"}, ensure_ascii=False),
                    },
                },
            ]
        },
        {"content": "建好了。"},
        {"content": "再答一次。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "建一篇新笔记并读短的")
    await run_turn(agent, "接着说")
    request = fake_model.requests[-1]

    written = tool_content(request, "call_write")
    assert "已折叠" not in written
    assert written == "wrote 新笔记.md"

    short = tool_content(request, "call_read")
    assert "已折叠" not in short
    assert "有一句话。" in short


@pytest.mark.anyio
async def test_a_read_receipt_carries_the_line_navigation_core_reported(tmp_path: Path, fake_model):
    """Core keeps the body pure Markdown and puts the numbers in `_meta`; the model view renders them.

    Without the header a model that read lines 3–4 of a six-line note cannot tell whether the note
    continues, so it re-reads the whole file or guesses.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base)
    (vault / "六行.md").write_text("\n".join(f"第 {i} 行" for i in range(1, 7)) + "\n", encoding="utf-8")
    fake_model.script = [read("call_read", "六行.md", range=[3, 4]), {"content": "看到了。"}]
    agent = agent_for(vault, config)

    await run_turn(agent, "只读第 3 到 4 行")

    sent = tool_content(fake_model.requests[-1], "call_read")
    assert sent.startswith("[read 六行.md 第 3–4 行 / 共 6 行]")
    assert "第 3 行" in sent and "第 4 行" in sent
    assert "第 5 行" not in sent


@pytest.mark.anyio
async def test_an_overlong_json_receipt_is_trimmed_by_items_not_by_characters(
    tmp_path: Path, fake_model
):
    """A JSON receipt over the step cap keeps whole items: hits drop entire, the count is stated.

    `search` answers with one hit per content item, so the receipt the agent holds is a row of
    JSON documents joined by newlines. A character slice would cut the last hit in half.
    """
    vault, config = make_vault(tmp_path, fake_model.api_base, agent_table="max_tool_result_chars = 400")
    for index in range(30):
        (vault / f"命中{index:02d}.md").write_text(f"# 命中{index:02d}\n方舟计划第 {index} 条。\n", encoding="utf-8")
    fake_model.script = [
        tool_call("mcp__ark-core__search", "call_search", query="方舟计划", limit=30),
        {"content": "搜到了。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "搜一下方舟计划")

    sent = tool_content(fake_model.requests[-1], "call_search")
    assert len(sent) <= 400
    payload = json.loads(sent)  # one parseable document: the envelope never leaves a half hit
    assert isinstance(payload, list)
    *hits, marker = payload
    assert hits and all(isinstance(hit.get("path"), str) for hit in hits)
    assert marker["_omitted"]["total"] == 30
    assert marker["_omitted"]["omitted"] == 30 - len(hits)


@pytest.mark.anyio
async def test_an_overlong_text_receipt_keeps_its_head_and_its_closing_conclusion(
    tmp_path: Path, fake_model
):
    """A long note keeps both ends: the head says what it is, the tail holds the conclusion that a
    hard character slice used to cut off silently."""
    vault, config = make_vault(tmp_path, fake_model.api_base, agent_table="max_tool_result_chars = 2000")
    lines = [f"第 {i} 行：过程记录。" for i in range(1, 400)]
    lines.append("结论：方舟计划在三月启动。")
    (vault / "长过程.md").write_text("\n".join(lines), encoding="utf-8")
    fake_model.script = [read("call_read", "长过程.md"), {"content": "读完了。"}]
    agent = agent_for(vault, config)

    await run_turn(agent, "读一下长过程")

    sent = tool_content(fake_model.requests[-1], "call_read")
    assert len(sent) <= 2000
    assert "第 1 行：过程记录。" in sent
    assert "结论：方舟计划在三月启动。" in sent
    assert "中间省略" in sent and "行" in sent


@pytest.mark.anyio
async def test_a_full_trace_shows_each_request_as_the_model_received_it(tmp_path: Path, fake_model):
    """`full` records the real view per step, the standing area included, and what folding changed.

    A trace that recorded the buffer would answer "what did this turn hold", not the question a
    reader actually has: what did the model see when it answered this.
    """
    vault, config = make_vault(
        tmp_path, fake_model.api_base, core_table='trace = "full"', agent_table="fold_char_threshold = 500"
    )
    (vault / "长笔记.md").write_text(LONG_NOTE, encoding="utf-8")
    fake_model.script = [
        read("call_read", "长笔记.md"),
        {"content": "读完了。"},
        {"content": "第二次回答。"},
    ]
    agent = agent_for(vault, config)

    await run_turn(agent, "读一下长笔记")
    await run_turn(agent, "接着说")

    reading, answering = traces(vault)

    # Each step carries the messages it actually sent, system area included.
    first_view = reading["steps"][0]["view"]
    assert first_view[0]["role"] == "system"
    assert any("常驻层" in str(message.get("content")) for message in first_view if message["role"] == "system")
    # Step 1 of the first turn has no tool message yet: the read has not run.
    assert not [message for message in first_view if message["role"] == "tool"]

    # The next turn's step 1 sent a stub, and the trace says which receipt it replaced.
    later_step = answering["steps"][0]
    sent_tool = [message for message in later_step["view"] if message["role"] == "tool"][0]
    assert "已折叠" in sent_tool["content"]
    assert later_step["projection"]["folded"][0]["call_id"] == "call_read"
    assert later_step["projection"]["folded"][0]["original_chars"] == len(LONG_NOTE)
    # The turn's recorded prompt is that same view, not the buffer.
    prompt_tools = [m for m in answering["prompt"]["messages"] if m.get("role") == "tool"]
    assert "已折叠" in prompt_tools[0]["content"]
    # The raw receipt is kept where it was actually read.
    assert "第 1 段记录" in reading["steps"][0]["tool_calls"][0]["result"]
