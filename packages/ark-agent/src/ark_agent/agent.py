"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

import json
from pathlib import Path
from typing import AsyncIterator

import litellm
from mcp.types import Tool

from ark_agent.skills import discover_skills, load_skill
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
        install_dir: Path | None = None,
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
        self.messages: list[dict] = []  # Conversation history for checkpoint

        # Discover skills from installation, vault, and user home
        if install_dir is None:
            # Default to package parent directory (assumes ark-v2/packages/ark-agent)
            install_dir = Path(__file__).parent.parent.parent.parent
        self.skills = discover_skills(install_dir, vault, Path.home())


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

    async def checkpoint(self) -> dict:
        """Save session checkpoint to thread.

        Returns:
            dict with keys:
                - status: "saved" | "pending" | "skipped"
                - reason: Optional explanation for skipped/pending
                - extract_result: Extraction result from Core (if status != "skipped")
        """
        # Check if there are user messages
        user_messages = [msg for msg in self.messages if msg.get("role") == "user"]
        if not user_messages:
            return {"status": "skipped", "reason": "no user messages"}

        # Check budget before LLM call
        budget_error = self._budget_error()
        if budget_error:
            return {"status": "skipped", "reason": "budget insufficient"}

        # Generate excerpt from user messages (no model, truncated if long)
        MAX_EXCERPT_LENGTH = 2000  # characters
        excerpt_parts = []
        for msg in user_messages:
            content = msg.get("content", "")
            excerpt_parts.append(content)

        full_excerpt = "\n\n".join(excerpt_parts)
        if len(full_excerpt) > MAX_EXCERPT_LENGTH:
            excerpt = full_excerpt[:MAX_EXCERPT_LENGTH] + "..."
        else:
            excerpt = full_excerpt

        # Call LLM once to generate state_patch
        system_prompt = """You are an assistant that summarizes conversation threads.
Given the conversation history, extract:
1. thread_id (if continuing an existing thread, otherwise null)
2. title (short summary of the topic)
3. state_patch (structured summary of the discussion state)

Respond with JSON only:
{
  "thread_id": "<id or null>",
  "title": "<concise title>",
  "state_patch": "<summary of what was discussed and decided>"
}"""

        try:
            response = await litellm.acompletion(
                model=self.config.chat_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": f"Conversation:\n{json.dumps(self.messages, indent=2)}"},
                ],
                stream=False,
                api_base=self.config.chat_api_base,
                api_key="dummy",
            )

            # Extract usage and record
            usage = response.get("usage")
            if usage:
                prompt_tokens = usage.get("prompt_tokens", 0)
                completion_tokens = usage.get("completion_tokens", 0)
                total_tokens = prompt_tokens + completion_tokens
                self.usage_tracker.add_tokens(self.session_id, total_tokens)

            # Parse state_patch from response
            content = response.choices[0].message.content
            if not content:
                return {"status": "skipped", "reason": "model error: empty response"}
            state_data = json.loads(content)
            thread_id = state_data.get("thread") or state_data.get("thread_id")
            title = state_data.get("title", "")
            state_patch = state_data.get("state_patch", "")

        except Exception as e:
            return {"status": "skipped", "reason": f"model error: {str(e)}"}

        # Call Core checkpoint via MCP
        try:
            async with connect_inprocess(self.vault) as session:
                await session.initialize()
                checkpoint_args = {
                    "state_patch": state_patch,
                    "excerpt": excerpt,
                }
                if thread_id:
                    checkpoint_args["thread"] = thread_id
                if title and not thread_id:  # Only set title for new threads
                    checkpoint_args["title"] = title

                result = await session.call_tool("checkpoint", checkpoint_args)

                # MCP tool results have content as JSON text
                if hasattr(result, 'content') and result.content and hasattr(result.content[0], 'text'):
                    result_text = result.content[0].text
                    if result_text.strip():
                        result_data = json.loads(result_text)
                    else:
                        result_data = {}
                else:
                    result_data = {}

                return {
                    "status": result_data.get("status", "saved"),
                    "extract_result": result_data.get("extract_result"),
                }

        except Exception as e:
            return {"status": "skipped", "reason": f"checkpoint error: {str(e)}"}

    async def run_turn(self, messages: list[dict]) -> AsyncIterator[dict]:
        """Execute one agent turn, recording it in the run log."""
        # Initialize or append conversation history
        if not self.messages:
            # First turn: initialize with all incoming messages
            self.messages = list(messages)
        else:
            # Subsequent turns: append only the last user message
            last_user_msg = None
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    last_user_msg = msg
                    break
            if last_user_msg:
                self.messages.append(last_user_msg)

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
                    self.messages.append(assistant_message)  # Track in history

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
                        # Strip mcp__ark-core__ prefix before calling MCP
                        mcp_tool_name = tool_name.replace("mcp__ark-core__", "")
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
                self.messages.extend(tool_results)  # Track in history
                yield {"type": "ark.snapshot", "data": {"step": self._step, "session_id": self.session_id}}

            yield {"type": "ark.error", "data": {"error": f"max_steps ({self.max_steps}) reached", "category": "max_steps"}}

    def _format_tools_for_litellm(self, mcp_tools: list[Tool]) -> list[dict]:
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

        # Add MCP tools with prefix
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
