"""Test confirmed_via frontmatter field for memory entries."""

import json
import re

ID_RE = re.compile(r"m-\d{8}-[a-z0-9]{4}")


def entry_file(vault, memory_id: str):
    return vault / "ark" / "memory" / f"{memory_id}.md"


def frontmatter(vault, memory_id: str) -> dict[str, str]:
    """Top-level `key: value` lines of an entry's frontmatter; JSON-quoted values are decoded."""
    text = entry_file(vault, memory_id).read_text(encoding="utf-8")
    lines = text.split("---", 2)[1].strip().split("\n")
    fields = {}
    for line in lines:
        if ": " not in line:
            continue
        key, raw = line.split(": ", 1)
        try:
            fields[key] = json.loads(raw)
        except json.JSONDecodeError:
            fields[key] = raw
    return fields


def remember(ark_server, text: str, kind: str, **extra) -> str:
    """Call `remember` and return the id Core generated, found in the tool result."""
    reply = ark_server.text("remember", text=text, kind=kind, **extra)
    found = ID_RE.search(reply)
    assert found, reply
    return found.group()


def test_confirm_records_host_as_confirmed_via(ark_server):
    """confirm records the calling host as confirmed_via, with or without a quote."""
    # Create inferred memory
    memory_id = remember(ark_server, "Python 3.12 is required", "requirement")

    # Confirm with quote
    ark_server.call("confirm", id=memory_id, host="obsidian")

    fm = frontmatter(ark_server.vault, memory_id)
    assert fm["status"] == "confirmed"
    assert fm["confirmed_via"] == "obsidian"


def test_confirm_without_host_has_no_confirmed_via(ark_server):
    """confirm without a host leaves confirmed_via unset."""
    memory_id = remember(ark_server, "Redis is needed", "requirement")

    ark_server.call("confirm", id=memory_id)

    fm = frontmatter(ark_server.vault, memory_id)
    assert fm["status"] == "confirmed"
    assert "confirmed_via" not in fm


def test_edit_downgrade_removes_confirmed_via(ark_server):
    """edit with downgrade (confirmed -> inferred) should remove confirmed_via field."""
    # Create and confirm with quote
    memory_id = remember(ark_server, "Use PostgreSQL", "requirement")
    ark_server.call("confirm", id=memory_id, host="slack")

    fm = frontmatter(ark_server.vault, memory_id)
    assert fm["status"] == "confirmed"
    assert fm["confirmed_via"] == "slack"

    # Now downgrade
    ark_server.call("edit", id=memory_id, status="inferred")

    fm = frontmatter(ark_server.vault, memory_id)
    assert fm["status"] == "inferred"
    assert "confirmed_via" not in fm


def test_search_memory_via_param_filters_by_confirmed_via(ark_server):
    """search_memory via param should filter by confirmed_via field."""
    # Create entries with different confirmed_via values
    id1 = remember(ark_server, "Entry from Obsidian", "requirement")
    ark_server.call("confirm", id=id1, host="obsidian")

    id2 = remember(ark_server, "Entry from Slack", "requirement")
    ark_server.call("confirm", id=id2, host="slack")

    id3 = remember(ark_server, "Entry with no via", "requirement")
    ark_server.call("confirm", id=id3)

    # Filter by via="obsidian"
    result = ark_server.call("search_memory", via="obsidian")
    assert not result.is_error
    hits = result.structured_content["result"]
    assert len(hits) == 1
    assert hits[0]["id"] == id1

    # Filter by via="slack"
    result = ark_server.call("search_memory", via="slack")
    assert not result.is_error
    hits = result.structured_content["result"]
    assert len(hits) == 1
    assert hits[0]["id"] == id2


def test_search_memory_empty_query_returns_all_sorted_by_updated_desc(ark_server):
    """search_memory with empty query should return all entries sorted by updated desc."""
    # Create several entries at different times
    id1 = remember(ark_server, "First entry", "fact")
    id2 = remember(ark_server, "Second entry", "fact")
    id3 = remember(ark_server, "Third entry", "fact")

    # Update id1 to make it newest
    ark_server.call("edit", id=id1, text="First entry updated")

    # Empty query should return all, sorted by updated desc
    result = ark_server.call("search_memory", query="")
    assert not result.is_error
    hits = result.structured_content["result"]
    assert len(hits) >= 3

    # Find positions of our entries
    ids = [h["id"] for h in hits]
    pos1 = ids.index(id1)
    pos2 = ids.index(id2)
    pos3 = ids.index(id3)

    # id1 (updated) should be before id3 (created after id1 but not updated)
    assert pos1 < pos3
    # id3 should be before id2 (created earlier)
    assert pos3 < pos2


def test_memory_hit_includes_confirmed_via_field(ark_server):
    """MemoryHit should include confirmed_via field (None when not set)."""
    # Entry with confirmed_via
    id1 = remember(ark_server, "With via", "fact")
    ark_server.call("confirm", id=id1, host="obsidian")

    # Entry without confirmed_via
    id2 = remember(ark_server, "Without via", "fact")
    ark_server.call("confirm", id=id2)

    result = ark_server.call("search_memory", query="via")
    assert not result.is_error
    hits = result.structured_content["result"]

    # Find both entries
    hit1 = next(h for h in hits if h["id"] == id1)
    hit2 = next(h for h in hits if h["id"] == id2)

    assert hit1["confirmed_via"] == "obsidian"
    assert hit2["confirmed_via"] is None


def test_confirm_with_quote_keeps_quote_apart_from_confirmed_via(ark_server):
    """The quote is the user's words; the channel is the host."""
    memory_id = remember(ark_server, "Tea over coffee", "preference")

    ark_server.call("confirm", id=memory_id, quote="I prefer tea", host="obsidian")

    fm = frontmatter(ark_server.vault, memory_id)
    assert fm["quote"] == "I prefer tea"
    assert fm["confirmed_via"] == "obsidian"
