"""The checkpoint organising contract as pure functions: input shape, validation, receipts.

The session-level behaviour (which model is called, what lands in the vault) is covered over a real
`ark serve` in `test_checkpoint_serve.py`; these are the rules that must hold for any input.
"""

import json

import pytest

from ark_agent.checkpoint import (
    SECTIONS,
    OrganiseError,
    parse_organised,
    parse_receipt,
    tidy_input,
    written_paths,
)
from ark_agent.standing import Standing


def messages_with_tool_output(marker: str) -> list[dict]:
    """One turn: a tool result body, the assistant's draft, its conclusion, then a second turn."""
    return [
        {"role": "user", "content": "  查一下   那篇笔记，然后写结论  "},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function"}]},
        {"role": "tool", "tool_call_id": "c1", "content": f"{marker}" * 50},
        {"role": "assistant", "content": "草稿：还在看。"},
        {"role": "assistant", "content": "结论：采纳方案甲。"},
        {"role": "user", "content": "好，继续"},
        {"role": "assistant", "content": "继续做第二步。"},
    ]


def test_the_organising_input_carries_words_and_conclusions_but_no_tool_output():
    marker = "旧工具输出标记"
    data = tidy_input(messages_with_tool_output(marker), None, ["笔记/结论.md"])

    assert data["用户原话"] == ["查一下 那篇笔记，然后写结论", "好，继续"]
    assert data["助手结论"] == ["结论：采纳方案甲。", "继续做第二步。"]
    assert data["本轮写入路径"] == ["笔记/结论.md"]
    assert marker not in json.dumps(data, ensure_ascii=False)
    assert data["已有断点"] == {}


def test_the_saved_sections_are_the_baseline_the_model_works_from():
    standing = Standing(
        thread="ark-v2-design",
        title="Ark v2 设计",
        state={"当前假设": "- loop 放在 ark-agent", "下一步": "- 写首轮装配", "已确认": ""},
    )

    data = tidy_input([{"role": "user", "content": "接着来"}], standing, [])

    assert data["已有断点"] == {
        "thread": "ark-v2-design",
        "title": "Ark v2 设计",
        "state": {"当前假设": "- loop 放在 ark-agent", "下一步": "- 写首轮装配"},
    }


def test_only_the_paths_a_write_tool_was_given_are_collected():
    assert written_paths({"path": "笔记/甲.md", "content": "x"}) == ["笔记/甲.md"]
    assert written_paths({"from": "笔记/甲.md", "to": "笔记/乙.md"}) == ["笔记/甲.md", "笔记/乙.md"]
    assert written_paths({"query": "甲"}) == []


def test_a_patch_may_omit_the_sections_it_did_not_change():
    organised = parse_organised(json.dumps({"thread": "t", "state_patch": {"下一步": "- 二"}}))

    assert organised.state_patch.changes() == {"下一步": "- 二"}
    assert organised.title is None


def test_a_reply_with_no_section_at_all_is_still_a_valid_reply():
    organised = parse_organised(json.dumps({"thread": "t", "title": "标题"}))

    assert organised.state_patch.changes() == {}


def test_a_section_name_outside_the_five_is_refused():
    with pytest.raises(OrganiseError) as refused:
        parse_organised(json.dumps({"thread": "t", "state_patch": {"备注": "随手写的"}}))

    assert "备注" in str(refused.value)
    for section in SECTIONS:
        assert section in str(refused.value)


def test_a_reply_that_is_not_json_at_all_is_refused():
    for reply in ("", "   ", "not json", "{}", "[]", '{"state_patch": {}}'):
        with pytest.raises(OrganiseError):
            parse_organised(reply)


def test_a_thread_that_is_not_a_thread_name_is_refused():
    for slug in ("Ark v2", "Ark v2 设计", "../escape", "-leading", "a" * 65):
        with pytest.raises(OrganiseError):
            parse_organised(json.dumps({"thread": slug, "state_patch": {"下一步": "- 一"}}))


def test_a_receipt_that_does_not_say_saved_is_never_read_as_saved():
    for reply in ("", "   ", "not json", "[]", "{}", '{"rev": "abc"}', '{"status": "ok"}'):
        with pytest.raises(OrganiseError):
            parse_receipt(reply)


def test_a_saved_receipt_is_passed_through_with_its_extraction():
    receipt = parse_receipt(
        json.dumps(
            {
                "thread": "t",
                "status": "saved",
                "rev": "0123456789abcdef",
                "commit": "abc",
                "message": "saved",
                "extraction": {"status": "done", "ids": ["m-1"]},
            }
        )
    )

    assert receipt["status"] == "saved"
    assert receipt["rev"] == "0123456789abcdef"
    assert receipt["extraction"] == {"status": "done", "ids": ["m-1"]}


def test_a_pending_receipt_keeps_its_pending_id():
    receipt = parse_receipt(
        json.dumps({"thread": "t", "status": "pending", "pending_id": "20260101-000000-dsh", "rev": "x"})
    )

    assert receipt["status"] == "pending"
    assert receipt["pending_id"] == "20260101-000000-dsh"


def test_a_receipt_without_a_memory_extraction_reports_it_as_skipped():
    receipt = parse_receipt(json.dumps({"thread": "t", "status": "saved", "rev": "x"}))

    assert receipt["extraction"]["status"] == "skipped"
    assert receipt["extraction"]["reason"]


def test_a_think_wrapped_organising_reply_is_stripped_before_parsing():
    """A reasoning model's inner monologue never reaches the sections: the shared sanitizer
    (`ark_core.thinking`) runs before the JSON is read."""
    reply = (
        "<think>整理成五段，先看用户原话……</think>"
        + json.dumps({"thread": "review", "state_patch": {"下一步": "- 写验收"}}, ensure_ascii=False)
    )

    organised = parse_organised(reply)

    assert organised.thread == "review"
    assert organised.state_patch.changes() == {"下一步": "- 写验收"}


def test_an_unclosed_trailing_think_block_is_cut_and_the_json_still_parses():
    reply = json.dumps({"thread": "review", "state_patch": {"下一步": "- 写验收"}}, ensure_ascii=False) + "\n<think>还没写完"

    organised = parse_organised(reply)

    assert organised.thread == "review"
    assert organised.state_patch.changes() == {"下一步": "- 写验收"}
