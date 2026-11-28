"""The workbench focus and the reference chips through a real `ark serve` (black-box).

Every observation is public: the request bodies FakeModel recorded, the SSE event stream, and
the files under `.ark/`. The iron rule under test: the focus rides one turn's model requests
only — a later turn with a different page must hold none of it, and the session file must
never hold any of it.
"""

import json
from pathlib import Path

import httpx2

from ark_core.case_grade import WORKBENCH_MARK_CLOSE, WORKBENCH_MARK_OPEN
from test_confirmation import CORE_TOML, ENV, events, tool_call

SESSION = "workbench-chat"

MARK_PAGE_ONE = "第一页独特选区标识"
MARK_PAGE_TWO = "第二页独特选区标识"
ATTACHMENT_TITLE_ONE = "第一页条目标题"


def toml(api_base: str, *, core_keys: str = "", agent_keys: str = "") -> str:
    body = f"{core_keys}\n" + CORE_TOML.format(api_base=api_base)
    return body + (f"\n[agent]\n{agent_keys}\n" if agent_keys else "")


def chat(server, text: str, workbench: dict | None):
    """Open a streaming chat that carries an optional workbench focus."""
    ark: dict = {"session_id": SESSION}
    if workbench is not None:
        ark["workbench"] = workbench
    body = {"model": "ark", "stream": True, "messages": [{"role": "user", "content": text}], "ark": ark}
    client = httpx2.Client(headers=server.headers, timeout=60)
    return client, client.stream("POST", f"{server.base}/v1/chat/completions", json=body)


def run_turn(server, text: str, workbench: dict | None) -> list[tuple[str, dict]]:
    client, ctx = chat(server, text, workbench)
    with client, ctx as response:
        assert response.status_code == 200, response.read()
        return list(events(response))


def block_messages(request: dict) -> list[str]:
    """The injected focus blocks a request carried, in order."""
    return [
        message["content"]
        for message in request["messages"]
        if message.get("role") == "user" and WORKBENCH_MARK_OPEN in str(message.get("content") or "")
    ]


def user_messages(request: dict) -> list[str]:
    return [
        message["content"]
        for message in request["messages"]
        if message.get("role") == "user" and WORKBENCH_MARK_OPEN not in str(message.get("content") or "")
    ]


def session_file(vault: Path) -> str:
    path = vault / ".ark" / "sessions" / f"{SESSION}.json"
    return path.read_text(encoding="utf-8")


def test_two_turns_of_workbench_leave_no_old_page_behind(start_serve, fake_model):
    """Turn 1's focus rides turn 1's request; turn 2 with another page holds none of it.

    The three places the focus must never reach: a later request's messages, the session file,
    and the conversation buffer the next turn is built from.
    """
    server = start_serve(
        toml=toml(fake_model.api_base, core_keys='trace = "full"'), env=ENV
    )
    fake_model.script = [{"content": "第一页的答复"}, {"content": "第二页的答复"}]
    focus_one = {
        "active_note": {
            "path": "页一.md",
            "visible_range": [3, 7],
            "selection": MARK_PAGE_ONE,
            "open_annotations_count": 2,
        },
        "attachments": [
            {"kind": "collect", "id": "c-1", "path": "收件箱/采集/页一条目.md", "title": ATTACHMENT_TITLE_ONE, "snippet": "第一页条目摘录"}
        ],
    }

    run_turn(server, "第一轮问题", focus_one)

    first = fake_model.requests[0]
    blocks = block_messages(first)
    assert len(blocks) == 1
    assert blocks[0].count(WORKBENCH_MARK_OPEN) == 1 and blocks[0].count(WORKBENCH_MARK_CLOSE) == 1
    assert "页一.md" in blocks[0] and MARK_PAGE_ONE in blocks[0]
    assert "可见行区间：3–7 行" in blocks[0] and "未解决批注：2 条" in blocks[0]
    assert ATTACHMENT_TITLE_ONE in blocks[0] and "c-1" in blocks[0]
    # The block rides *above* the user's own message, which stays byte-identical.
    assert user_messages(first) == ["第一轮问题"]
    assert first["messages"].index({"role": "user", "content": blocks[0]}) == len(first["messages"]) - 2

    focus_two = {"active_note": {"path": "页二.md", "selection": MARK_PAGE_TWO}}
    run_turn(server, "第二轮问题", focus_two)

    later = fake_model.requests[-1]
    later_blocks = block_messages(later)
    assert len(later_blocks) == 1
    assert "页二.md" in later_blocks[0] and MARK_PAGE_TWO in later_blocks[0]
    # Zero residue: not in the block, not in any other message of the request.
    dumped = json.dumps(later, ensure_ascii=False)
    for residue in ("页一.md", MARK_PAGE_ONE, ATTACHMENT_TITLE_ONE, "c-1", "收件箱/采集/页一条目.md", "第一页条目摘录"):
        assert residue not in dumped, residue

    # The session file keeps the conversation, never the focus of either turn.
    record = session_file(server.vault)
    assert "第一轮问题" in record and "第二页的答复" in record
    for secret in ("页一.md", "页二.md", MARK_PAGE_ONE, MARK_PAGE_TWO, ATTACHMENT_TITLE_ONE, WORKBENCH_MARK_OPEN):
        assert secret not in record, secret

    # The trace records what was actually sent - the block included, honestly - while the
    # projection account names the injection.
    traces = sorted((server.vault / ".ark" / "traces").rglob("*.json"), key=lambda p: p.stat().st_mtime)
    assert len(traces) == 2
    first_trace = json.loads(traces[0].read_text(encoding="utf-8"))
    sent_view = json.dumps(first_trace["steps"][0]["view"], ensure_ascii=False)
    assert WORKBENCH_MARK_OPEN in sent_view and MARK_PAGE_ONE in sent_view
    assert first_trace["steps"][0]["projection"]["workbench"] is True
    second_trace = json.loads(traces[1].read_text(encoding="utf-8"))
    later_sent = json.dumps(second_trace["steps"][0]["view"], ensure_ascii=False)
    assert MARK_PAGE_ONE not in later_sent and MARK_PAGE_TWO in later_sent


def test_references_arrive_before_the_answer_and_dedupe_by_path(start_serve, fake_model):
    """A settled search/read pushes its note paths at once; the body streams only afterwards.

    One note matched on two lines is one chip; a note referenced twice in one turn sends once.
    """
    server = start_serve(toml=toml(fake_model.api_base), env=ENV)
    (server.vault / "方舟.md").write_text(
        "# 方舟\n\n## 背景\n方舟计划的起点记录。\n\n## 结论\n方舟计划的收尾记录。\n", encoding="utf-8"
    )
    (server.vault / "计划.md").write_text("# 计划\n方舟计划的时间表。\n", encoding="utf-8")
    (server.vault / "日志.md").write_text("# 日志\n今天写了执行记录。\n", encoding="utf-8")
    fake_model.script = [
        tool_call("mcp__ark-core__search", "c1", query="方舟计划", limit=5),
        tool_call("mcp__ark-core__read", "c2", path="方舟.md"),
        tool_call("mcp__ark-core__read", "c3", path="日志.md"),
        {"content": "综合两个来源的正文答复。"},
    ]

    seen = run_turn(server, "查一下方舟计划再读相关笔记", None)

    kinds = [name for name, _ in seen]
    refs = [data for name, data in seen if name == "ark.references"]
    assert len(refs) == 2

    first = refs[0]["references"]
    paths = [ref["path"] for ref in first]
    assert sorted(paths) == ["方舟.md", "计划.md"]
    assert len(paths) == len(set(paths))  # however many hits a note earned, it is sent once
    assert all("title" in ref for ref in first)
    assert all("section" in ref for ref in first)

    # The `read` of a note the search already named adds nothing; a new path pushes at once.
    assert refs[1] == {"references": [{"path": "日志.md"}]}

    # Ordering: each batch right after its settlement, always before the first body chunk. A
    # relayed role/tool_calls chunk carries no content, so the body starts at the first one that does.
    def has_content(entry: tuple[str, dict]) -> bool:
        name, data = entry
        choices = data.get("choices") or [{}]
        return name == "chunk" and bool((choices[0].get("delta") or {}).get("content"))

    first_body = next(i for i, entry in enumerate(seen) if has_content(entry))
    assert kinds.index("ark.tool_result") < kinds.index("ark.references")
    assert kinds.index("ark.references") < first_body
    assert kinds.count("ark.references") == 2
