"""A cost measurement, not a behavior test: `query_notes` on a large vault.

The spec asks one number of this module: structured filtering of a 3000-note vault staying
interactive. That number belongs to the query, so this file measures it directly rather than
through an MCP round trip (whose ~40ms here would swamp it) and rather than including the
one-time build (which must read every note once — ~25s for 3000 notes on this machine, almost
all of it Windows file-open latency, and unrelated to how the query scales).

It imports `ark_core` internals on purpose. The repository's black-box rule covers *behavior*
tests, which observe the tool surface; a timing measurement has to reach the same `Index` the
server uses, the way `evals/retrieval.py` reaches the server for the offline retrieval baseline.
"""

import time

from ark_core.config import ExcludeDirs
from ark_core.index import Index, connect

NOTES = 3000
FILTERS = dict(folder="批量", tags_all=["甲"], status="draft", sort_by="order_pos", limit=50)


def build_vault(vault) -> Index:
    """A 3000-note vault whose index is already built, so a query's cost stands alone."""
    (vault / "批量").mkdir(parents=True)
    for i in range(NOTES):
        (vault / f"批量/n{i:04d}.md").write_text(
            f"---\nstatus: {'draft' if i % 2 else 'published'}\ntags: [甲]\norder_pos: {i}\n---\n"
            f"# 笔记 {i}\n\n正文内容 {i}\n",
            encoding="utf-8",
        )
    index = Index(vault, ExcludeDirs())
    index.sync()
    return index


def test_the_query_statement_on_3000_notes_stays_under_20ms(tmp_path):
    """The design's promise: the query does not grow with the vault."""
    index = build_vault(tmp_path / "vault")

    db = connect(index.vault)
    try:
        # The statement `query_notes` issues for this filter set, observed the way
        # `test_search.py` already inspects the derived database.
        statement = (
            "SELECT path, title, folder, summary, status, tags_json, order_pos, out_degree, "
            "in_degree, content_hash, parse_error FROM notes_meta WHERE "
            "(folder = ? OR instr(folder, ?) = 1) AND "
            "EXISTS (SELECT 1 FROM json_each(notes_meta.tags_json) AS tag "
            "WHERE LOWER(CAST(tag.value AS TEXT)) = ?) AND status = ? "
            "ORDER BY order_pos IS NULL, order_pos ASC, path ASC LIMIT ?"
        )
        params = ["批量", "批量/", "甲", "draft", 50]
        rows = db.execute(statement, params).fetchall()
        samples = []
        for _ in range(15):
            started = time.perf_counter()
            rows = db.execute(statement, params).fetchall()
            samples.append((time.perf_counter() - started) * 1000)
    finally:
        db.close()

    assert len(rows) == 50
    median = sorted(samples)[len(samples) // 2]
    assert median < 20, f"the 3000-note query statement took {median:.2f}ms: {samples}"


def test_the_whole_tool_call_stays_interactive_on_3000_notes(tmp_path):
    """The caller-visible path: a warm sync (walk + stamps) plus the statement.

    The budget here is loose on purpose — it rules out the query or the sync growing into a
    per-row Python pass, which is the failure this measurement exists to catch.
    """
    index = build_vault(tmp_path / "vault")

    index.notes_meta(**FILTERS)  # warm
    samples = []
    for _ in range(9):
        started = time.perf_counter()
        found = index.notes_meta(**FILTERS)
        samples.append((time.perf_counter() - started) * 1000)

    assert len(found) == 50
    median = sorted(samples)[len(samples) // 2]
    assert median < 150, f"a warm query_notes call on 3000 notes took {median:.1f}ms: {samples}"