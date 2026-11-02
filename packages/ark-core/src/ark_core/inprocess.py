"""In-process MCP connection for agent to call ark-core tools."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from mcp.client.session import ClientSession

from ark_core import history
from ark_core.config import load_config
from ark_core.server import create_server


class _InProcessSession(ClientSession):
    """Wraps ClientSession to intercept meta and set operation ID before tool calls."""

    def __init__(self, *args, vault: Path = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._vault = vault

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        read_timeout_seconds=None,
        progress_callback=None,
        *,
        meta: dict[str, Any] | None = None
    ):
        # Extract operation ID from meta and set it in the ContextVar
        op_id = meta.get("ark/operation") if meta else None
        history.set_operation_id(op_id)
        try:
            return await super().call_tool(name, arguments, read_timeout_seconds, progress_callback, meta=meta)
        finally:
            # Clear operation ID after the call
            history.set_operation_id(None)

    def finish_operation(self, operation_id: str, summary: str) -> dict[str, Any]:
        """Finish an operation and create turn commit.

        Not an MCP tool - direct Python API for agent to call.

        Returns:
            {"commit": str | None, "files": int}
        """
        return history.finish_operation(self._vault, operation_id, summary)


@asynccontextmanager
async def connect_inprocess(vault: Path):
    """
    Create an in-process MCP client connected to ark-core tools.

    Yields a ClientSession that can call ark-core tools.
    The server is created from the vault's ark.toml config.
    """
    # Load config from vault
    config_path = vault / "ark.toml"
    config = load_config(config_path)

    # Create the ArkServer instance (MCPServer)
    ark_server = create_server(config, recover=False)

    # MCPServer wraps a lower-level Server instance at _lowlevel_server
    # Use that for the in-process connection
    server = ark_server._lowlevel_server

    # Create bidirectional memory streams for client-server communication
    server_to_client_send, server_to_client_receive = anyio.create_memory_object_stream(1)
    client_to_server_send, client_to_server_receive = anyio.create_memory_object_stream(1)

    # Get initialization options from the server
    init_options = server.create_initialization_options()

    # Start the server task in the background
    async with anyio.create_task_group() as tg:
        tg.start_soon(
            server.run,
            client_to_server_receive,
            server_to_client_send,
            init_options,
        )

        try:
            # Create client session with the streams (use our wrapper with vault)
            async with _InProcessSession(
                read_stream=server_to_client_receive,
                write_stream=client_to_server_send,
                vault=vault,
            ) as session:
                # Initialize the session
                await session.initialize()
                yield session
        finally:
            tg.cancel_scope.cancel()
