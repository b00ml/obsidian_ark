"""The AI-retrieval privacy valve: `ark_ai: false` and `[core] ai_exclude`.

The rule under test is one sentence: a note the user marked private is *physically absent* from
the derived index. It is not filtered at query time — `search`, `recall`, `query_notes` and the
`related_links` of public notes cannot leak what they cannot see — and it is still a note the
user can open by name, because the valve governs discovery, not access.

Everything is observed through the MCP surface and the vault files.
"""

import json
import subprocess

import pytest


def add_notes(vault, notes: dict[str, str]) -> None:
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "--", *notes], ["commit", "-q", "-m", "privacy notes"]):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=vault,
            check=True,
            capture_output=True,
        )


def private(text: str) -> str:
    """A note whose frontmatter marks it AI-invisible."""
    return f"---\nark_ai: false\n---\n{text}"


def hits(server, query: str) -> list[dict]:
    result = server.call("search", query=query)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def note_paths(server) -> set[str]:
    result = server.call("query_notes", limit=200)
    assert not result.is_error, result.content
    return {row["path"] for row in result.structured_content["result"]}


def recall_paths(server, query: str) -> set[str]:
    result = server.call("recall", query=query)
    assert not result.is_error, result.content
    return {r["path"] for r in result.structured_content["results"] if r["source"] == "note"}


def test_a_note_marked_ark_ai_false_is_invisible_to_search_and_query_notes(ark_server):
    add_notes(
        ark_server.vault,
        {
            "私密/日记.md": private("# 日记\n\n今天研究了量子纠缠实验。\n"),
            "公开/研究.md": "# 研究\n\n量子纠缠实验的笔记。\n",
        },
    )

    assert [hit["path"] for hit in hits(ark_server, "量子纠缠")] == ["公开/研究.md"]
    assert note_paths(ark_server) == {
        "笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md", "公开/研究.md",
    }


def test_a_note_marked_ark_ai_false_is_invisible_to_recall(ark_server):
    add_notes(ark_server.vault, {"私密/日记.md": private("# 日记\n\n量子纠缠实验。\n")})

    assert recall_paths(ark_server, "量子纠缠") == set()


def test_the_quoted_and_yes_no_spellings_of_ark_ai_false_also_exclude(ark_server):
    """Frontmatter is hand-written, so the string forms a human types must mean the same thing."""
    add_notes(
        ark_server.vault,
        {
            "私密/引号.md": '---\nark_ai: "false"\n---\n# 甲\n\n量子纠缠实验。\n',
            "私密/大写.md": "---\nARK_AI: FALSE\n---\n# 乙\n\n量子纠缠实验。\n",
            "私密/否.md": "---\nark_ai: no\n---\n# 丙\n\n量子纠缠实验。\n",
            "公开/照常.md": "---\nark_ai: true\n---\n# 丁\n\n量子纠缠实验。\n",
        },
    )

    assert [hit["path"] for hit in hits(ark_server, "量子纠缠")] == ["公开/照常.md"]


def test_an_excluded_note_still_opens_by_path_for_the_user(ark_server):
    """The valve is discovery isolation, not a lock: `read` still serves the note by name."""
    add_notes(
        ark_server.vault,
        {"私密/日记.md": private("# 日记\n\n只有我看的内容。\n")},
    )

    assert ark_server.text("read", path="私密/日记.md").endswith("只有我看的内容。\n")
    assert ark_server.text("links", path="私密/日记.md") == '{"outgoing": [], "backlinks": []}'


def test_ai_exclude_config_hides_a_directory_and_everything_under_it(start_ark):
    server = start_ark(core_toml='ai_exclude = ["私人", "日记/账本"]\n')
    add_notes(
        server.vault,
        {
            "私人/日记.md": "# 日记\n\n量子纠缠实验。\n",
            "私人/深/更私密.md": "# 更私密\n\n量子纠缠实验。\n",
            "日记/账本/十一月.md": "# 十一月\n\n量子纠缠实验。\n",
            "日记/公开.md": "# 公开\n\n量子纠缠实验。\n",
            # A sibling that merely begins with the same characters is a different directory.
            "私人档案.md": "# 档案\n\n量子纠缠实验。\n",
        },
    )

    assert [hit["path"] for hit in hits(server, "量子纠缠")] == ["日记/公开.md", "私人档案.md"]
    assert note_paths(server) == {
        "笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md",
        "日记/公开.md", "私人档案.md",
    }
    # Still readable by name: exclusion is about discovery, not access.
    assert server.text("read", path="私人/日记.md").endswith("量子纠缠实验。\n")


def test_both_valves_apply_together(start_ark):
    server = start_ark(core_toml='ai_exclude = ["私人"]\n')
    add_notes(
        server.vault,
        {
            "公开/标记.md": private("# 标记\n\n量子纠缠实验。\n"),
            "私人/目录.md": "# 目录\n\n量子纠缠实验。\n",
            "公开/正常.md": "# 正常\n\n量子纠缠实验。\n",
        },
    )

    assert [hit["path"] for hit in hits(server, "量子纠缠")] == ["公开/正常.md"]
    assert note_paths(server) == {
        "笔记/方舟计划.md", "笔记/读书/三体.md", "收件箱.md", "raw/原文.md", "公开/正常.md",
    }


def _config_error(tmp_path, core_toml: str) -> str:
    """Run `ark init`-shaped config loading and return the message `ark.toml` was refused with."""
    (tmp_path / "ark.toml").write_text(
        f'vault = "."\n\n[core]\nlisten = "127.0.0.1:8650"\n{core_toml}', encoding="utf-8"
    )
    from ark_core.config import ConfigError, load_config

    try:
        load_config(tmp_path / "ark.toml")
    except ConfigError as e:
        return str(e)
    raise AssertionError(f"this ai_exclude should have been refused: {core_toml!r}")


@pytest.mark.parametrize(
    ("core_toml", "expected"),
    [
        ('ai_exclude = "私人"', "must be a list"),
        ("ai_exclude = [1, 2]", "must be a list"),
        ('ai_exclude = [""]', "must not be empty"),
        ('ai_exclude = ["  "]', "must not be empty"),
        ('ai_exclude = ["../外面"]', "inside the vault"),
        ('ai_exclude = ["私人/../../外面"]', "inside the vault"),
        ('ai_exclude = ["/绝对路径"]', "vault-relative"),
        ('ai_exclude = [".隐藏"]', "inside the vault"),
        ('ai_exclude = ["私人/.隐藏"]', "inside the vault"),
        ('ai_exclude = ["ark"]', "Ark's own state"),
        ('ai_exclude = ["ark/memory"]', "Ark's own state"),
    ],
)
def test_ai_exclude_is_validated_when_the_config_is_loaded(tmp_path, core_toml, expected):
    message = _config_error(tmp_path, core_toml)

    assert expected in message, message
    assert "ai_exclude" in message


def test_ai_exclude_accepts_the_spellings_a_hand_written_config_uses(tmp_path):
    """Slash direction, a trailing slash and case are spelling, not meaning."""
    from ark_core.config import ExcludeDirs, load_config

    (tmp_path / "ark.toml").write_text(
        'vault = "."\n\n[core]\n'
        'ai_exclude = ["私人/", "日记\\\\账本", "RAW\\\\秘密", "私人"]\n',
        encoding="utf-8",
    )

    config = load_config(tmp_path / "ark.toml")

    assert isinstance(config.ai_exclude, ExcludeDirs)
    assert config.ai_exclude.matches("私人/日记.md")
    assert config.ai_exclude.matches("日记/账本/十一月.md")
    assert config.ai_exclude.matches("raw/秘密/x.md")  # case- and separator-insensitive
    assert config.ai_exclude.matches("RAW/秘密/更深.md")
    # A prefix names a *directory*, so a note that merely shares its name is not under it.
    assert not config.ai_exclude.matches("RAW/秘密.md")
    assert not config.ai_exclude.matches("私人档案.md")
    assert not config.ai_exclude.matches("日记/公开.md")
    assert len(config.ai_exclude) == 3  # the duplicate `私人` collapsed


def test_an_excluded_note_leaks_nothing_through_the_new_hit_fields(ark_server):
    """`summary` and `section` are derived from the note, so they are as private as the note.

    They come from `notes_meta`, which the valve empties for an excluded note — the point of
    putting the metadata in the same index rather than reading it at query time is that there is
    nothing left to leak.
    """
    add_notes(
        ark_server.vault,
        {
            "公开/研究.md": "# 研究\n\n量子纠缠实验。\n",
            "私密/私密.md": "---\nark_ai: false\nsummary: 私密的摘要\n---\n# 私密\n\n量子纠缠实验。\n",
        },
    )

    found = hits(ark_server, "量子纠缠")
    recalled = recall_paths(ark_server, "量子纠缠")

    assert [hit["path"] for hit in found] == ["公开/研究.md"]
    assert recalled == {"公开/研究.md"}
    assert "私密的摘要" not in str(found)


def test_an_excluded_note_leaks_nothing_through_related_links_as_a_target(ark_server):
    """The public note links *to* the private one. The private note must not appear as a pointer.

    The hit's own `snippet` still quotes the public note's body, which is the user's own writing
    and what `read` returns verbatim; the valve governs which notes are discoverable, not the
    text of a note the user may open. What must never appear is the private note as a *result*.
    """
    add_notes(
        ark_server.vault,
        {
            "公开/枢纽.md": "# 枢纽\n\n量子纠缠实验。见 [[私密日记]] 与 [[公开邻居]]。\n",
            "私密/私密日记.md": private("# 私密日记\n\n量子纠缠实验。\n"),
            "公开/公开邻居.md": "# 公开邻居\n\n别的内容。\n",
        },
    )

    hit = next(h for h in hits(ark_server, "量子纠缠") if h["path"] == "公开/枢纽.md")
    pointers = {(r["path"], r["title"]) for r in hit["related_links"]}

    assert pointers == {("公开/公开邻居.md", "公开邻居")}
    assert {h["path"] for h in hits(ark_server, "量子纠缠")} == {"公开/枢纽.md"}


def test_an_excluded_note_leaks_nothing_through_related_links_as_a_source(ark_server):
    """The private note links *to* the public one. No backlink may point from it either."""
    add_notes(
        ark_server.vault,
        {
            "公开/枢纽.md": "# 枢纽\n\n量子纠缠实验。\n",
            "私密/私密日记.md": private("# 私密日记\n\n见 [[枢纽]]。\n"),
        },
    )

    hit = next(h for h in hits(ark_server, "量子纠缠") if h["path"] == "公开/枢纽.md")

    assert hit["related_links"] == []


def test_a_public_note_linking_only_to_a_private_one_becomes_an_orphan(ark_server):
    """Degrees count only edges that exist. A link to an excluded note is not an edge."""
    add_notes(
        ark_server.vault,
        {
            "公开/只有私链.md": "# 只有私链\n\n见 [[私密日记]]。\n",
            "私密/私密日记.md": private("# 私密日记\n\n正文。\n"),
        },
    )

    found = {row["path"]: (row["out_degree"], row["in_degree"]) for row in rows(ark_server)}

    assert found["公开/只有私链.md"] == (0, 0)
    assert "私密/私密日记.md" not in found


def rows(server, **arguments) -> list[dict]:
    arguments.setdefault("limit", 200)
    result = server.call("query_notes", **arguments)
    assert not result.is_error, result.content
    return result.structured_content["result"]


def test_the_links_tool_reports_no_neighbour_from_an_excluded_note(ark_server):
    """`links` walks the vault itself, so it must apply the same valve the index does.

    Both directions matter: a private note that links to `公开/枢纽.md` must not appear as one of
    its backlinks, and a link *from* the hub into a private note must not appear in its outgoing
    list. The hub itself is named explicitly, so it stays readable — the same rule `read` follows.
    """
    add_notes(
        ark_server.vault,
        {
            "公开/枢纽.md": "# 枢纽\n\n量子纠缠实验，见 [[私密日记]]。\n",
            "私密/私密日记.md": private("# 私密日记\n\n见 [[枢纽]]。\n"),
        },
    )

    result = ark_server.call("links", path="公开/枢纽.md")
    assert not result.is_error, result.content
    found = json.loads(result.content[0].text)

    assert found["backlinks"] == []
    assert found["outgoing"] == []


def test_the_links_tool_opens_an_excluded_note_named_by_path(ark_server):
    """An explicitly named private note is readable by `links`, as it is by `read` and `outline`."""
    add_notes(
        ark_server.vault,
        {
            "公开/枢纽.md": "# 枢纽\n\n量子纠缠实验。\n",
            "私密/私密日记.md": private("# 私密日记\n\n见 [[枢纽]]。\n"),
        },
    )

    result = ark_server.call("links", path="私密/私密日记.md")
    assert not result.is_error, result.content
    found = json.loads(result.content[0].text)

    assert found["outgoing"] == ["公开/枢纽.md"]


def test_a_note_that_becomes_private_is_purged_from_the_index_on_the_next_sync(ark_server):
    """The valve must close on notes already indexed, not only on notes indexed while private."""
    add_notes(
        ark_server.vault,
        {
            "公开/研究.md": "# 研究\n\n量子纠缠实验。见 [[会变私密]]。\n",
            "会变私密.md": "# 会变私密\n\n量子纠缠实验。\n",
        },
    )
    assert {hit["path"] for hit in hits(ark_server, "量子纠缠")} == {"公开/研究.md", "会变私密.md"}
    assert {row["path"]: row["in_degree"] for row in rows(ark_server)}["会变私密.md"] == 1

    (ark_server.vault / "会变私密.md").write_text(
        private("# 会变私密\n\n量子纠缠实验。\n"), encoding="utf-8", newline="\n"
    )

    assert {hit["path"] for hit in hits(ark_server, "量子纠缠")} == {"公开/研究.md"}
    assert "会变私密.md" not in note_paths(ark_server)
    # And it is gone from the graph in both directions: no stale backlink survives.
    hit = next(h for h in hits(ark_server, "量子纠缠") if h["path"] == "公开/研究.md")
    assert hit["related_links"] == []
    assert {row["path"]: row["out_degree"] for row in rows(ark_server)}["公开/研究.md"] == 0


def test_the_privacy_decision_is_remembered_so_an_unchanged_vault_is_not_reread(ark_server):
    """The valve costs one frontmatter read per *changed* note, not one per note per query."""
    add_notes(ark_server.vault, {"私密/日记.md": private("# 日记\n\n量子纠缠实验。\n")})
    assert hits(ark_server, "量子纠缠") == []

    import sqlite3

    db = sqlite3.connect(ark_server.vault / ".ark" / "index.db")
    try:
        cached = dict(db.execute("SELECT path, excluded FROM ai_flags"))
    finally:
        db.close()

    assert cached["私密/日记.md"] == 1
    assert cached["笔记/读书/三体.md"] == 0


def test_a_note_dropped_from_ai_exclude_comes_back_on_the_next_sync(tmp_path):
    """Turning the valve off is a config change; a restart re-indexes the directory."""
    from support import core_conftest

    fixtures = core_conftest()

    vault = fixtures.make_vault(tmp_path)
    port = fixtures._free_port()

    def write_config(exclude: str) -> None:
        (vault / "ark.toml").write_text(
            f'vault = "{vault.as_posix()}"\nreadonly = ["raw/"]\n\n'
            f'[core]\nlisten = "127.0.0.1:{port}"\n{exclude}',
            encoding="utf-8",
        )

    import subprocess as sp
    import sys

    sp.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
    write_config('ai_exclude = ["公开"]\n')
    (vault / "公开").mkdir()
    (vault / "公开/研究.md").write_text("# 研究\n\n量子纠缠实验。\n", encoding="utf-8")

    def serve():
        logfile = (tmp_path / "ark-serve.log").open("ab")
        proc = sp.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=vault, stdout=logfile, stderr=sp.STDOUT,
        )
        logfile.close()
        fixtures._wait_until_listening(proc, port, tmp_path / "ark-serve.log")
        return fixtures.ArkServer(
            vault, port, fixtures._read_token(vault), tmp_path / "ark-serve.log", proc
        ), proc

    server, proc = serve()
    try:
        assert hits(server, "量子纠缠") == []
    finally:
        server.stop()

    write_config("")
    (vault / ".ark" / "index.db").unlink()
    server, proc = serve()
    try:
        assert [hit["path"] for hit in hits(server, "量子纠缠")] == ["公开/研究.md"]
    finally:
        server.stop()