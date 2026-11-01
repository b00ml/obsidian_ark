"""Test history source filter for rollback.py."""

import subprocess


def git(vault, *args: str) -> str:
    out = subprocess.run(
        ["git", "-c", "user.name=user", "-c", "user.email=user@example.com", *args],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8").strip()


def sha_of(vault, rev: str = "HEAD") -> str:
    return git(vault, "rev-parse", rev)


def test_history_source_filters_by_commit_subject_prefix(ark_server):
    """history(source="obsidian") should filter by ark(obsidian): prefix."""
    # Create commits from different sources
    ark_server.text("write", path="from-obsidian.md", content="# From Obsidian\n", mode="create", host="obsidian")
    ark_server.text("write", path="from-slack.md", content="# From Slack\n", mode="create", host="slack")
    ark_server.text("write", path="from-unknown.md", content="# Unknown\n", mode="create")

    # Filter by source="obsidian"
    listing = ark_server.text("history", source="obsidian").splitlines()
    assert len(listing) == 1
    assert "ark(obsidian):" in listing[0]
    assert "from-obsidian.md" in listing[0]

    # Filter by source="slack"
    listing = ark_server.text("history", source="slack").splitlines()
    assert len(listing) == 1
    assert "ark(slack):" in listing[0]
    assert "from-slack.md" in listing[0]

    # Filter by source="unknown"
    listing = ark_server.text("history", source="unknown").splitlines()
    assert len(listing) == 1
    assert "ark(unknown):" in listing[0]
    assert "from-unknown.md" in listing[0]


def test_history_source_can_combine_with_path(ark_server):
    """history(source=..., path=...) should filter by both source and path."""
    # Create commits in different paths from different sources
    ark_server.text("write", path="inbox.md", content="# Inbox\n", mode="create", host="obsidian")
    ark_server.text("write", path="notes/idea.md", content="# Idea\n", mode="create", host="obsidian")
    ark_server.text("write", path="inbox.md", content="- item\n", mode="append", host="slack")

    # Filter by source="obsidian" and path="inbox.md"
    listing = ark_server.text("history", source="obsidian", path="inbox.md").splitlines()
    assert len(listing) == 1
    assert "ark(obsidian):" in listing[0]
    assert "inbox.md" in listing[0]

    # Filter by source="obsidian" and path="notes"
    listing = ark_server.text("history", source="obsidian", path="notes").splitlines()
    assert len(listing) == 1
    assert "ark(obsidian):" in listing[0]
    assert "notes/idea.md" in listing[0]


def test_history_source_can_combine_with_diff(ark_server):
    """history(source=..., diff=True) should filter by source and show diffs."""
    ark_server.text("write", path="a.md", content="# A\n", mode="create", host="obsidian")
    ark_server.text("write", path="b.md", content="# B\n", mode="create", host="slack")

    listing = ark_server.text("history", source="obsidian", diff=True)
    assert "ark(obsidian):" in listing
    assert "+# A" in listing
    assert "+# B" not in listing


def test_history_row_format_is_sha_tab_date_tab_subject(ark_server):
    """history rows must follow format: SHA[:8]\\tYYYY-MM-DD\\tsubject"""
    ark_server.text("write", path="test.md", content="# Test\n", mode="create", host="obsidian")

    listing = ark_server.text("history").splitlines()
    assert len(listing) == 1

    # Split by tab
    parts = listing[0].split("\t")
    assert len(parts) == 3

    sha_part, date_part, subject_part = parts

    # SHA should be 8 characters
    assert len(sha_part) == 8
    assert sha_part == sha_of(ark_server.vault)[:8]

    # Date should be YYYY-MM-DD format
    assert len(date_part) == 10
    assert date_part.count("-") == 2

    # Subject should contain ark(...) prefix
    assert subject_part.startswith("ark(")
