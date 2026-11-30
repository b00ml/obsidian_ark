"""Per-note annotation storage under the managed area, and what it must NOT reach.

Spec 3b seam 1 (批注存储). Every observation here is public: the files a note leaves in the
vault, the note's own bytes, `git log`, and the MCP tools whose answers a review remark must
never pollute. The anchoring rules of ticket 03 get their own small-sample cases; this file
only pins the storage contract ticket 01 ships — one file per note, versioned envelope, an
envelope that never leaks into search/recall/query_notes/links and never touches the note.
"""

import hashlib
import json
import re
import subprocess

import pytest

from ark_core import annotations

NOTE = """# 长文

第一段，用来做引言。

## 小节

需要删减的句子。

## 另一节

结尾。"""

NOTE_PATH = "笔记/长文.md"


def _git(vault, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
        cwd=vault,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def _committed_vault(root):
    """A real Git vault with one note, so "no commit" is an observation rather than a guess."""
    vault = root / "docs"
    (vault / "笔记").mkdir(parents=True)
    (vault / NOTE_PATH).write_text(NOTE, encoding="utf-8", newline="\n")
    _git(vault, "init", "-q")
    _git(vault, "add", "-A")
    _git(vault, "commit", "-q", "-m", "notes")
    return vault


def _anchor(text: str, note: str, line: int, heading: str | None = None) -> dict:
    """A four-part anchor as the editor captures it; `exact` may deliberately miss the note."""
    before, _, after = note.partition(text)
    return {
        "exact": text,
        "prefix": before[-32:],
        "suffix": after[:32],
        "heading": heading,
        "line_hint": [line, line],
        "base_hash": hashlib.sha256(note.encode("utf-8")).hexdigest(),
    }


def _one_annotation(vault, **overrides):
    """Create one selection annotation on the fixture note and return it."""
    kwargs = {
        "scope": "selection",
        "tag": "delete",
        "anchor": _anchor("需要删减的句子。", NOTE, 7, "小节"),
        "comment": "这句是废话，删掉。",
    }
    kwargs.update(overrides)
    return annotations.create(vault, NOTE_PATH, **kwargs)


def hits(server, query: str) -> list[dict]:
    """`search` results through the tool's structured content, never its rendered text."""
    result = server.call("search", query=query)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def recall_note_paths(server, query: str) -> set[str]:
    result = server.call("recall", query=query)
    assert not result.is_error, result.content
    return {r["path"] for r in result.structured_content["results"] if r["source"] == "note"}


def listed_paths(server) -> set[str]:
    result = server.call("query_notes", limit=200)
    assert not result.is_error, result.content
    return {row["path"] for row in result.structured_content["result"]}


def test_a_note_keeps_its_annotations_in_one_versioned_file_under_the_managed_area(tmp_path):
    vault = _committed_vault(tmp_path)

    created = _one_annotation(vault)

    rel = annotations.annotation_rel(NOTE_PATH)
    assert re.fullmatch(r"ark/annotations/[0-9a-f]{16}\.json", rel), rel
    stored = json.loads((vault / rel).read_text(encoding="utf-8"))
    assert stored["version"] == 1
    assert stored["note_path"] == NOTE_PATH
    assert stored["annotations"] == [created]
    # The documented envelope: exactly these fields, nothing invented.
    assert set(stored["annotations"][0]) == {
        "id", "scope", "tag", "status", "anchor", "comment", "created_at", "updated_at",
    }
    assert stored["annotations"][0]["status"] == "open"
    assert stored["annotations"][0]["anchor"]["exact"] == "需要删减的句子。"


def test_two_notes_never_share_an_annotation_file(tmp_path):
    vault = _committed_vault(tmp_path)
    second = vault / "笔记/短文.md"
    second.write_text("# 短文\n\n另一句。\n", encoding="utf-8", newline="\n")

    _one_annotation(vault)
    annotations.create(
        vault,
        "笔记/短文.md",
        scope="page",
        tag="idea",
        anchor=None,
        comment="整页想法。",
    )

    first_rel = annotations.annotation_rel(NOTE_PATH)
    second_rel = annotations.annotation_rel("笔记/短文.md")
    assert first_rel != second_rel
    assert json.loads((vault / first_rel).read_text(encoding="utf-8"))["note_path"] == NOTE_PATH
    assert json.loads((vault / second_rel).read_text(encoding="utf-8"))["note_path"] == "笔记/短文.md"


def test_a_windows_style_path_names_the_same_file_as_its_posix_form(tmp_path):
    """Obsidian on Windows hands out `\\` paths; the hashed file must not fork in two."""
    assert annotations.normalize_note_path("笔记\\长文.md") == NOTE_PATH
    assert annotations.normalize_note_path("./笔记/长文.md") == NOTE_PATH
    assert annotations.annotation_rel("笔记\\长文.md") == annotations.annotation_rel(NOTE_PATH)


def test_what_was_written_is_read_back_from_disk(tmp_path):
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)

    loaded = annotations.load(vault, NOTE_PATH)

    assert loaded["version"] == 1
    assert loaded["note_path"] == NOTE_PATH
    assert [a["id"] for a in loaded["annotations"]] == [created["id"]]
    assert loaded["annotations"][0]["comment"] == "这句是废话，删掉。"


def test_a_note_without_annotations_reads_as_an_empty_list_not_an_error(tmp_path):
    vault = _committed_vault(tmp_path)

    loaded = annotations.load(vault, NOTE_PATH)

    assert loaded == {"version": 1, "note_path": NOTE_PATH, "annotations": []}
    assert not (vault / annotations.annotation_rel(NOTE_PATH)).exists()


def test_writing_and_reading_annotations_leaves_the_note_bytes_and_git_history_alone(tmp_path):
    vault = _committed_vault(tmp_path)
    before_bytes = (vault / NOTE_PATH).read_bytes()
    before_log = _git(vault, "log", "--oneline")

    _one_annotation(vault)

    assert (vault / NOTE_PATH).read_bytes() == before_bytes
    assert _git(vault, "log", "--oneline") == before_log
    assert _git(vault, "status", "--porcelain", "--", NOTE_PATH) == ""


def test_creating_an_annotation_without_a_comment_or_after_an_unknown_scope_is_refused(tmp_path):
    vault = _committed_vault(tmp_path)
    with pytest.raises(ValueError):
        annotations.create(vault, NOTE_PATH, scope="selection", tag="idea", anchor=None, comment="x")
    with pytest.raises(ValueError):
        annotations.create(vault, NOTE_PATH, scope="chapter", tag="idea", anchor=None, comment="x")
    with pytest.raises(ValueError):
        annotations.create(vault, NOTE_PATH, scope="page", tag="typo", anchor=None, comment="x")
    assert not (vault / annotations.annotation_rel(NOTE_PATH)).exists()


def test_a_page_annotation_carries_no_anchor_while_a_selection_one_does(tmp_path):
    vault = _committed_vault(tmp_path)

    page = annotations.create(vault, NOTE_PATH, scope="page", tag="idea", anchor=None, comment="整页想法。")
    selection = _one_annotation(vault)

    assert page["anchor"] is None
    assert selection["anchor"]["heading"] == "小节"
    assert selection["anchor"]["line_hint"] == [7, 7]


# ------------------------------------------------------------------ line ranges


def test_a_selection_annotation_reports_the_line_range_it_is_anchored_to(tmp_path):
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)

    assert annotations.line_range(NOTE, created["anchor"]) == [7, 7]
    # A block that spans lines reports both ends.
    anchor = _anchor("第一段，用来做引言。\n\n## 小节", NOTE, 3)
    assert annotations.line_range(NOTE, anchor) == [3, 5]


def test_a_page_annotation_has_no_range_while_a_vanished_passage_degrades_to_its_section(tmp_path):
    """A page remark points at nothing, so it has no range at all.

    A selection remark whose passage was deleted is a different case: it keeps *a* range — its
    section's heading — because `定位` must still take the user somewhere useful. `drifted` is
    what marks that range as a place to read from rather than the sentence itself.
    """
    vault = _committed_vault(tmp_path)
    page = annotations.create(vault, NOTE_PATH, scope="page", tag="idea", anchor=None, comment="整页想法。")

    assert annotations.locate(NOTE, page["anchor"]) is None

    vanished = _anchor("这句原文已经不在笔记里了。", NOTE, 7, "小节")
    placed = annotations.locate(NOTE, vanished)
    assert placed == annotations.Placement(5, 5, True)  # the `## 小节` heading line
    assert annotations.line_range(NOTE, vanished) == [5, 5]


def test_the_line_range_follows_the_anchor_after_the_note_shifts(tmp_path):
    """The exact text moved down; the reported range is where it is now, not where it was."""
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)
    shifted = "# 长文\n\n新加的一行。\n\n" + NOTE.split("\n", 2)[2]

    assert annotations.line_range(shifted, created["anchor"]) == [9, 9]


# ------------------------------------------------------- elastic anchoring (ticket 03)


def test_an_unchanged_note_answers_from_the_hash_and_the_remembered_hint(tmp_path):
    """Rule 1: `base_hash` still matches, so `line_hint` is simply true — verified, not assumed."""
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)

    placed = annotations.locate(NOTE, created["anchor"])

    assert placed == annotations.Placement(7, 7, False)
    # Confirmed against the passage: a hint pointing at the wrong line is not believed.
    lying = dict(created["anchor"], line_hint=[2, 2])
    assert annotations.locate(NOTE, lying) == annotations.Placement(7, 7, False)


def test_a_unique_passage_that_moved_is_not_drifted(tmp_path):
    """Rule 2: edits elsewhere shift the lines; the passage is still the passage."""
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)
    inserted = NOTE.replace("第一段，用来做引言。", "第一段，用来做引言。\n\n新插的一段。\n\n又多一行。")

    placed = annotations.locate(inserted, created["anchor"])

    assert placed == annotations.Placement(11, 11, False)
    assert placed.drifted is False


def test_repeated_passages_are_disambiguated_by_context_not_by_which_comes_first(tmp_path):
    """Rule 2, several hits: 32 characters either side and the section decide, not the offset.

    `同上。` appears under both sections. The anchor remembers the passage that sits after
    `## 小节`, so relocation must pick that one even though the other comes first in the file.
    """
    note = "# 长文\n\n## 小节\n\n第一处引用，同上。\n\n## 另一节\n\n第二处引用，同上。\n"
    anchor = _anchor("同上。", note, 5, "小节")

    assert annotations.locate(note, anchor) == annotations.Placement(5, 5, False)

    # Move the later occurrence to the top: context still wins over document order.
    reordered = "# 长文\n\n## 另一节\n\n第二处引用，同上。\n\n## 小节\n\n第一处引用，同上。\n"
    assert annotations.locate(reordered, anchor) == annotations.Placement(9, 9, False)


def test_a_repeated_passage_with_identical_context_falls_back_to_the_nearest_line(tmp_path):
    """When the words either side are identical too, the remembered line is the last argument.

    Both `同一句。` occurrences sit in byte-identical surroundings under the same heading, so
    neither context overlap nor the section can separate them; the distance from `line_hint`
    is what picks the right one.
    """
    note = "# 长文\n\n甲\n\n同一句。\n\n甲\n\n同一句。\n"
    surroundings = {"exact": "同一句。", "prefix": "甲\n\n", "suffix": "\n", "heading": "长文"}
    first = {**surroundings, "line_hint": [5, 5]}
    second = {**surroundings, "line_hint": [9, 9]}

    assert annotations.locate(note, first) == annotations.Placement(5, 5, False)
    assert annotations.locate(note, second) == annotations.Placement(9, 9, False)


def test_a_vanished_passage_degrades_to_its_heading_and_says_it_drifted(tmp_path):
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)

    rewritten = NOTE.replace("需要删减的句子。", "换成了完全不同的一整句。")
    placed = annotations.locate(rewritten, created["anchor"])

    assert placed == annotations.Placement(5, 5, True)  # the `## 小节` heading line
    assert placed.drifted is True


def test_a_vanished_passage_whose_heading_is_gone_too_falls_back_to_the_top(tmp_path):
    """Rule 3's second half: no passage, no section — the document start, still drifted."""
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)

    gutted = NOTE.replace("需要删减的句子。", "换掉了。").replace("## 小节", "（这一节被删了）")
    placed = annotations.locate(gutted, created["anchor"])

    assert placed == annotations.Placement(1, 1, True)
    assert placed.drifted is True


def test_a_section_title_matches_whether_or_not_the_anchor_carries_its_hashes(tmp_path):
    """An editor stores `小节`; a hand-written anchor may carry `## 小节`. Same section."""
    note = "# 长文\n\n## 小节\n\n甲\n\n## 另一节\n\n同上。\n\n## 小节\n\n同上。\n"
    written = {**_anchor("同上。", note, 9), "heading": "## 小节"}

    assert annotations.locate(note, written) == annotations.Placement(9, 9, False)


def test_a_fenced_heading_is_never_a_section_to_fall_back_to(tmp_path):
    """`#` inside a code fence is quoted code, exactly as `outline` and `patch` treat it."""
    note = "# 长文\n\n```\n## 假标题\n```\n\n## 真标题\n\n要删的句子。\n"
    anchor = _anchor("要删的句子。", note, 8, "假标题")

    gone = note.replace("要删的句子。", "换掉了。")
    placed = annotations.locate(gone, anchor)

    # The only `## 假标题` is quoted, so no section matches; the fallback is the document top.
    assert placed == annotations.Placement(1, 1, True)


# ------------------------------------------------------- workspace migration (ticket 03)


def test_migrating_carries_the_annotations_and_commits_nothing(tmp_path):
    """The host renamed the note; the review record follows, and the vault's history does not grow."""
    vault = _committed_vault(tmp_path)
    created = _one_annotation(vault)
    before_log = _git(vault, "log", "--oneline")

    plan = annotations.migrate(vault, NOTE_PATH, "归档/长文.md")

    assert plan.payload is not None and plan.touched == [
        annotations.annotation_rel(NOTE_PATH),
        annotations.annotation_rel("归档/长文.md"),
    ]
    assert not (vault / annotations.annotation_rel(NOTE_PATH)).exists()
    moved = annotations.load(vault, "归档/长文.md")
    assert moved["note_path"] == "归档/长文.md"
    assert [a["id"] for a in moved["annotations"]] == [created["id"]]
    assert annotations.load(vault, NOTE_PATH)["annotations"] == []
    assert _git(vault, "log", "--oneline") == before_log


def test_migrating_a_note_with_no_annotations_writes_nothing(tmp_path):
    vault = _committed_vault(tmp_path)

    plan = annotations.migrate(vault, NOTE_PATH, "归档/长文.md")

    assert plan.payload is None and plan.touched == []
    assert not (vault / annotations.annotation_rel("归档/长文.md")).exists()


def test_migrating_onto_a_path_that_already_has_annotations_is_refused(tmp_path):
    """Never merge two notes' review records, and never silently drop one of them."""
    vault = _committed_vault(tmp_path)
    (vault / "归档").mkdir()
    (vault / "归档/长文.md").write_text(NOTE, encoding="utf-8", newline="\n")
    _one_annotation(vault)
    _one_annotation(vault)  # second remark on the same note; both move together
    annotations.create(
        vault,
        "归档/长文.md",
        scope="page",
        tag="idea",
        anchor=None,
        comment="另一篇的想法。",
    )

    with pytest.raises(ValueError, match="annotations already exist"):
        annotations.migrate(vault, NOTE_PATH, "归档/长文.md")

    assert len(annotations.load(vault, NOTE_PATH)["annotations"]) == 2
    assert len(annotations.load(vault, "归档/长文.md")["annotations"]) == 1


def test_migrating_to_the_same_path_is_refused(tmp_path):
    vault = _committed_vault(tmp_path)
    _one_annotation(vault)

    with pytest.raises(ValueError, match="same note"):
        annotations.migrate(vault, NOTE_PATH, NOTE_PATH)
    assert annotations.load(vault, NOTE_PATH)["annotations"]


# ------------------------------------------------------------------ isolation


def test_annotations_never_reach_search_recall_query_notes_or_the_link_graph(ark_server):
    vault = ark_server.vault
    marker = "批注暗号ZK9"
    annotations.create(
        vault,
        "笔记/方舟计划.md",
        scope="page",
        tag="idea",
        anchor=None,
        comment=f"{marker} 这段要重写。",
    )

    # Nothing in the annotation file is discoverable: not its comment, not its path, not its id.
    assert hits(ark_server, marker) == []
    assert recall_note_paths(ark_server, marker) == set()
    assert listed_paths(ark_server) == {
        "笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md",
    }
    graph = json.loads(ark_server.text("links", path="笔记/方舟计划.md"))
    assert graph == {"outgoing": [], "backlinks": []}
    # And the note itself is still exactly the note.
    assert ark_server.text("read", path="笔记/方舟计划.md").count(marker) == 0
