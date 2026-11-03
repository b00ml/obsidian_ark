"""CORS preflight handling for app://obsidian.md and allowed_hosts origins."""

import httpx


def test_cors_preflight_for_obsidian_origin(ark_server):
    """OPTIONS preflight from app://obsidian.md should succeed without Bearer token."""
    response = httpx.request(
        "OPTIONS",
        ark_server.url,
        headers={
            "Origin": "app://obsidian.md",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,mcp-session-id",
        },
    )

    assert response.status_code == 200
    assert "app://obsidian.md" in response.headers.get("Access-Control-Allow-Origin", "")
    assert "authorization" in response.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "content-type" in response.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "mcp-session-id" in response.headers.get("Access-Control-Allow-Headers", "").lower()
    assert "mcp-session-id" in response.headers.get("Access-Control-Expose-Headers", "").lower()


def test_cors_preflight_allows_every_header_the_mcp_client_sends(ark_server):
    """The MCP transport adds headers the browser preflights; each must be allowed.

    A browser only proceeds when Access-Control-Allow-Headers covers every requested header.
    `mcp-protocol-version` arrives only after the initialize handshake, so a server that allows
    just `mcp-session-id` connects, lists tools, and then fails every later call — which is how
    the Obsidian history and memory panels lost their connection.
    """
    requested = ["authorization", "content-type", "mcp-session-id", "mcp-protocol-version", "last-event-id"]
    response = httpx.request(
        "OPTIONS",
        ark_server.url,
        headers={
            "Origin": "app://obsidian.md",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": ",".join(requested),
        },
    )

    assert response.status_code == 200
    allowed = response.headers.get("Access-Control-Allow-Headers", "").lower().replace(" ", "")
    for header in requested:
        assert header in allowed, f"preflight does not allow {header}"


def test_cors_preflight_allows_the_methods_the_mcp_client_uses(ark_server):
    """A session ends with DELETE /mcp, so the preflight must allow more than POST."""
    for method in ("POST", "GET", "DELETE"):
        response = httpx.request(
            "OPTIONS",
            ark_server.url,
            headers={"Origin": "app://obsidian.md", "Access-Control-Request-Method": method},
        )
        assert response.status_code == 200
        assert method in response.headers.get("Access-Control-Allow-Methods", "")


def test_cors_preflight_for_localhost_origin(ark_server):
    """OPTIONS preflight from localhost should succeed."""
    response = httpx.request(
        "OPTIONS",
        ark_server.url,
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert "localhost" in response.headers.get("Access-Control-Allow-Origin", "")


def test_cors_preflight_for_unknown_origin_is_rejected(ark_server):
    """OPTIONS preflight from unknown origin should be rejected."""
    response = httpx.request(
        "OPTIONS",
        ark_server.url,
        headers={
            "Origin": "http://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )

    # CORS middleware should reject by not setting CORS headers or returning 403
    assert response.status_code in (403, 400) or "evil.example.com" not in response.headers.get("Access-Control-Allow-Origin", "")


def test_cors_actual_request_still_requires_bearer_token(ark_server):
    """POST from app://obsidian.md still requires Bearer token after preflight."""
    response = httpx.post(
        ark_server.url,
        json={"jsonrpc": "2.0", "method": "initialize", "params": {}, "id": 1},
        headers={"Origin": "app://obsidian.md"},
    )

    # Should fail with 401 because no Bearer token
    assert response.status_code == 401
