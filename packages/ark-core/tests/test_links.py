"""`links`, observed through the tool result."""

import json
import subprocess


def add_notes(vault, notes: dict[str, str]) -> None:
    """Write notes into the vault and commit them, so later tests start from a clean tree."""
    for rel, text in notes.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "-A"], ["commit", "-q", "-m", "add link notes"]):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=vault,
            check=True,
            capture_output=True,
        )


def git(vault, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=vault, check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def git_log(vault) -> list[str]:
    """Commit subjects, newest first."""
    return git(vault, "log", "--format=%s").splitlines()


def links(ark_server, path: str) -> dict:
    return json.loads(ark_server.text("links", path=path))


def test_wikilinks_give_outgoing_links_and_backlinks(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/索引.md": "# 索引\n\n见 [[方舟计划]] 和 [[三体]]。\n",
            "收件箱.md": "# 收件箱\n\n先看 [[方舟计划]]。\n",
        },
    )

    plan = links(ark_server, "笔记/方舟计划.md")
    index = links(ark_server, "笔记/索引.md")

    assert plan["outgoing"] == []
    assert plan["backlinks"] == ["收件箱.md", "笔记/索引.md"]
    assert index["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]
    assert index["backlinks"] == []


def test_markdown_links_resolve_relative_to_the_linking_note(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/读书/书单.md": "[三体](三体.md) 和 [计划](../方舟计划.md#风险) 和 [收件箱](/收件箱.md)\n",
        },
    )

    shelf = links(ark_server, "笔记/读书/书单.md")

    assert shelf["outgoing"] == ["收件箱.md", "笔记/方舟计划.md", "笔记/读书/三体.md"]
    assert links(ark_server, "笔记/读书/三体.md")["backlinks"] == ["笔记/读书/书单.md"]


def test_percent_encoded_and_extensionless_markdown_links_resolve(ark_server):
    add_notes(
        ark_server.vault,
        {
            "笔记/读书/我的 书单.md": "[a](%E4%B8%89%E4%BD%93.md) [b](<../方舟计划>) [c](./三体)\n",
        },
    )

    assert links(ark_server, "笔记/读书/我的 书单.md")["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]


def test_alias_heading_embed_and_path_forms_of_wikilinks(ark_server):
    add_notes(
        ark_server.vault,
        {
            "收件箱.md": "[[方舟计划|计划]] [[三体#第一章]] ![[读书/三体]] [[笔记/方舟计划.md]]\n",
        },
    )

    assert links(ark_server, "收件箱.md")["outgoing"] == ["笔记/方舟计划.md", "笔记/读书/三体.md"]


def test_code_external_and_unresolved_links_are_not_links(ark_server):
    add_notes(
        ark_server.vault,
        {
            "收件箱.md": (
                "`[[方舟计划]]`\n\n```\n[[三体]]\n[x](笔记/方舟计划.md)\n```\n\n"
                "[web](https://example.com/a.md) [[不存在]] [x](不存在.md) [up](../../x.md)\n"
            ),
        },
    )

    assert links(ark_server, "收件箱.md")["outgoing"] == []


def test_links_rejects_missing_and_out_of_vault_notes(ark_server):
    for path in ("不存在.md", "../x.md"):
        assert ark_server.call("links", path=path).is_error


def read(vault, rel: str) -> str:
    return (vault / rel).read_bytes().decode("utf-8")


def test_move_renames_the_note_and_updates_inbound_wikilinks_in_one_commit(ark_server):
    vault = ark_server.vault
    add_notes(vault, {"收件箱.md": "先看 [[方舟计划]]。\n", "笔记/索引.md": "见 [[方舟计划#风险|计划]]\n"})
    before = git_log(vault)

    ark_server.text("move", src="笔记/方舟计划.md", dst="笔记/项目/方舟路线.md")

    assert not (vault / "笔记/方舟计划.md").exists()
    assert (vault / "笔记/项目/方舟路线.md").exists()
    assert read(vault, "收件箱.md") == "先看 [[方舟路线]]。\n"
    assert read(vault, "笔记/索引.md") == "见 [[方舟路线#风险|计划]]\n"
    after = git_log(vault)
    assert after[1:] == before
    assert after[0] == "ark(unknown): move 笔记/方舟计划.md -> 笔记/项目/方舟路线.md"
    changed = git(vault, "-c", "core.quotepath=false", "show", "--no-renames", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(changed) == sorted(["笔记/方舟计划.md", "笔记/项目/方舟路线.md", "收件箱.md", "笔记/索引.md"])
