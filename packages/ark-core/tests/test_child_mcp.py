"""What a child's failure may say out loud.

Core starts its own extensions as separate processes, and a child decides what goes in its own
error text: it may quote a local path, the command line Ark launched it with, or a credential. A
redaction that keeps the shape of a command line still tells the reader how this machine is set up,
so a command-shaped message is withheld entirely - only the stable category travels, and the raw
text stays in the local log.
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

# Every shape that must not reach a user or a model, each with the fragment that gives it away.
LEAKY = {
    "windows path": r"missing note C:\Users\someone\vault\raw\private.md",
    "posix path": "cannot open /home/someone/vault/raw/private.md",
    "command line": "python -m ark_article --env-file vault/.env",
    "flag only": "retry with --verbose to see more",
    "explicit credential": "auth failed for token=sk-extension-secret",
    "bearer-ish token": "upstream rejected ghp_abc123def456ghi789",
}


@pytest.mark.parametrize("shape,text", list(LEAKY.items()))
def test_a_leaky_child_message_is_not_forwarded(shape, text):
    assert safe_excerpt(text) is None, f"{shape} would have been forwarded verbatim"


def test_an_ordinary_child_message_is_forwarded():
    assert safe_excerpt("the article has no readable body") == "the article has no readable body"


def test_paths_and_credentials_are_replaced_in_place():
    shown = redact(r"failed on C:\Users\someone\vault\a.md with sk-live-secret")

    assert "someone" not in shown and "sk-live-secret" not in shown
    assert "<local path>" in shown and "<credential>" in shown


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
    for token in CATEGORIES:
        assert token.islower() and "_" in token or token.islower()


def test_the_distinct_faults_are_distinct_categories():
    # A caller acting on a fault needs to tell "never configured" from "died" from "the call failed".
    assert len({UNKNOWN, TIMEOUT, EXITED, UNAVAILABLE, CALL_FAILED, TOOL_ERROR}) == 6
