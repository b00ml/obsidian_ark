"""Two-layer context: what `resume` carries every session and what `recall` fetches on demand.

Observed through tool results and `git log` only.
"""

import re
import subprocess

ID_RE = re.compile(r"m-\d{8}-[a-z0-9]{4}")
MARK = "[推测，未确认]"


def subjects(vault) -> list[str]:
    out = subprocess.run(["git", "log", "--format=%s"], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").splitlines()


def ok(server, tool: str, **arguments) -> dict:
    result = server.call(tool, **arguments)
    assert not result.is_error, result.content
    return result.structured_content


def remember(server, text: str, kind: str = "preference", confirm: bool = False, **extra) -> str:
    reply = server.text("remember", text=text, kind=kind, **extra)
    found = ID_RE.search(reply)
    assert found, reply
    if confirm:
        server.text("confirm", id=found.group(), host="test")
    return found.group()


def resume(server, **arguments) -> dict:
    return ok(server, "resume", **arguments)


def memory_texts(resumed: dict) -> list[str]:
    return [m["text"] for m in resumed["memory"]]


def test_resume_carries_confirmed_memory_and_never_inferred(ark_server):
    sure = remember(ark_server, "用户偏好先看结论。", confirm=True)
    remember(ark_server, "用户可能喜欢深夜工作。")

    resumed = resume(ark_server)

    assert [m["id"] for m in resumed["memory"]] == [sure]
    assert memory_texts(resumed) == ["用户偏好先看结论。"]
    assert "深夜" not in str(resumed)


def test_an_inferred_entry_enters_resume_once_confirmed_and_leaves_when_downgraded(ark_server):
    memory_id = remember(ark_server, "用户使用 Windows。", kind="fact")
    assert resume(ark_server)["memory"] == []

    ark_server.text("confirm", id=memory_id, host="claude-code")
    assert [m["id"] for m in resume(ark_server)["memory"]] == [memory_id]

    ark_server.text("edit", id=memory_id, status="inferred", host="claude-code")
    assert resume(ark_server)["memory"] == []


def test_resume_carries_confirmed_memory_with_no_one_or_several_active_threads(ark_server):
    sure = remember(ark_server, "用户偏好先看结论。", confirm=True)

    none = resume(ark_server)
    assert [m["id"] for m in none["memory"]] == [sure]
    assert none["thread"] is None

    ok(ark_server, "checkpoint", thread="a", state_patch={"下一步": "- 甲"})
    one = resume(ark_server)
    assert [m["id"] for m in one["memory"]] == [sure]
    assert one["thread"]["slug"] == "a"
    assert one["state"]["下一步"] == "- 甲"
    assert one["rev"]

    ok(ark_server, "checkpoint", thread="b", state_patch={"下一步": "- 乙"})
    many = resume(ark_server)
    assert [m["id"] for m in many["memory"]] == [sure]
    assert many["thread"] is None
    assert {c["slug"] for c in many["candidates"]} == {"a", "b"}


def test_resume_of_a_named_thread_carries_memory_too(ark_server):
    sure = remember(ark_server, "用户偏好先看结论。", confirm=True)
    ok(ark_server, "checkpoint", thread="a", status="parked", state_patch={"下一步": "- 甲"})

    resumed = resume(ark_server, thread="a")

    assert [m["id"] for m in resumed["memory"]] == [sure]
    assert resumed["state"]["下一步"] == "- 甲"


def test_resume_budget_counts_cjk_as_one_token_and_other_text_as_four_characters(ark_server):
    remember(ark_server, "a" * 400, confirm=True)

    fits = resume(ark_server, budget=100)
    assert fits["memory"][0]["text"] == "a" * 400
    assert fits["truncated"] == []

    over = resume(ark_server, budget=99)
    assert over["memory"][0]["text"] != "a" * 400
    assert over["truncated"] == ["memory"]


def test_resume_budget_counts_each_cjk_character_as_a_token(ark_server):
    remember(ark_server, "甲" * 100, confirm=True)
    assert resume(ark_server, budget=100)["truncated"] == []

    assert resume(ark_server, budget=99)["truncated"] == ["memory"]


def test_resume_default_budget_is_2000_tokens(ark_server):
    remember(ark_server, "甲" * 2000, confirm=True)
    assert resume(ark_server)["truncated"] == []

    remember(ark_server, "乙" * 10, confirm=True)
    assert resume(ark_server)["truncated"] == ["memory"]


def test_resume_cuts_memory_before_the_checkpoint(ark_server):
    ok(ark_server, "checkpoint", thread="a", state_patch={"当前假设": "假" * 60, "下一步": "步" * 40})
    remember(ark_server, "忆" * 500, confirm=True)

    tight = resume(ark_server, budget=130)

    assert tight["state"]["当前假设"] == "假" * 60
    assert tight["state"]["下一步"] == "步" * 40
    assert tight["truncated"] == ["memory"]
    assert 0 < len(tight["memory"][0]["text"]) <= 30

    tighter = resume(ark_server, budget=70)
    assert tighter["truncated"] == ["memory", "thread"]
    assert tighter["memory"] == []
    assert tighter["state"]["当前假设"] == "假" * 60
    assert 0 < len(tighter["state"]["下一步"]) <= 10


def test_resume_budget_must_be_positive(ark_server):
    assert ark_server.call("resume", budget=0).is_error


def test_resume_budget_counts_pending_updates_and_cuts_them_after_the_checkpoint(ark_server):
    first = ok(ark_server, "checkpoint", thread="a", state_patch={"当前假设": "假" * 60})
    ok(ark_server, "checkpoint", thread="a", base_rev=first["rev"], state_patch={"下一步": "走"})
    late = ok(ark_server, "checkpoint", thread="a", base_rev=first["rev"], state_patch={"未决问题": "问" * 100})
    assert late["status"] == "pending"

    roomy = resume(ark_server, thread="a", budget=200)
    assert roomy["truncated"] == []
    assert roomy["pending"][0]["state_patch"]["未决问题"] == "问" * 100

    tight = resume(ark_server, thread="a", budget=100)
    assert tight["truncated"] == ["thread"]
    assert tight["state"]["当前假设"] == "假" * 60
    assert 0 < len(tight["pending"][0]["state_patch"]["未决问题"]) <= 40
    assert tight["pending"][0]["id"] == late["pending_id"]
