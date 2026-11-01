"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

from typing import AsyncIterator

from ark_core.config import Config


class Agent:
    """Executes agent turns with LLM streaming and MCP tool calls."""

    def __init__(self, config: Config, session_id: str):
        self.config = config
        self.session_id = session_id

    async def run_turn(self, messages: list[dict]) -> AsyncIterator[dict]:
        """Execute one agent turn: stream LLM response with tool calls.

        Yields SSE events:
        - chat.completion.chunk: LLM streaming chunks
        - ark.tool_call: tool invocation
        - ark.tool_result: tool result
        - ark.snapshot: turn snapshot
        """
        raise NotImplementedError("Agent.run_turn not yet implemented")
