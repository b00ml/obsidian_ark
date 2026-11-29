"""`ark inspect` against a real service: the probe a person reaches for when debugging.

These are the questions that used to be answered by writing a throwaway MCP client: what does the
service publish, what does one call return, and where does a tool result's own `_meta` sit. The
last one is the detail that cost a wrong diagnosis once - the metadata is at the top level of
`CallToolResult.meta`, not nested under `ark`.
"""


import pytest

from ark_core import cli, inspect_cli


def test_inspect_tools_lists_every_tool_with_its_contract(start_ark_subprocess, capsys):
    ark = start_ark_subprocess()

    inspect_cli.show_tools(ark.vault)

    out = capsys.readouterr().out
    assert "tools" in out
    # The contract columns: a read tool runs without asking, a write is named as such.
    assert "read" in out and "core" in out and "runs" in out
    assert "vault_write" in out


def test_inspect_call_prints_the_result_and_its_metadata_at_top_level(start_ark_subprocess, capsys):
    """The `_meta` a host needs (`total_lines`, `shown_range`) is not nested under `ark`."""
    ark = start_ark_subprocess(files={"收件箱.md": "# 收件箱\n\n待整理。\n"})

    inspect_cli.call_tool(ark.vault, "read", ["path=收件箱.md"])

    out = capsys.readouterr().out
    assert "is_error=False" in out
    assert "待整理。" in out
    assert '"total_lines"' in out and '"shown_range"' in out


def test_inspect_call_passes_a_json_argument_as_its_real_type(start_ark_subprocess, capsys):
    """`range=[2,3]` must arrive as a list, not the string "[2,3]"."""
    ark = start_ark_subprocess(files={"长笔记.md": "第一行\n第二行\n第三行\n"})

    inspect_cli.call_tool(ark.vault, "read", ["path=长笔记.md", "range=[2,3]"])

    out = capsys.readouterr().out
    assert '"shown_range": [2, 3]' in out
    assert "第二行" in out and "第一行" not in out


def test_inspect_arguments_parse_bare_words_and_json_values():
    assert inspect_cli._parse_arguments(["path=a.md", "limit=3", "flag"]) == {
        "path": "a.md", "limit": 3, "flag": True}


def test_inspect_says_so_when_the_service_is_not_listening(tmp_path):
    """A vault whose service is down must answer with a clear error, not a traceback about ports."""
    (tmp_path / "ark.toml").write_text('vault = "."\n[core]\nlisten = "127.0.0.1:1"\n', encoding="utf-8")
    (tmp_path / ".env").write_text("ARK_TOKEN=deadbeef\n", encoding="utf-8")

    with pytest.raises(SystemExit):
        cli.main(["inspect", "tools", "--vault", str(tmp_path)])
