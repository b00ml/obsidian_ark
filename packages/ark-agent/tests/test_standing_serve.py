"""The standing layer and the explicit slash Skill, seen through a real `ark serve`.

Every observation is public: the request bodies the FakeModel receives, the thread files under
`ark/threads/`, and the SSE events. Nothing here reads an agent attribute.
"""

import hashlib
import json
import re
import subprocess
from pathlib import Path

from test_confirmation import CORE_TOML, ENV, chat, events, tool_call
from test_operation_isolation_serve import mcp

REPO = Path(__file__).resolve().parents[3]
THREADS = "ark/threads"
ECHO_BACKEND = '''async def setup(ctx):
    await ctx.context("今天的三件事：写作、评审、复盘。" * 3)
'''


def run_turn(server, text, session_id="standing-chat"):
    """One streaming chat turn; returns the (event, data) pairs it emitted."""
    client, response = chat(server, text=text, session_id=session_id)
    with client, response as stream:
        assert stream.status_code == 200
        return list(events(stream))


def system_prompt(request):
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


def rev_of(server, slug):
    """A thread's `rev`: the first 16 hex digits of the SHA-256 of its file (design §5.3)."""
    text = (server.vault / THREADS / f"{slug}.md").read_bytes().decode("utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def rev_shown(request):
    """The `rev` the first model request was told to hand back to checkpoint."""
    found = re.search(r"rev: ([0-9a-f]{16})", system_prompt(request))
    return found.group(1) if found else None


def remember_confirmed(server, text):
    remembered = mcp(server, "remember", {"text": text, "kind": "preference", "host": "claude-code"})
    assert not remembered.is_error, remembered.content
    memory_id = remembered.content[0].text.split()[1]
    confirmed = mcp(server, "confirm", {"id": memory_id, "host": "claude-code"})
    assert not confirmed.is_error, confirmed.content
    return memory_id


def remember_inferred(server, text):
    remembered = mcp(server, "remember", {"text": text, "kind": "preference", "host": "claude-code"})
    assert not remembered.is_error, remembered.content
    return remembered.content[0].text.split()[1]


def checkpoint(server, thread, **arguments):
    result = mcp(server, "checkpoint", {"thread": thread, "host": "claude-code", **arguments})
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


def home_plugin(tmp_path, monkeypatch, name="echo"):
    """An enabled plugin publishing a context file, so the standing layer has today's context."""
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / name
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(ECHO_BACKEND, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        f'name = "{name}"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8")


def skill_marker(name):
    """The longest body line of a real Skill, independent of how the prompt renders it."""
    text = (REPO / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines()
             if line.strip() and not line.strip().startswith(("---", "name:", "description:"))]
    return max(lines, key=len)


def test_the_first_turn_already_carries_the_standing_layer(
    start_serve, fake_model, tmp_path, monkeypatch, save_manifest
):
    """One active thread, one confirmed memory, one inferred one and a plugin context.

    They all reach the first model request with no `resume` round trip; the inferred memory
    never does, and the pending update is announced.
    """
    home_plugin(tmp_path, monkeypatch)
    server = start_serve(
        toml=CORE_TOML.format(api_base=fake_model.api_base) + '\n[plugins]\nenabled = ["echo"]\n',
        env=ENV)
    remember_confirmed(server, "用户偏好先给结论，再展开细节。")
    inferred_id = remember_inferred(server, "用户可能喜欢周报里带图表。")
    checkpoint(server, "ark-v2-design", title="Ark v2 设计", state_patch={
        "当前假设": "- loop 放在 ark-agent", "未决问题": "- 常驻层预算定多少",
        "待定决策": "- 用进程内 resume", "下一步": "- 写首轮装配", "已确认": "- 共用同一个 Core"})
    stale = checkpoint(server, "ark-v2-design", base_rev="deadbeefdeadbeef",
                       state_patch={"下一步": "- 换宿主继续"})
    assert stale["status"] == "pending"
    rev = rev_of(server, "ark-v2-design")

    fake_model.script = [{"content": "好。"}]
    seen = run_turn(server, "这个方向怎么看？")
    system = system_prompt(fake_model.requests[0])

    assert "用户偏好先给结论，再展开细节。" in system
    assert "用户可能喜欢周报里带图表。" not in system and inferred_id not in system
    assert "Ark v2 设计" in system and "ark-v2-design" in system
    for line in ("- loop 放在 ark-agent", "- 常驻层预算定多少", "- 用进程内 resume",
                 "- 写首轮装配", "- 共用同一个 Core"):
        assert line in system, line
    assert f"rev: {rev}" in system
    assert "有 1 条待合并更新" in system
    assert "今天的三件事：写作、评审、复盘。" in system
    # The pre-load is server-side: the model never spent a step on it.
    assert len(fake_model.requests) == 1
    assert [data for event, data in seen if event == "ark.tool_result"] == []

    assert save_manifest({
        "confirmed_memory_shown": "用户偏好先给结论" in system,
        "inferred_memory_shown": "用户可能喜欢周报" in system,
        "thread_title_shown": "Ark v2 设计" in system,
        "rev_shown": rev_shown(fake_model.requests[0]) == rev,
        "pending_announced": "有 1 条待合并更新" in system,
        "plugin_context_shown": "今天的三件事" in system,
        "model_requests": len(fake_model.requests),
    }) == {
        "confirmed_memory_shown": True,
        "inferred_memory_shown": False,
        "thread_title_shown": True,
        "rev_shown": True,
        "pending_announced": True,
        "plugin_context_shown": True,
        "model_requests": 1,
    }


def test_several_active_threads_are_offered_not_silently_bound(
    start_serve, fake_model, save_manifest
):
    """Two active threads: the first request lists both candidates and binds neither."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    checkpoint(server, "ark-v2-design", title="Ark v2 设计",
               state_patch={"下一步": "- 写首轮装配"})
    checkpoint(server, "weekly-review", title="每周回顾", state_patch={"下一步": "- 定回顾模板"})

    run_turn(server, "帮我接上上周那个话题")
    system = system_prompt(fake_model.requests[0])

    assert "Ark v2 设计" in system and "每周回顾" in system
    assert "未自动绑定" in system
    assert "先问用户选哪一个" in system
    # Neither thread's checkpoint is in the standing layer, and no rev is claimed for one.
    assert "- 写首轮装配" not in system and "- 定回顾模板" not in system
    assert rev_shown(fake_model.requests[0]) is None

    assert save_manifest({
        "candidates_shown": ["Ark v2 设计" in system, "每周回顾" in system],
        "not_bound": "未自动绑定" in system,
        "asks_the_user": "先问用户选哪一个" in system,
        "no_state_leaked": ["- 写首轮装配" not in system, "- 定回顾模板" not in system],
        "no_rev": rev_shown(fake_model.requests[0]) is None,
    }) == {
        "candidates_shown": [True, True],
        "not_bound": True,
        "asks_the_user": True,
        "no_state_leaked": [True, True],
        "no_rev": True,
    }


def test_no_active_thread_still_carries_memory_and_says_so(start_serve, fake_model, save_manifest):
    """0 active threads: confirmed memory in, an explicit "no thread" note instead of a guess."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    remember_confirmed(server, "用户偏好先给结论，再展开细节。")

    run_turn(server, "随便聊聊")
    system = system_prompt(fake_model.requests[0])

    assert "用户偏好先给结论，再展开细节。" in system
    assert "没有活跃的话题线程" in system
    assert rev_shown(fake_model.requests[0]) is None

    assert save_manifest({
        "memory_shown": "用户偏好先给结论" in system,
        "no_thread_note": "没有活跃的话题线程" in system,
        "no_rev": rev_shown(fake_model.requests[0]) is None,
        "model_requests": len(fake_model.requests),
    }) == {
        "memory_shown": True,
        "no_thread_note": True,
        "no_rev": True,
        "model_requests": 1,
    }


def test_a_slash_skill_is_mounted_before_the_first_request(start_serve, fake_model, save_manifest):
    """/summarize makes the server read the Skill body itself, so the model need not call
    ark_load_skill."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    marker = skill_marker("summarize")

    seen = run_turn(server, "/summarize 笔记/a.md")
    system = system_prompt(fake_model.requests[0])

    assert marker in system
    assert "/summarize" in system
    assert [data for event, data in seen if event == "ark.tool_call"] == []
    assert len(fake_model.requests) == 1

    assert save_manifest({
        "skill_body_shown": marker in system,
        "names_the_skill": "/summarize" in system,
        "no_load_call": [data for event, data in seen if event == "ark.tool_call"] == [],
        "model_requests": len(fake_model.requests),
    }) == {
        "skill_body_shown": True,
        "names_the_skill": True,
        "no_load_call": True,
        "model_requests": 1,
    }


def test_an_unknown_slash_name_is_an_ordinary_message(start_serve, fake_model, save_manifest):
    """`/nosuchskill` matches no discovered Skill, so nothing is mounted and the text stands."""
    fake_model.script = [{"content": "好。"}]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)

    run_turn(server, "/nosuchskill 帮我看看 note.md")
    request = fake_model.requests[0]
    user = next(m["content"] for m in request["messages"] if m["role"] == "user")

    assert user == "/nosuchskill 帮我看看 note.md"
    assert "nosuchskill" not in system_prompt(request)
    assert "Skill 正文" not in system_prompt(request)

    assert save_manifest({
        "user_text_intact": user == "/nosuchskill 帮我看看 note.md",
        "nothing_mounted": "Skill 正文" not in system_prompt(request),
        "model_requests": len(fake_model.requests),
    }) == {
        "user_text_intact": True,
        "nothing_mounted": True,
        "model_requests": 1,
    }


def test_a_saved_checkpoint_and_an_undo_leave_the_cached_rev_fresh(
    start_serve, fake_model, save_manifest
):
    """Turn 1 saves with the rev it was given; an undo between turns must not leave that rev behind.

    A stale `rev` is not cosmetic: the next save would be filed as a pending update instead of
    being saved.
    """
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base), env=ENV)
    checkpoint(server, "standing-rev", title="断点刷新", state_patch={"下一步": "- 第一步"})
    original = rev_of(server, "standing-rev")
    seen = {}

    def checkpoint_call(body):
        seen["base_rev"] = rev_shown(body)
        return tool_call("mcp__ark-core__checkpoint", thread="standing-rev", host="ark-agent",
                         base_rev=seen["base_rev"],
                         state_patch={"下一步": "- 第二步", "当前假设": "- 用进程内 resume"})

    fake_model.script = [checkpoint_call, {"content": "存好了。"}]
    run_turn(server, "存一下进度")
    saved = rev_of(server, "standing-rev")
    assert seen["base_rev"] == original and saved != original

    commit = subprocess.check_output(
        ["git", "log", "-1", "--format=%H", "--", f"{THREADS}/standing-rev.md"],
        cwd=server.vault, text=True, encoding="utf-8").strip()
    undone = mcp(server, "undo", {"commit": commit, "host": "obsidian"})
    assert not undone.is_error, undone.content
    reverted = rev_of(server, "standing-rev")
    assert reverted == original

    fake_model.script = [{"content": "好。"}]
    run_turn(server, "继续")
    second = fake_model.requests[-1]

    assert rev_shown(second) == reverted
    assert "- 第一步" in system_prompt(second)

    assert save_manifest({
        "saved_with_the_rev_it_was_given": seen["base_rev"] == original,
        "thread_really_changed": saved != original,
        "undo_restored_the_file": reverted == original,
        "next_turn_rev": rev_shown(second) == reverted,
        "next_turn_state": "- 第一步" in system_prompt(second),
    }) == {
        "saved_with_the_rev_it_was_given": True,
        "thread_really_changed": True,
        "undo_restored_the_file": True,
        "next_turn_rev": True,
        "next_turn_state": True,
    }
