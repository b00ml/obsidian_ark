"""The workbench focus: sanitization, the rendered block, and where the projection puts it.

These are pure-function checks on the two pieces the server owns — the sanitized turn state
and the per-request view. The end-to-end guarantees (no residue in later requests, a clean
session file) are covered black-box in `test_workbench_serve.py`.
"""

from ark_core.case_grade import WORKBENCH_MARK_CLOSE, WORKBENCH_MARK_OPEN

from ark_agent.projection import (
    WORKBENCH_SELECTION_CHARS,
    WORKBENCH_SNIPPET_CHARS,
    Origins,
    Policy,
    fold,
    sanitize_workbench,
    workbench_block,
)


def test_sanitize_keeps_the_fields_a_host_sent():
    focus = {
        "active_note": {
            "path": "笔记/方舟计划.md",
            "visible_range": [3, 7],
            "selection": "选中的那段话",
            "open_annotations_count": 2,
        },
        "attachments": [
            {"kind": "collect", "id": "c-1", "path": "收件箱/采集/条目.md", "title": "条目标题", "snippet": "摘录"}
        ],
    }

    assert sanitize_workbench(focus) == focus


def test_sanitize_drops_every_malformed_piece_without_raising():
    junk = {
        "active_note": {"path": "   ", "visible_range": [1], "selection": 42, "open_annotations_count": -1},
        "attachments": ["not a dict", {"title": "没有 kind 的条目"}, {"kind": "  ", "id": "x"}],
        "unknown_key": {"nested": True},
    }

    assert sanitize_workbench(junk) is None


def test_sanitize_keeps_part_of_a_malformed_focus():
    focus = {
        "active_note": {"visible_range": [2, 9]},  # no path: the whole note entry goes
        "attachments": [{"kind": "task", "id": "t-1", "title": "读日志", "snippet": None}],
    }

    assert sanitize_workbench(focus) == {"attachments": [{"kind": "task", "id": "t-1", "title": "读日志"}]}


def test_sanitize_accepts_shape_variants():
    # visible_range as a tuple, a bool is not a count, None fields vanish.
    focus = {
        "active_note": {"path": "a.md", "visible_range": (2, 9), "open_annotations_count": True},
        "attachments": [{"kind": "note", "path": None, "title": "标题"}],
    }

    assert sanitize_workbench(focus) == {
        "active_note": {"path": "a.md", "visible_range": [2, 9]},
        "attachments": [{"kind": "note", "title": "标题"}],
    }


def test_sanitize_caps_the_two_free_text_fields():
    focus = {
        "active_note": {"path": "a.md", "selection": "选" * (WORKBENCH_SELECTION_CHARS + 50)},
        "attachments": [{"kind": "collect", "snippet": "摘" * (WORKBENCH_SNIPPET_CHARS + 50)}],
    }

    clean = sanitize_workbench(focus)

    assert len(clean["active_note"]["selection"]) == WORKBENCH_SELECTION_CHARS
    assert clean["active_note"]["selection"].endswith("…")
    assert len(clean["attachments"][0]["snippet"]) == WORKBENCH_SNIPPET_CHARS


def test_sanitize_passes_through_non_objects():
    assert sanitize_workbench(None) is None
    assert sanitize_workbench("页一.md") is None
    assert sanitize_workbench([]) is None


def test_the_block_carries_the_markers_and_every_surviving_field():
    block = workbench_block(
        {
            "active_note": {"path": "页一.md", "visible_range": [3, 7], "selection": "第一页选区", "open_annotations_count": 2},
            "attachments": [{"kind": "collect", "id": "c-1", "path": "采集/条目.md", "title": "条目", "snippet": "摘录"}],
        }
    )

    assert block.startswith(WORKBENCH_MARK_OPEN + "\n")
    assert block.rstrip().endswith(WORKBENCH_MARK_CLOSE)
    assert "切勿在最终答复中复述边界标记" in block
    assert "- 当前笔记：页一.md" in block
    assert "- 可见行区间：3–7 行" in block
    assert "- 划选文本：「第一页选区」" in block
    assert "- 未解决批注：2 条" in block
    assert "- 挂载条目：" in block
    assert "  - [collect] 条目（采集/条目.md）（编号 c-1）摘录：「摘录」" in block


def test_the_block_renders_only_what_is_present():
    note_only = workbench_block({"active_note": {"path": "页一.md"}})
    assert "- 当前笔记：页一.md" in note_only
    assert "可见行区间" not in note_only
    assert "挂载条目" not in note_only

    attachments_only = workbench_block({"attachments": [{"kind": "task", "title": "任务"}]})
    assert "当前笔记" not in attachments_only
    assert "  - [task] 任务" in attachments_only


def test_no_focus_no_block():
    assert workbench_block(None) is None
    assert workbench_block({}) is None


def message(role: str, content: str) -> dict:
    return {"role": role, "content": content}


def run_fold(messages, workbench=None):
    """One fold pass with folding disabled (short receipts) and no trusted contracts."""
    return fold(
        messages,
        current_turn=1,
        current_step=1,
        origins=Origins(),
        policy=Policy(),
        side_effect_of=lambda tool: "read",
        workbench=workbench,
    )


def test_the_projection_attaches_the_block_above_the_latest_user_message():
    messages = [
        message("system", "系统区"),
        message("user", "第一轮问题"),
        message("assistant", "第一轮回答"),
        message("user", "第二轮问题"),
    ]

    view, account = run_fold(messages, workbench={"active_note": {"path": "页一.md"}})

    block_index = next(i for i, m in enumerate(view) if WORKBENCH_MARK_OPEN in str(m.get("content")))
    assert view[block_index]["role"] == "user"
    assert view[block_index + 1]["role"] == "user"
    assert view[block_index + 1]["content"] == "第二轮问题"
    # One block, only for this request: the buffer itself is untouched.
    assert sum(1 for m in view if WORKBENCH_MARK_OPEN in str(m.get("content") or "")) == 1
    assert len(messages) == 4
    assert all(WORKBENCH_MARK_OPEN not in str(m.get("content") or "") for m in messages)
    assert account["workbench"] is True
    assert account["messages"][block_index] == {
        "role": "user",
        "workbench": True,
        "chars": len(view[block_index]["content"]),
    }


def test_without_a_focus_the_view_is_the_buffer_unchanged():
    messages = [message("system", "系统区"), message("user", "问题")]

    view, account = run_fold(messages)

    assert view == messages
    assert account["workbench"] is False


def test_a_focus_without_a_user_message_is_not_injected():
    messages = [message("system", "系统区")]

    view, account = run_fold(messages, workbench={"active_note": {"path": "页一.md"}})

    assert view == messages
    assert account["workbench"] is False
