"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

import json
from pathlib import Path
from typing import AsyncIterator

import litellm
from mcp.types import Tool

from ark_agent.confirmation import needs_confirmation, PendingAction
from ark_agent.skills import discover_skills, load_skill
from ark_core.config import Config
from ark_core.inprocess import connect_inprocess

from .external_mcp import ExternalMCPManager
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
        install_dir: Path | None = None,
        usage_tracker: UsageTracker | None = None,
        run_log: RunLog | None = None,
        external_mcp: ExternalMCPManager | None = None,
    ):
        self.usage_tracker = usage_tracker or UsageTracker(vault)
        self.run_log = run_log or RunLog(vault)
        self.config = config
        self.session_id = session_id
        self.vault = vault
        self.max_steps = max_steps
        self._step = 0

        # Discover skills from installation, vault, and user home
        if install_dir is None:
            # Default to package parent directory (assumes ark-v2/packages/ark-agent)
            install_dir = Path(__file__).parent.parent.parent.parent
        self.skills = discover_skills(install_dir, vault, Path.home())

        # Use shared external MCP manager if provided, otherwise create one
        self.external_mcp = external_mcp or ExternalMCPManager(vault)

        # Track pending actions awaiting confirmation
        self.pending_actions: dict[str, PendingAction] = {}
        # Store external tools list (will be populated per-turn)
        self.external_tools = []


    def _prepare_messages(self, messages: list[dict]) -> list[dict]:
        """Prepare messages by injecting system prompt with skill index.

        Args:
            messages: User-provided messages

        Returns:
            Messages with system prompt prepended
        """
        conversation = []

        # Add system prompt with skill index if skills exist
        if self.skills:
            skill_list = "\n".join([f"- {skill['name']}: {skill['description']}" for skill in self.skills])
            system_prompt = f"""Available Skills:

{skill_list}

To load the full content of a Skill, use the ark_load_skill tool with the skill name."""

            conversation.append({"role": "system", "content": system_prompt})

        # Add user messages
        conversation.extend(messages)

        return conversation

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
        conversation = self._prepare_messages(messages)

        # Connect to both inprocess and external MCP servers for this turn
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as stack:
            # Connect inprocess ark-core tools
            session = await stack.enter_async_context(connect_inprocess(self.vault))
            await session.initialize()
            inprocess_tools = await session.list_tools()

            # Connect external MCP servers
            await self.external_mcp.connect_servers_in_stack(stack)

            # Format all tools for LiteLLM
            tools = self._format_tools_for_litellm(inprocess_tools.tools, self.external_mcp.tools)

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

                    # Check if confirmation is needed
                    if needs_confirmation(tool_name, list(self.config.auto_approve)):
                        # Create pending action
                        pending = PendingAction(tool_name, arguments, tool_call["id"])
                        self.pending_actions[pending.action_id] = pending

                        # Emit pending action event
                        yield {
                            "type": "ark.pending_action",
                            "data": {
                                "action_id": pending.action_id,
                                "tool_name": tool_name,
                                "arguments": arguments,
                                "call_id": tool_call["id"],
                            },
                        }

                        # Wait for user decision
                        decision = await pending.wait_for_decision()

                        # Record the decision in run log
                        self.run_log.record_confirmation(turn_id, tool_name, decision)

                        # Clean up pending action
                        self.pending_actions.pop(pending.action_id, None)

                        if decision == "reject":
                            result_text = "User rejected this action"
                            success = False
                            self.run_log.record_tool_call(turn_id, tool_name, arguments, success)
                            yield {
                                "type": "ark.tool_result",
                                "data": {"tool": tool_name, "call_id": tool_call["id"], "result": result_text},
                            }
                            tool_results.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result_text})
                            continue

                        if decision == "expired":
                            result_text = "Confirmation expired"
                            success = False
                            self.run_log.record_tool_call(turn_id, tool_name, arguments, success)
                            yield {
                                "type": "ark.tool_result",
                                "data": {"tool": tool_name, "call_id": tool_call["id"], "result": result_text},
                            }
                            tool_results.append({"role": "tool", "tool_call_id": tool_call["id"], "content": result_text})
                            continue

                    # Execute the tool
                    success = True
                    # Handle local tool: ark_load_skill
                    if tool_name == "ark_load_skill":
                        try:
                            skill_name = arguments.get("name", "")
                            content = load_skill(skill_name, self.skills)
                            result_text = content
                        except Exception as e:
                            result_text = f"Error: {str(e)}"
                            success = False
                    else:
                        client = None
                        mcp_tool_name = tool_name.replace("mcp__ark-core__", "")
                        if not tool_name.startswith("mcp__ark-core__"):
                            # mcp__<server>__<tool> from an external server connected for this turn
                            _, _, rest = tool_name.partition("mcp__")
                            server_name, _, ext_tool = rest.partition("__")
                            entry = self.external_mcp.servers.get(server_name)
                            if entry:
                                client, mcp_tool_name = entry["client"], ext_tool
                        try:
                            result = await (client or session).call_tool(mcp_tool_name, arguments)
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

    def _format_tools_for_litellm(self, mcp_tools: list[Tool], external_tools: list[Tool] = None) -> list[dict]:
        """Convert MCP tools to OpenAI function calling format."""
        tools = []

        # Add ark_load_skill as a local tool
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "ark_load_skill",
                    "description": "Load the full content of a Skill by name",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "Name of the skill to load",
                            },
                        },
                        "required": ["name"],
                    },
                },
            }
        )

        # Add inprocess MCP tools with ark-core prefix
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

        # Add external MCP tools with their server name prefix
        if external_tools:
            # Tools are already stored in ExternalMCPManager - need to get them with server names
            for server_name, server_data in self.external_mcp.servers.items():
                for tool in server_data["tools"]:
                    tools.append(
                        {
                            "type": "function",
                            "function": {
                                "name": f"mcp__{server_name}__{tool.name}",
                                "description": tool.description or "",
                                "parameters": tool.input_schema,
                            },
                        }
                    )
                    # Also add to self.external_tools for test visibility
                    if {"type": "function", "function": {"name": f"mcp__{server_name}__{tool.name}", "description": tool.description or "", "parameters": tool.input_schema}} not in self.external_tools:
                        self.external_tools.append(
                            {
                                "type": "function",
                                "function": {
                                    "name": f"mcp__{server_name}__{tool.name}",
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


    def _call_local_tool(self, tool_name: str, arguments: dict) -> str:
        """Call a local tool (not MCP).

        Args:
            tool_name: Name of the local tool
            arguments: Tool arguments

        Returns:
            Tool result as string
        """
        if tool_name == "ark_load_skill":
            try:
                skill_name = arguments.get("name", "")
                return load_skill(skill_name, self.skills)
            except Exception as e:
                return f"Error: {str(e)}"
        else:
            return f"Error: Unknown local tool: {tool_name}"
