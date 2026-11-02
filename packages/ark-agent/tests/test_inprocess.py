"""Core in-process connection: returns MCP client for agent to call ark-core tools."""

import pytest


@pytest.mark.anyio
async def test_connect_inprocess_returns_working_mcp_client(tmp_path):
    """Agent connects to Core in-process via connect_inprocess(), gets working MCP Client."""
    from ark_core.inprocess import connect_inprocess

    # Create minimal vault
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / ".git").mkdir()

    # Create minimal ark.toml
    config_path = vault / "ark.toml"
    config_path.write_text(
        """
vault = "."

[core]
listen = "127.0.0.1:8650"
""",
        encoding="utf-8",
    )

    # connect_inprocess should return an MCP client
    async with connect_inprocess(vault) as client:
        # Verify it's a working client by listing tools
        result = await client.list_tools()
        tool_names = [t.name for t in result.tools]

        # Should have core tools
        assert "read" in tool_names
        assert "search" in tool_names
        assert "write" in tool_names
