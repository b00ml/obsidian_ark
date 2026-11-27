"""`ark inspect`: talk to a running Core the way a host does.

Answering "what tools does this service publish, and what does one call actually return" used to
mean writing a throwaway MCP client each time - a dozen lines of `streamable_http_client` plus the
token, retyped per question and thrown away after. These three subcommands make the same probes
repeatable, and they read the live vault rather than a rebuilt copy of it.

    ark inspect tools                 # every published tool, with its trusted contract
    ark inspect call read path=\\u6536\\u4ef6\\u7bb1.md   # one call, result and _meta
    ark inspect stream "\\u4f60\\u597d"              # the SSE event skeleton of one turn

The details that used to cost a round trip each: a tool's contract lives in `_meta.ark`, and a
tool result's own metadata sits at the *top level* of `CallToolResult.meta` (not nested under
`ark`), alongside the transport's `io.modelcontextprotocol/serverInfo`.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

# A host-facing client, not the in-process server: `mcp` is already a dependency of ark-core.
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


def _endpoint(vault: Path) -> tuple[str, str]:
    """`(base_url, token)` for the running service that owns `vault`."""
    from ark_core.config import load_config

    config = load_config(vault / "ark.toml")
    token = config.token
    if not token:
        raise SystemExit(f"ark inspect: {vault}/.env has no ARK_TOKEN")
    return f"http://{config.host}:{config.port}", token


def _parse_arguments(pairs: list[str]) -> dict:
    """`path=a.md count=3 flag` -> `{"path": "a.md", "count": 3, "flag": True}`.

    Values are read as JSON when they parse as JSON, so a list or number arrives as itself and a
    bare word stays a string.
    """
    out: dict = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep:
            out[key] = True
            continue
        try:
            out[key] = json.loads(raw)
        except json.JSONDecodeError:
            out[key] = raw
    return out


async def _with_client(vault: Path, work):
    import httpx

    base, token = _endpoint(vault)
    try:
        async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=120) as http:
            async with Client(streamable_http_client(base + "/mcp", http_client=http)) as client:
                return await work(client)
    except BaseException as exc:  # anyio wraps the transport error in a group
        cause = _connection_cause(exc)
        if cause is not None:
            raise SystemExit(
                f"ark inspect: cannot reach the service at {base} ({cause}).\n"
                f"  Is `ark serve` running for this vault? Check with: ark inspect tools --vault <vault>"
            ) from None
        raise


def _connection_cause(exc: BaseException) -> str | None:
    """The transport-level reason inside an exception group, if the failure was a connection one."""
    import httpx

    seen = set()
    stack = [exc]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, httpx.ConnectError):
            return "connection refused"
        if isinstance(current, httpx.TimeoutException):
            return "timed out"
        stack.extend(getattr(current, "exceptions", ()) or ())
        if current.__cause__ is not None:
            stack.append(current.__cause__)
    return None


def show_tools(vault: Path) -> None:
    from ark_core import contract

    async def work(client):
        return (await client.list_tools()).tools

    tools = asyncio.run(_with_client(vault, work))
    if not tools:
        print("no tools published")
        return

    rows = []
    for tool in tools:
        declared = contract.parse(tool.meta)
        rows.append((
            declared["group"] if declared else "unclassified",
            declared["side_effect"] if declared else "external_write",
            tool.name,
            tool.description or "",
        ))
    rows.sort()

    width = max(len(row[2]) for row in rows)
    print(f"{len(rows)} tools")
    for group, side_effect, name, description in rows:
        asks = "asks" if side_effect == contract.EXTERNAL_WRITE else "runs"
        print(f"  {name:<{width}}  {group:<20} {side_effect:<14} {asks}")
        first = description.strip().splitlines()[0] if description.strip() else ""
        if first:
            print(f"  {'':<{width}}  {first[:100]}")


def call_tool(vault: Path, tool: str, arguments: list[str]) -> None:
    def work(client):
        return client.call_tool(tool, _parse_arguments(arguments))

    result = asyncio.run(_with_client(vault, work))
    print(f"{tool}  is_error={result.is_error}")
    for item in result.content:
        text = getattr(item, "text", None)
        if text is not None:
            print(text)
        else:
            print(f"[{getattr(item, 'type', '?')} content]")
    if result.meta:
        # The tool's own metadata shares this mapping with the transport's server info.
        own = {k: v for k, v in result.meta.items() if not k.startswith("io.")}
        if own:
            print(f"\n_meta: {json.dumps(own, ensure_ascii=False, default=str)}")


def show_stream(vault: Path, prompt: str, session: str | None) -> None:
    """One turn's SSE skeleton: event name, then a bounded slice of its data."""
    import uuid

    import httpx

    base, token = _endpoint(vault)
    body = {
        "model": "ark",
        "session_id": session or f"inspect-{uuid.uuid4().hex[:8]}",
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
    }
    current = None
    with httpx.stream("POST", f"{base}/v1/chat/completions", json=body,
                      headers={"Authorization": f"Bearer {token}"}, timeout=300) as response:
        if response.status_code != 200:
            print(f"HTTP {response.status_code}")
        for line in response.iter_lines():
            if line.startswith("event: "):
                current = line[7:].strip()
                continue
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                print("[DONE]")
                break
            if current and current.startswith("ark."):
                # The agent's own events are small and interesting; print them whole.
                print(f"\n== {current} ==")
                print(payload[:1200])
            current = None
