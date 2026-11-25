"""What a child's failure may say out loud.

Core starts its own extensions as separate processes, and a child decides what goes in its own
error text: it may quote a local path, the command line Ark launched it with, or a credential.

The rule is a substitution, not a veto. A child's words are usually the most useful part of a
failure ("the video has no subtitles", "the optional dependency is not installed"), so what
disappears is the machine-specific fragment; the reason survives, and so does a model's ability to
fix the request. A shape the patterns do not know yet is a net: `safe_excerpt` withholds the whole
message rather than leak, which is why every shape below must be gone after `redact`.
"""

import pytest

from ark_core.child_mcp import (
    CALL_FAILED,
    CATEGORIES,
    EXITED,
    TIMEOUT,
    TOOL_ERROR,
    UNAVAILABLE,
    UNKNOWN,
    ChildFailure,
    failed_tool,
    redact,
    safe_excerpt,
)

# Every shape that must not reach a user or a model, with the fragment that gives it away. A bare
# flag (`--verbose`) is deliberately absent: that is advice about the tool, not this machine.
LEAKY = {
    "windows path": (r"missing note C:\Users\someone\vault\raw\private.md", ["someone", "Users"]),
    "posix path": ("cannot open /home/someone/vault/raw/private.md", ["/home/", "someone"]),
    "command line": ("python -m ark_article --env-file vault/.env", ["ark_article", "--env-file"]),
    "interpreter only": ("python3 crashed while reading a note", ["python3"]),
    "explicit credential": ("auth failed for token=sk-extension-secret", ["sk-extension-secret"]),
    "bearer-ish token": ("upstream rejected ghp_abc123def456ghi789", ["ghp_abc123def456ghi789"]),
}


@pytest.mark.parametrize("shape,text,leaks", [(k, v[0], v[1]) for k, v in LEAKY.items()])
def test_no_machine_detail_survives_redaction(shape, text, leaks):
    shown = redact(text)

    for leak in leaks:
        assert leak not in shown, f"{shape}: {leak!r} survived redaction"


@pytest.mark.parametrize("shape,text,leaks", [(k, v[0], v[1]) for k, v in LEAKY.items()])
def test_safe_excerpt_never_returns_a_leak(shape, text, leaks):
    shown = safe_excerpt(text)

    assert shown is None or not any(leak in shown for leak in leaks), f"{shape}: {shown!r}"


def test_a_childs_reason_is_kept_because_a_model_needs_it():
    # The point of redacting rather than dropping: this sentence is what lets a model or a user act.
    shown = safe_excerpt("the video has no subtitles and the optional transcription extra is not installed")

    assert shown == "the video has no subtitles and the optional transcription extra is not installed"


def test_a_reason_survives_even_when_it_sits_next_to_a_path():
    # A real extension error often mixes both: the useful reason, then the machine-specific part.
    shown = redact(r"could not read C:\Users\someone\vault\a.md: the note is empty")

    assert "the note is empty" in shown
    assert "someone" not in shown
    assert "<local path>" in shown


def test_an_ordinary_child_message_is_forwarded_unchanged():
    assert safe_excerpt("the article has no readable body") == "the article has no readable body"


def test_a_long_message_is_cut_before_it_becomes_prompt_weight():
    assert len(redact("x" * 5000)) <= 301


def test_the_exception_carries_a_category_and_a_detail_separately():
    failure = ChildFailure(TIMEOUT, "did not answer", r"spawn failed: C:\Users\someone")

    assert failure.category == TIMEOUT
    assert str(failure) == f"{TIMEOUT}: did not answer"
    assert "someone" in failure.detail  # the log-only half keeps the raw text


def test_a_failed_tool_result_shows_the_category_and_never_the_detail():
    result = failed_tool(
        "article_fetch",
        ChildFailure(TOOL_ERROR, "check the arguments", r"traceback in C:\Users\someone\vault"),
    )

    shown = result.content[0].text
    assert result.is_error
    assert "article_fetch" in shown and TOOL_ERROR in shown and "check the arguments" in shown
    assert "someone" not in shown


def test_every_category_is_a_stable_token():
    # A caller may branch on these, so a rename is a breaking change rather than a wording tweak.
    assert set(CATEGORIES) == {
        "not_configured", "config", "unknown", "clash", "timeout", "exited",
        "unavailable", "call_failed", "tool_error",
    }
    assert len(set(CATEGORIES)) == len(CATEGORIES)


def test_the_distinct_faults_are_distinct_categories():
    # A caller acting on a fault needs to tell "never configured" from "died" from "the call failed".
    assert len({UNKNOWN, TIMEOUT, EXITED, UNAVAILABLE, CALL_FAILED, TOOL_ERROR}) == 6
