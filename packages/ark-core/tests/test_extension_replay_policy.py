"""Which broken calls may be replayed: the registry's declaration, nothing else.

A child whose connection breaks leaves its last call in an unknown state. Repeating it is only
safe when the tool cannot have changed anything, so the decision is read from Core's own
`EXTENSION_TOOLS` registry - never from a tool's name, and never from what a child says about
itself. Anything the registry does not classify is `external_write`, the unsafe default.

These are the boundary itself, without a child process: the matrix in `test_extensions_faults.py`
covers the same rule end to end through a real `ark serve`.
"""

import pytest

from ark_core import contract
from ark_core.extensions import EXTENSION_TOOLS, UNCLASSIFIED, side_effect_of


@pytest.mark.parametrize(
    "extension,tool",
    [
        ("ark-article", "article_fetch"),
        ("ark-bili", "bili_meta"),
        ("ark-bili", "bili_transcript"),
        ("ark-bili", "bili_transcribe_status"),
    ],
)
def test_a_declared_read_may_be_replayed(extension, tool):
    assert side_effect_of(extension, tool) == contract.READ


@pytest.mark.parametrize(
    "extension,tool",
    [
        # Starting a transcription is a stateful job on this machine: repeating it could start a
        # second one, so an unknown outcome is reported rather than retried.
        ("ark-bili", "bili_transcribe_start"),
        # A tool nobody registered may do anything, so it inherits the unsafe default.
        ("ark-article", "some_future_tool"),
        ("ark-nope", "anything"),
    ],
)
def test_anything_else_is_never_replayed(extension, tool):
    assert side_effect_of(extension, tool) != contract.READ
    assert side_effect_of(extension, tool) == UNCLASSIFIED


def test_the_registry_only_names_tools_ark_actually_ships():
    # A stale entry would silently classify a tool that no longer exists - and a missing one would
    # silently become `external_write`, which is safe but quietly loses replay for a real read.
    assert set(EXTENSION_TOOLS) == {"ark-bili", "ark-article"}
    assert set(EXTENSION_TOOLS["ark-bili"]) == {
        "bili_meta",
        "bili_transcript",
        "bili_transcribe_start",
        "bili_transcribe_status",
    }
    assert set(EXTENSION_TOOLS["ark-article"]) == {"article_fetch"}


def test_every_declared_side_effect_is_a_known_one():
    for extension, tools in EXTENSION_TOOLS.items():
        for tool, side_effect in tools.items():
            assert side_effect in contract.SIDE_EFFECTS, f"{extension}/{tool}"
