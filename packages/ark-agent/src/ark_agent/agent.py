"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

import json
from pathlib import Path
from typing import AsyncIterator

import litellm
from mcp.types import Tool

from ark_core.config import Config
from ark_core.inprocess import connect_inprocess

from .run_log import RunLog
from .usage import UsageTracker


class Agent:
    """Executes agent turns with LLM streaming and MCP tool calls."""

    def __init__(
        self,
        config: Config,
        session_id: str,
        vault: Path,
        max_steps: int = 20,
        usage_tracker: UsageTracker | None = None,
        run_log: RunLog | None = None,
    ):
        self.usage_tracker = usage_tracker or UsageTracker(vault)
        self.run_log = run_log or RunLog(vault)
        self.config = config
        self.session_id = session_id
        self.vault = vault
        self.max_steps = max_steps
        self._step = 0

    async def run_turn(self, messages: list[dict]) -> AsyncIterator[dict]:
        """Execute one agent turn, recording it in the run log."""
        turn_id = self.run_log.start_turn(self.session_id, messages)
        totals = {"input": 0, "output": 0, "error": None}
        try:
            async for event in self._run_steps(messages, turn_id, totals):
                if event["type"] == "ark.error":
                    data = event["data"]
                    totals["error"] = data.get("message") or data.get("error")
                yield event
        finally:
            self.run_log.end_turn(turn_id, totals["input"], totals["output"], totals["error"])

    def _budget_error(self) -> dict | None:
        """Return an ark.error event if the next model call is not allowed."""
        if self.config.agent_session_tokens is None and self.config.agent_daily_tokens is None:
            return {
                "type": "ark.error",
                "data": {"code": "budget", "message": "no [budget.agent] configured: the agent will not call the model"},
            }
        allowed, reason = self.usage_tracker.check_budget(
            self.session_id, self.config.agent_session_tokens, self.config.agent_daily_tokens
        )
        if allowed:
            return None
        return {"type": "ark.error", "data": {"code": "budget", "message": reason}}

    async def _run_steps(self, messages: list[dict], turn_id: str, totals: dict) -> AsyncIterator[dict]:
        self._step = 0
        conversation = messages.copy()

        async with connect_inprocess(self.vault) as session:
            await session.initialize()
            tools_result = await session.list_tools()
            tools = self._format_tools_for_litellm(tools_result.tools)

            while self._step < self.max_steps:
                budget_error = self._budget_error()
                if budget_error:
                    yield budget_error
                    return

                self._step += 1

                try:
                    response = await litellm.acompletion(
                        model=self.config.chat_model,
                        messages=conversation,
                        tools=tools,
                        stream=True,
                        api_base=self.config.chat_api_base,
                        api_key="dummy",
                        stream_options={"include_usage": True},
                    )

                    assistant_message = {"role": "assistant", "content": ""}
                    tool_calls = []

                    step_usage = None
                    async for chunk in response:
                        if getattr(chunk, "usage", None):
                            step_usage = chunk.usage
                        if not chunk.choices:
                            continue

                        delta = chunk.choices[0].delta

                        chunk_data = {
                            "id": chunk.id,
                            "object": "chat.completion.chunk",
                            "created": chunk.created,
                            "model": chunk.model,
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": delta.model_dump(exclude_none=True),
                                    "finish_reason": chunk.choices[0].finish_reason,
                                }
                            ],
                        }

                        yield {"type": "chat.completion.chunk", "data": chunk_data}

                        if delta.content:
                            assistant_message["content"] += delta.content

                        if delta.tool_calls:
                            for tc in delta.tool_calls:
                                while len(tool_calls) <= tc.index:
                                    tool_calls.append({"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
                                if tc.id:
                                    tool_calls[tc.index]["id"] = tc.id
                                if tc.function.name:
                                    tool_calls[tc.index]["function"]["name"] = tc.function.name
                                if tc.function.arguments:
                                    tool_calls[tc.index]["function"]["arguments"] += tc.function.arguments

                    if step_usage:
                        prompt = step_usage.prompt_tokens or 0
                        completion = step_usage.completion_tokens or 0
                        totals["input"] += prompt
                        totals["output"] += completion
                        self.usage_tracker.add_tokens(self.session_id, prompt + completion)

                    if tool_calls:
                        assistant_message["tool_calls"] = tool_calls

                    conversation.append(assistant_message)

                except Exception as e:
                    yield {"type": "ark.error", "data": {"error": f"model error: {str(e)}", "category": "model"}}
                    return

                if not tool_calls:
                    yield {"type": "ark.snapshot", "data": {"step": self._step, "session_id": self.session_id}}
                    return

                tool_results = []
                for tool_call in tool_calls:
                    tool_name = tool_call["function"]["name"]
                    try:
                        arguments = json.loads(tool_call["function"]["arguments"])
                    except json.JSONDecodeError:
                        arguments = {}

                    yield {"type": "ark.tool_call", "data": {"tool": tool_name, "arguments": arguments, "call_id": tool_call["id"]}}

                    # Strip mcp__ark-core__ prefix before calling MCP
                    mcp_tool_name = tool_name.replace("mcp__ark-core__", "")
                    success = True
                    try:
                        result = await session.call_tool(mcp_tool_name, arguments)
                        result_text = self._format_tool_result(result)
                        success = not getattr(result, "isError", False)
                    except Exception as e:
                        result_text = f"Error: {str(e)}"
                        success = False
                    self.run_log.record_tool_call(turn_id, tool_name, arguments, success)

                    yield {"type": "ark.tool_result", "data": {"tool": tool_name, "call_id": tool_call["id"], "result": result_text}}

                    tool_results.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result_text})

                conversation.extend(tool_results)
                yield {"type": "ark.snapshot", "data": {"step": self._step, "session_id": self.session_id}}

            yield {"type": "ark.error", "data": {"error": f"max_steps ({self.max_steps}) reached", "category": "max_steps"}}

    def _format_tools_for_litellm(self, mcp_tools: list[Tool]) -> list[dict]:
        """Convert MCP tools to OpenAI function calling format."""
        tools = []
        for tool in mcp_tools:
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": f"mcp__ark-core__{tool.name}",
                        "description": tool.description or "",
                        "parameters": tool.input_schema,
                    },
                }
            )
        return tools

    def _format_tool_result(self, result) -> str:
        """Format MCP tool result as string, truncating if needed."""
        if hasattr(result, "content"):
            parts = []
            for item in result.content:
                if hasattr(item, "text"):
                    parts.append(item.text)
            text = "\n".join(parts)
        else:
            text = str(result)

        if len(text) > 10000:
            text = text[:10000] + "\n... (truncated)"

        return text
