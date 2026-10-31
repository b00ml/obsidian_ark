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
