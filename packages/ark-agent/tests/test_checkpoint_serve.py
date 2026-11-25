"""Session end saving a checkpoint, seen through a real `ark serve` and a scripted FakeModel.

Everything asserted here is public: the request bodies FakeModel received (which model, what input),
the thread files under `ark/threads/`, `git log`, the `.ark/` usage files, and the `/end` response.
"""

import json

import httpx2
import pytest

from test_confirmation import ENV as CHAT_ENV, chat, events, tool_call
from test_operation_isolation_serve import mcp
from test_standing_serve import checkpoint, rev_of

THREADS = "ark/threads"
MODEL_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{base}"\n'
    'extract = "openai/fake-extract"\nextract_api_base = "{base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n\n"
    "[budget.extract]\ndaily_tokens = 100000\n"
)
AGENT_ONLY_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = CHAT_ENV + "ARK_EXTRACT_TIMEOUT_SECONDS=5\n"
MARKER = "旧工具输出的唯一标记"
ORGANISED = {
    "thread": "ark-v2-design",
    "title": "Ark v2 设计",
    "state_patch": {
        "当前假设": "- loop 放在 ark-agent",
        "未决问题": "- 常驻层预算定多少",
        "下一步": "- 写首轮装配",
    },
}


@pytest.fixture
def serve(start_serve, fake_model):
    """Factory: a real serve wired to the fake model, with or without an extraction pool."""

    def make(model: bool = True):
        toml = (MODEL_TOML if model else AGENT_ONLY_TOML).format(base=fake_model.api_base)
        notes = {f"笔记/长文{i}.md": f"# 长文{i}\n\n{MARKER} " + "正文内容" * 300 for i in range(2)}
        return start_serve(toml=toml, env=ENV, files=notes)

    return make


def turn(fake_model, server, text, session_id):
    """Drive one chat turn; the caller has already appended the replies it needs to the script."""
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def end(server, session_id):
    """POST /v1/sessions/<id>/end; returns the parsed body."""
    response = httpx2.post(f"{server.base}/v1/sessions/{session_id}/end", headers=server.headers, timeout=60)
    assert response.status_code == 200, response.text
    return response.json()


def read_a_note():
    """A turn that reads a long note: its result body is what the organising input must not carry."""
    return tool_call("mcp__ark-core__read", call_id="call_read", path="笔记/长文0.md")


def write_a_note(path="笔记/结论.md"):
    return tool_call(
        "mcp__ark-core__write",
        call_id="call_write",
        path=path,
        content="# 结论\n\n采纳方案甲。\n",
        mode="create",
        host="ark-agent",
    )


def thread_file(server, slug="ark-v2-design"):
    return server.vault / THREADS / f"{slug}.md"


def organising_requests(fake_model):
    """The model requests whose prompt is the organising one."""
    return [request for request in fake_model.requests if "整理输入" in json.dumps(request, ensure_ascii=False)]


def extraction_requests(fake_model):
    """The model requests whose prompt is the memory extraction one."""
    return [request for request in fake_model.requests if "长期记忆候选" in json.dumps(request, ensure_ascii=False)]


def prompt_of(request):
    return "\n".join(message["content"] for message in request["messages"])


def test_the_organising_call_goes_to_the_extract_model_with_cleaned_input(serve, fake_model, save_manifest):
    """The session's end is organised by the extraction model, from words and conclusions only."""
    server = serve()
    fake_model.script = [
        read_a_note(),
        {"content": "读完了，结论是采纳方案甲。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": "[]"},
    ]
    turn(fake_model, server, "查一下那篇长文，然后给结论", "chat-1")

    result = end(server, "chat-1")

    organised = organising_requests(fake_model)
    assert len(organised) == 1
    assert organised[0]["model"] == "fake-extract"
    prompt = prompt_of(organised[0])
    assert "查一下那篇长文，然后给结论" in prompt
    assert "读完了，结论是采纳方案甲。" in prompt
    assert MARKER not in prompt and "正文内容正文内容" not in prompt

    assert result["status"] == "saved"
    text = thread_file(server).read_text(encoding="utf-8")
    for section in ("## 当前假设\n\n- loop 放在 ark-agent", "## 未决问题\n\n- 常驻层预算定多少",
                    "## 下一步\n\n- 写首轮装配"):
        assert section in text, section
    assert "updated_by: ark-agent" in text

    assert save_manifest({
        "organised_by": organised[0]["model"],
        "user_words_in": "查一下那篇长文，然后给结论" in prompt,
        "conclusion_in": "读完了，结论是采纳方案甲。" in prompt,
        "tool_output_out": MARKER not in prompt,
        "status": result["status"],
        "sections": [line in text for line in ("## 当前假设", "## 未决问题", "## 下一步")],
        "host": "updated_by: ark-agent" in text,
    }) == {
        "organised_by": "fake-extract",
        "user_words_in": True,
        "conclusion_in": True,
        "tool_output_out": True,
        "status": "saved",
        "sections": [True, True, True],
        "host": True,
    }


def test_the_organising_call_and_the_extraction_share_one_daily_pool(serve, fake_model):
    """Two model calls for one session end, counted once: one pool, not two silent ones."""
    server = serve()
    fake_model.tokens = 100
    fake_model.script = [
        {"content": "好。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": json.dumps([{"text": "用户偏好先给结论。", "kind": "preference", "quote": "先给结论"}],
                               ensure_ascii=False)},
    ]
    turn(fake_model, server, "以后回答先给结论", "chat-1")

    result = end(server, "chat-1")

    usage = json.loads((server.vault / ".ark" / "extract-usage.json").read_text(encoding="utf-8"))
    assert usage["tokens"] == 200  # the organising call and the extraction, both metered
    assert result["status"] == "saved"
    assert result["extract_result"]["status"] == "done"
    assert len(result["extract_result"]["ids"]) == 1
    assert len(extraction_requests(fake_model)) == 1


def test_a_stale_base_rev_is_kept_as_a_pending_update_and_never_overwrites(serve, fake_model):
    """Another host saved after this session read the rev: the agent's save must not win."""
    server = serve()
    checkpoint(server, "ark-v2-design", title="Ark v2 设计", state_patch={"下一步": "- 别人的一步"})
    fake_model.script = [
        {"content": "好。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": "[]"},
    ]
    turn(fake_model, server, "接着那个话题", "chat-1")
    checkpoint(server, "ark-v2-design", base_rev=rev_of(server, "ark-v2-design"), state_patch={"下一步": "- 别人后存的一步"})
    before = thread_file(server).read_text(encoding="utf-8")

    result = end(server, "chat-1")

    assert result["status"] == "pending"
    assert result["pending_id"]
    assert "pending" in result["reason"]
    assert thread_file(server).read_text(encoding="utf-8") == before
    assert "- 写首轮装配" not in before
    pending = sorted((server.vault / THREADS / "ark-v2-design.pending").glob("*.md"))
    assert len(pending) == 1
    assert "写首轮装配" in pending[0].read_text(encoding="utf-8")
    assert "updated_by: claude-code" in before  # the other host's own save is what stands


def test_an_unusable_organising_reply_is_never_reported_as_saved(serve, fake_model):
    """A malformed or empty answer is an error, not a silent "saved" with nothing written."""
    server = serve()
    fake_model.script = [{"content": "好。"}, {"content": "抱歉，我无法整理"}, {"content": "[]"}]
    turn(fake_model, server, "随便聊聊", "chat-1")

    result = end(server, "chat-1")

    assert result["status"] == "skipped"
    assert result["reason"]
    assert not thread_file(server).exists()


def test_a_section_outside_the_five_is_refused_and_nothing_is_written(serve, fake_model):
    """A patch with a made-up section name must not reach Core: it would be a malformed breakpoint."""
    server = serve()
    fake_model.script = [
        {"content": "好。"},
        {"content": json.dumps({"thread": "ark-v2-design", "state_patch": {"备注": "随手记"}}, ensure_ascii=False)},
        {"content": "[]"},
    ]
    turn(fake_model, server, "随便聊聊", "chat-1")

    result = end(server, "chat-1")

    assert result["status"] == "skipped"
    assert "备注" in result["reason"]
    assert not thread_file(server).exists()


def test_a_failed_extraction_leaves_the_checkpoint_saved(serve, fake_model):
    """Two independent results: the breakpoint is saved even when memory extraction fails."""
    server = serve()
    fake_model.script = [
        {"content": "好。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": "这不是 JSON"},
    ]
    turn(fake_model, server, "接着那个话题", "chat-1")

    result = end(server, "chat-1")

    assert result["status"] == "saved"
    assert result["extract_result"]["status"] == "failed"
    assert result["extract_result"]["reason"]
    assert thread_file(server).exists()


def test_without_an_extraction_pool_the_chat_model_organises_and_the_agent_budget_pays(serve, fake_model):
    """No [model] extract and no [budget.extract]: the session end still saves, as it always did."""
    server = serve(model=False)
    fake_model.script = [
        {"content": "好。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
    ]
    turn(fake_model, server, "接着那个话题", "chat-1")

    result = end(server, "chat-1")

    assert result["status"] == "saved"
    assert organising_requests(fake_model)[0]["model"] == "fake-chat"
    assert result["extract_result"]["status"] == "skipped"
    assert not (server.vault / ".ark" / "extract-usage.json").exists()
    daily = json.loads((server.vault / ".ark" / "agent-daily-usage.json").read_text(encoding="utf-8"))
    assert daily["tokens"] >= 100  # the organising call is charged against the agent's own budget
    assert thread_file(server).exists()


def test_another_host_can_pick_the_thread_up_after_the_agent_saved_it(serve, fake_model):
    """Cross-host restore: what the agent saved is what `resume` hands the next host."""
    server = serve()
    fake_model.script = [
        write_a_note(),
        {"content": "写好了。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": "[]"},
    ]
    turn(fake_model, server, "把结论写下来", "chat-1")
    assert end(server, "chat-1")["status"] == "saved"

    resumed = mcp(server, "resume", {"thread": "ark-v2-design"})
    assert not resumed.is_error, resumed.content
    data = json.loads(resumed.content[0].text)

    assert data["state"]["下一步"] == "- 写首轮装配"
    assert data["state"]["当前假设"] == "- loop 放在 ark-agent"
    assert data["thread"]["updated_by"] == "ark-agent"
    assert data["rev"] == rev_of(server, "ark-v2-design")


def test_the_organising_input_names_the_paths_the_session_wrote(serve, fake_model):
    """A checkpoint summarises what changed on disk, so a write path belongs in its input."""
    server = serve()
    fake_model.script = [
        write_a_note("笔记/结论.md"),
        {"content": "写好了。"},
        {"content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"content": "[]"},
    ]
    turn(fake_model, server, "把结论写下来", "chat-1")

    end(server, "chat-1")

    prompt = prompt_of(organising_requests(fake_model)[0])
    written = prompt.split("本轮写入路径")[1].split("已有断点")[0]
    assert "笔记/结论.md" in written
    assert "笔记/长文0.md" not in prompt  # read, not written
