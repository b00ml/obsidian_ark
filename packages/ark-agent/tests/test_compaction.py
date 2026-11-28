"""The compaction planner, validator and model choice: pure rules, decided without asking a model.

Everything here is deterministic: which early turns a watermark may replace, what counts as a
usable summary (structure, substance, no refusal words, actually shorter), which model serves
the compression, and how a summary message replaces the turns it summarized.
"""

from pathlib import Path

from ark_agent import compaction
from ark_core.config import Config


def user(text: str) -> dict:
    return {"role": "user", "content": text}


def assistant(text: str = "回答") -> dict:
    return {"role": "assistant", "content": text}


def turn(text: str, reply: str = "回答") -> list[dict]:
    return [user(text), assistant(reply)]


def config(**overrides) -> Config:
    fields = {
        "vault": Path("."),
        "readonly": (),
        "host": "127.0.0.1",
        "port": 1,
        "chat_model": "openai/fake-chat",
        "extract_model": "openai/fake-extract",
        "fast_model": "openai/fake-fast",
    }
    fields.update(overrides)
    return Config(**fields)


GOOD_SUMMARY = (
    "[历史压缩摘要]\n\n"
    "## 已讨论结论\n- 用户在整理收件箱\n\n"
    "## 关键笔记路径\n- 笔记/A.md\n\n"
    "## 用户偏好与约定\n- 简体中文回复\n\n"
    "## 未完成事项\n- 待核对第二篇的引用"
)


# --------------------------------------------------------------------- the watermark


def test_the_estimate_counts_cjk_content_and_tool_calls():
    view = [
        {"role": "system", "content": "系统提示" * 10},
        {"role": "user", "content": "abc" * 40},  # 120 latin chars -> 30 tokens
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "mcp__ark-core__read", "arguments": "{\"path\": \"笔记/A.md\"}"}},
        ]},
    ]

    estimate = compaction.estimate_view_tokens(view)

    # 40 CJK chars + 30 latin tokens + tool call overhead — far above 60, far below 200.
    assert 60 < estimate < 200


def test_the_watermark_is_the_window_scaled_by_the_ratio():
    assert compaction.watermark(8000, 0.75) == 6000
    assert compaction.watermark(1000, 0.95) == 950


# --------------------------------------------------------------------- the plan


def test_the_plan_replaces_only_the_early_completed_turns():
    messages = [
        *turn("第一轮", "答一"),
        *turn("第二轮", "答二"),
        *turn("第三轮", "答三"),
        *turn("第四轮", "答四"),
        *turn("第五轮", "答五"),
        user("当前轮"),
    ]

    plan = compaction.plan(messages)

    assert plan == (0, 6)  # turns one to three go; four and five (recent) and the current stay


def test_the_plan_protects_the_system_message_and_the_recent_turns():
    messages = [
        {"role": "system", "content": "系统区"},
        *turn("第一轮", "答一"),
        *turn("第二轮", "答二"),
        *turn("第三轮", "答三"),
        *turn("第四轮", "答四"),
        user("当前轮"),
    ]

    plan = compaction.plan(messages)

    assert plan == (1, 5)  # the system message stays; turns one and two are the early ones


def test_a_session_without_enough_completed_turns_is_not_planned():
    assert compaction.plan([user("当前轮")]) is None
    assert compaction.plan([*turn("一"), *turn("二"), user("当前轮")]) is None  # exactly the kept window


def test_a_turn_without_a_reply_is_not_a_completed_turn():
    messages = [
        user("没答上来"),  # errored turn: never compressed
        *turn("第一轮", "答一"),
        *turn("第二轮", "答二"),
        *turn("第三轮", "答三"),
        user("当前轮"),
    ]

    plan = compaction.plan(messages)

    assert plan == (1, 3)  # the bare question stays; the first real turn is compressed


# --------------------------------------------------------------------- the summary input


def test_the_prompt_carries_the_early_conversation_and_the_required_sections():
    early = [
        user("帮我改笔记"),
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": "正文" * 500},
    ]

    prompt = compaction.build_prompt(early)

    for section in compaction.REQUIRED_SECTIONS:
        assert section in prompt
    assert "帮我改笔记" in prompt
    assert "工具回执" in prompt
    assert len(prompt) < 4000  # the receipt body is clipped, not carried whole


# --------------------------------------------------------------------- the three checks


def test_a_usable_summary_passes_all_three_levels():
    cleaned, reason = compaction.validate(GOOD_SUMMARY, replaced_tokens=5000)

    assert cleaned is not None and reason is None
    assert "<think>" not in cleaned and "独白" not in cleaned


def test_a_think_block_is_stripped_before_validation():
    wrapped = f"<think>内心独白：我先想想怎么压缩</think>{GOOD_SUMMARY}"

    cleaned, reason = compaction.validate(wrapped, replaced_tokens=5000)

    assert cleaned is not None and reason is None
    assert "内心独白" not in cleaned


def test_an_empty_or_structureless_reply_is_rejected():
    assert compaction.validate("", 5000)[0] is None
    assert compaction.validate("我觉得还行吧", 5000)[0] is None  # no required sections


def test_a_summary_that_is_not_shorter_or_not_substantial_is_rejected():
    # Exactly as big as the original is not a compression; one estimated token less is.
    from ark_core.context import estimate_tokens

    assert compaction.validate(GOOD_SUMMARY, replaced_tokens=estimate_tokens(GOOD_SUMMARY))[0] is None
    assert compaction.validate(GOOD_SUMMARY, replaced_tokens=estimate_tokens(GOOD_SUMMARY) + 1)[0] is not None
    assert compaction.validate(GOOD_SUMMARY, replaced_tokens=5000)[0] is not None


def summary_with_english_body(body: str) -> str:
    return (
        "## 已讨论结论\n"
        + body
        + "\n## 关键笔记路径\n- 笔记/A.md\n"
        + "## 用户偏好与约定\n- 简体中文回复\n"
        + "## 未完成事项\n- 待核对第二篇的引用"
    )


def test_the_shorter_check_counts_estimated_tokens_not_characters():
    """An English original is ~4 characters per estimated token: a summary that looks
    "as long as" the original in characters can be a real compression in tokens — and a
    CJK-dense summary that looks shorter in characters can still be no compression."""
    from ark_core.context import estimate_tokens

    # English body, ~400 latin characters: the char-length rule called this "not shorter"
    # than the 200-character CJK original; token-wise it is half the size.
    english = summary_with_english_body("abcdefghij " * 40)
    assert len(english) >= 200  # the old character rule rejected this summary
    assert compaction.validate(english, replaced_tokens=estimate_tokens("结" * 200))[0] is not None

    # The mirror: a CJK-dense summary over an English original is plenty short in
    # characters but carries more tokens than it replaces — it is not a compression.
    padded = GOOD_SUMMARY + "\n- " + "零" * 250
    assert len(padded) < 800  # the old character rule accepted this summary
    assert compaction.validate(padded, replaced_tokens=estimate_tokens("abcdefgh" * 100))[0] is None


def test_a_refusal_is_rejected():
    for wording in ("我无法完成这个压缩", "抱歉，不能帮你总结", "I cannot summarize this", "As an AI assistant"):
        assert compaction.validate(f"{GOOD_SUMMARY}\n{wording}", 5000)[0] is None


# --------------------------------------------------------------------- splicing


def test_the_summary_message_replaces_exactly_the_planned_range():
    messages = [
        {"role": "system", "content": "系统区"},
        *turn("第一轮", "答一"),
        *turn("第二轮", "答二"),
        *turn("第三轮", "答三"),
        user("当前轮"),
    ]

    spliced = compaction.splice(messages, 1, 5, compaction.summary_message(GOOD_SUMMARY))

    assert spliced[0]["role"] == "system"
    assert spliced[1]["role"] == "assistant" and "历史压缩摘要" in spliced[1]["content"]
    assert [m["content"] for m in spliced[2:]] == ["第三轮", "答三", "当前轮"]
    assert messages[1:3] == [*turn("第一轮", "答一")]  # the original list is not mutated


# --------------------------------------------------------------------- the model


def test_the_compression_model_prefers_fast_then_extract_then_chat():
    assert compaction.resolve_model(config()) == ("openai/fake-fast", None)
    assert compaction.resolve_model(config(fast_model=None)) == ("openai/fake-extract", None)
    assert compaction.resolve_model(config(fast_model=None, extract_model=None)) == ("openai/fake-chat", None)
    assert compaction.resolve_model(config(fast_model=None, extract_model=None, chat_model=None)) == (None, None)


def test_the_fast_api_base_falls_back_to_the_chat_endpoint():
    assert compaction.resolve_model(config(fast_api_base="https://fast.example.com/v1"))[1] == "https://fast.example.com/v1"
    assert compaction.resolve_model(config(fast_model=None, extract_api_base="https://x/v1"))[1] == "https://x/v1"
