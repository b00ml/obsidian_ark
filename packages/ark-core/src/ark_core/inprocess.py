"""In-process MCP connection for agent to call ark-core tools."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from mcp.client.session import ClientSession

from ark_core import history
from ark_core.server import ArkServer


class _InProcessSession(ClientSession):
    """MCP client with the trusted service's operation-finalization API."""

    def __init__(self, *args, vault: Path = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._vault = vault

    def finish_operation(self, operation_id: str, summary: str) -> dict[str, Any]:
        """Finish an operation and create turn commit.

        Not an MCP tool - direct Python API for agent to call.

        Returns:
            {"commit": str | None, "files": int}
        """
        return history.finish_operation(self._vault, operation_id, summary)


@asynccontextmanager
async def connect_inprocess(ark_server: ArkServer):
    """
    Create an in-process MCP client connected to ark-core tools.

    Yields a ClientSession that can call ark-core tools.
    Reuses the registry and extension instances composed by the service.
    """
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
            ark_server.run_inprocess,
            client_to_server_receive,
            server_to_client_send,
            init_options,
        )

        try:
            # Create client session with the streams (use our wrapper with vault)
            async with _InProcessSession(
                read_stream=server_to_client_receive,
                write_stream=client_to_server_send,
                vault=ark_server.config.vault,
            ) as session:
                # Initialize the session
                await session.initialize()
                yield session
        finally:
            tg.cancel_scope.cancel()
