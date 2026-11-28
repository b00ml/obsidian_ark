"""The shared `<think>` block sanitizer at its public seam.

The sanitizer exists so every consumer of a reasoning model's plain output
(memory extraction, checkpoint organising, plugin `ctx.llm`, later compaction)
sees business text only. Both entry points must agree: the whole-text function
is the streaming filter fed the entire string at once.
"""

import json

from ark_core.thinking import ThinkStreamFilter, strip_think_blocks


def stream(text: str, sizes: list[int]) -> str:
    """Feed `text` through the streaming filter in the given chunk sizes."""
    scrubber = ThinkStreamFilter()
    out, at = [], 0
    for size in sizes:
        out.append(scrubber.feed(text[at : at + size]))
        at += size
    if at < len(text):
        out.append(scrubber.feed(text[at:]))
    out.append(scrubber.finish())
    return "".join(out)


def test_text_without_think_blocks_passes_through_unchanged():
    assert strip_think_blocks(" plain answer ") == " plain answer "


def test_block_before_the_answer_is_removed():
    assert strip_think_blocks("<think>让我想想</think>答案是 42") == "答案是 42"


def test_block_after_the_answer_keeps_the_business_text():
    assert strip_think_blocks("结论：保留 <think>草稿</think>") == "结论：保留 "


def test_block_in_the_middle_keeps_text_on_both_sides():
    assert strip_think_blocks("前文 <think>推理</think> 后文") == "前文  后文"


def test_multiline_and_repeated_blocks_are_removed():
    text = "一\n<think>第一段\n第二段\n</think>二<think>再来一段</think>三"
    assert strip_think_blocks(text) == "一\n二三"


def test_tags_are_case_insensitive():
    assert strip_think_blocks("<THINK>噪音</THINK>正文<think>更多</THINK>完") == "正文完"


def test_unclosed_trailing_block_is_cut_without_losing_the_answer():
    assert strip_think_blocks("最终结论 <think>还没写完的内心独白") == "最终结论 "


def test_unclosed_block_after_text_with_newlines():
    text = '这是给用户的答复。\n<think>\n思考未闭合\n第二行'
    assert strip_think_blocks(text) == "这是给用户的答复。\n"


def test_json_after_a_block_still_parses():
    payload = {"text": "用户偏好早起", "kind": "preference", "quote": "我习惯早起"}
    reply = f"<think>该提取吗？看看规则……</think>{json.dumps(payload, ensure_ascii=False)}"
    assert json.loads(strip_think_blocks(reply)) == payload


def test_thinking_tag_lookalike_is_not_touched():
    assert strip_think_blocks("<thinking>保留</thinking>") == "<thinking>保留</thinking>"


def test_orphan_close_tag_is_dropped():
    assert strip_think_blocks("正文</think>继续") == "正文继续"


def test_streaming_agrees_with_the_whole_text_function():
    text = "<think>推理</think>前<think>再来</think>后"
    for size in (1, 2, 3, 7, 100):
        assert stream(text, [size]) == strip_think_blocks(text), size


def test_streaming_tag_split_across_chunks_is_still_removed():
    assert stream("<think>秘密", [4, 4, 3]) == ""
    assert stream("<think>秘密</think>答案", [4, 4, 4, 2]) == "答案"


def test_streaming_unclosed_tail_drops_nothing_business():
    scrubber = ThinkStreamFilter()
    assert scrubber.feed("答案 ") == "答案 "
    assert scrubber.feed("<think>内心") == ""
    assert scrubber.finish() == ""


def test_streaming_partial_tag_at_end_is_flushed_by_finish():
    scrubber = ThinkStreamFilter()
    assert scrubber.feed("正文 <th") == "正文 "
    assert scrubber.finish() == "<th"


def test_streaming_text_without_a_tag_prefix_is_emitted_immediately():
    scrubber = ThinkStreamFilter()
    assert scrubber.feed("_plain_") == "_plain_"
    assert scrubber.finish() == ""


# ------------------------------------------------------------------- the monologue lane


def test_drain_think_hands_over_the_monologue_and_empties_it():
    scrubber = ThinkStreamFilter()
    scrubber.feed("<think>第一段")
    assert scrubber.drain_think() == "第一段"
    scrubber.feed("第二段</think>正文")
    assert scrubber.drain_think() == "第二段"
    assert scrubber.drain_think() == ""


def test_drain_think_covers_split_chunks_and_an_unclosed_tail():
    scrubber = ThinkStreamFilter()
    scrubber.feed("答案<think>a<b>c</thi")
    scrubber.feed("nk>d</think>尾<think>未闭合<p")
    assert scrubber.drain_think() == "a<b>c未闭合<p"
    assert scrubber.finish() == ""
    assert scrubber.drain_think() == ""


def test_drain_think_never_carries_the_answer_text_or_the_tags():
    scrubber = ThinkStreamFilter()
    scrubber.feed("<THINK>推理</THINK>结论")
    assert scrubber.drain_think() == "推理"
    assert scrubber.feed("正文</think>继续") == "正文继续"
    assert scrubber.drain_think() == ""  # a stray close is noise, not monologue


def test_drain_think_picks_up_the_partial_close_tag_an_unclosed_block_ends_on():
    scrubber = ThinkStreamFilter()
    scrubber.feed("<think>abc</th")
    assert scrubber.drain_think() == "abc"
    assert scrubber.finish() == ""  # unclosed block: nothing business
    assert scrubber.drain_think() == "</th"
