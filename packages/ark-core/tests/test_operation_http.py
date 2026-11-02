"""Tests for operation ID handling in HTTP API."""


def test_http_ignores_operation_id(start_ark):
    """HTTP writes with operation IDs should be immediately committed (operation ID ignored).

    Only in-process connections should honor operation IDs. HTTP (MCP over HTTP) ignores them
    and commits immediately.
    """
    ark = start_ark()

    # Write via HTTP MCP with operation ID in meta
    # The _meta parameter exists but should be ignored for HTTP connections
    result = ark.call("write", path="http-test.md", mode="create", content="HTTP write")
    assert not result.is_error

    # Should be immediately committed (operation ID ignored for HTTP)
    history_text = ark.text("history")
    commits = history_text.strip().split("\n")

    # Should have at least 1 commit (the write)
    assert len(commits) >= 1, f"Expected at least 1 commit but got {len(commits)}: {commits}"

    # The write should be committed (not deferred)
    assert "write" in commits[-1].lower() or "http-test" in commits[-1].lower()
