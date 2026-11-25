"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

import asyncio
import json
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import AsyncIterator

import litellm
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import Tool

from ark_agent.confirmation import needs_confirmation, PendingAction
from ark_agent.skills import discover_skills, load_skill, toolsets_of
from ark_agent.standing import DEFAULT_STANDING_BUDGET, Standing, slash_skill
from ark_agent.system import (
    DEFAULT_PLANNING_CONVENTION,
    SystemPrompt,
    mounted_skills,
    skill_index,
    tool_group_summary,
)
from ark_agent.toolsets import ToolDisclosure, read_published
from ark_core import contract, history, session_store
from ark_core.config import Config
from ark_core.describe import describe_action
from ark_core.inprocess import connect_inprocess
from ark_core.server import ArkServer

from .external_mcp import ExternalMCPManager
from .run_log import RunLog
from .trace import TraceRecorder
from .usage import UsageTracker


REJECTED_TEXT = "用户拒绝执行"


def _parsed_arguments(raw: str) -> dict:
    """Tool-call arguments as a dict; a malformed argument string becomes {}."""
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _skills_root() -> Path:
    """The directory whose `skills/` subdirectory holds the built-in Skills.

    Walking up from this file finds the checkout during development (`main/skills`) and a bundled
    data directory in an installed package. A fixed number of `parent` hops used to land on
    `main/packages`, which has no `skills/`, so every built-in Skill was silently undiscovered and
    the agent improvised instead of following it.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "skills").is_dir():
            return parent
    return here.parent.parent.parent.parent


@dataclass
class TurnState:
    """Everything needed to continue a turn that paused for confirmation."""

    turn_id: str
    op_id: str
    summary: str
    conversation: list[dict]
    totals: dict
    step: int = 0
    queue: list[dict] = field(default_factory=list)  # tool calls not yet run, in order
    results: list[dict] = field(default_factory=list)  # tool messages for the calls already run
    decided: str | None = None  # user decision for queue[0], set when the pause is resolved
    paused: bool = False
    closed: bool = False
    trace: "TraceRecorder | None" = None  # full trajectory of this turn, if tracing is on
    trace_step: dict | None = None  # the step record the queued tool calls belong to
    last_step: dict = field(default_factory=dict)  # {step, duration_ms, usage} of the model call just made
    tools: list[dict] = field(default_factory=list)  # {tool, ok} of the calls this turn ran, for the session file
    # The trusted registry's `_meta` per tool name (only `mcp__ark-core__*`), so a queued call
    # is confirmed by what its publisher declared, not by a prefix in its name.
    contracts: dict[str, dict | None] = field(default_factory=dict)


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
        trace_mode: str | None = None,
        *,
        core_server: ArkServer,
    ):
        self.usage_tracker = usage_tracker or UsageTracker(vault)
        self.run_log = run_log or RunLog(vault)
        self.config = config
        self.core_server = core_server
        self.trace_mode = trace_mode or getattr(config, "trace_mode", "summary")
        self.session_id = session_id
        self.vault = vault
        self.max_steps = max_steps
        self.messages: list[dict] = []  # Conversation history for checkpoint
        self._current_user = ""  # the user message this turn answers, for the session file

        # Discover skills from installation, vault, and user home
        if install_dir is None:
            install_dir = _skills_root()
        self.skills = discover_skills(install_dir, vault, Path.home())

        # Use shared external MCP manager if provided, otherwise create one
        self.external_mcp = external_mcp or ExternalMCPManager(vault)

        # Track pending actions awaiting confirmation
        self.pending_actions: dict[str, PendingAction] = {}
        # Store external tools list (will be populated per-turn)
        self.external_tools = []

        # The system area, assembled from named sections so a part can be replaced, not appended.
        self.system = SystemPrompt()
        self.system.set("behavior", DEFAULT_PLANNING_CONVENTION)
        self.system.set("skills", skill_index(self.skills))
        # Skill bodies the server read itself (`/<skill>`): they stay in the system area for the session.
        self.mounted_skill_bodies: dict[str, str] = {}
        # Which tool groups this session has activated, and what the registry published. Built per
        # stretch of the turn, because the published surface can change with the enabled plugins.
        # `requested_groups` outlives the turn: a Skill body stays in the system area, so the groups
        # it needs must stay mounted, or its instructions become impossible to carry out next turn.
        # It records the *request* (a slash Skill is mounted before the tools are even listed), and
        # the request is resolved against the published groups in `_register_published`.
        self.disclosure = ToolDisclosure(self._disclosure_threshold())
        self.requested_groups: list[str] = []
        # What the first `resume` returned, and the thread rev the next save must hand back.
        self.standing: Standing | None = None
        self.active_thread: str | None = None
        self.active_thread_rev: str | None = None
        self._standing_dirty = False

    def _disclosure_threshold(self) -> int | None:
        """`[agent] tool_disclosure_threshold`: above this many tools, only `core` mounts."""
        return getattr(self.config, "agent_tool_disclosure_threshold", None)

    def _standing_budget(self) -> int:
        """The standing-layer budget in estimated tokens (`[agent] standing_budget`)."""
        return int(getattr(self.config, "agent_standing_budget", None) or DEFAULT_STANDING_BUDGET)

    async def _load_standing(self, state: TurnState, session) -> None:
        """Assemble the standing layer through the in-process `resume`, before the first model request.

        This is what removes the model's first-round `resume` round trip: the layer is already in
        the system area when the first request goes out. A failure is not fatal — the layer is
        context, and a turn must still answer without it.
        """
        await self._refresh_standing(session, state=state, first=True)

    async def _refresh_standing(self, session, *, state: TurnState | None = None, first: bool = False) -> None:
        """Re-read the standing layer, keeping the thread this session bound itself to.

        Called before every model request of a turn, so a `checkpoint` or an `undo` (inside the
        turn or between turns) is reflected instead of leaving a stale `rev` in the system area.
        """
        budget = self._standing_budget()
        arguments: dict = {"budget": budget}
        if self.active_thread:
            arguments["thread"] = self.active_thread
        try:
            data = await self._call_core_tool(session, "resume", arguments, meta={})
        except Exception as e:  # best-effort layer; never a reason to fail a turn
            if "thread" not in arguments:  # no thread bound yet: nothing to fall back to
                if first:
                    self.system.set("standing", f"## 常驻层\n\n预装配失败，需要时手动调 resume：{e}")
                return
            try:  # the bound thread is gone (an undo can remove the file): list what is active
                data = await self._call_core_tool(session, "resume", {"budget": budget}, meta={})
            except Exception as again:
                if first:
                    self.system.set("standing", f"## 常驻层\n\n预装配失败，需要时手动调 resume：{again}")
                return
        standing = Standing.from_resume(data)
        self.standing = standing
        self.active_thread, self.active_thread_rev = standing.thread, standing.rev
        self.system.set("standing", standing.render())
        self._standing_dirty = False
        if first and state is not None:
            # The trace opened in `run_turn` predates this layer; re-record so the evidence of
            # "what the model actually saw" includes the system area it was given.
            self._sync_system_message(state.conversation)
            if state.trace is not None:
                state.trace.begin(
                    messages=state.conversation,
                    model_name=self.config.chat_model or "",
                    max_steps=self.max_steps,
                )

    def _mount_slash_skill(self, text: str) -> None:
        """Mount the body of `/<skill_name>` into the system area before the first model request."""
        found = slash_skill(text, self.skills)
        if found is None:
            return
        name, body = found
        self._mount_skill(name, body)

    def _activate(self, groups: list[str]) -> tuple[list[str], list[str]]:
        """Mount `groups` for this session and remember the request, so a later turn mounts them too.

        The request is recorded even when the group is not published (yet): a slash Skill is mounted
        before the tools are listed, and its declared groups can only be resolved afterwards.
        """
        self.requested_groups += [group for group in groups if group not in self.requested_groups]
        activated, unknown = self.disclosure.activate(groups)
        self._refresh_tool_groups()
        return activated, unknown

    def _mount_skill(self, name: str, body: str) -> tuple[list[str], list[str]]:
        """Keep a Skill body in the system area and activate the groups it declares.

        Idempotent by design: a Skill loaded twice (a slash line, then `ark_load_skill`, or a
        reload after a resume) is stored once, so the same body never enters the prompt twice.
        Returns the groups this call activated, and any it named that nobody publishes.
        """
        if name not in self.mounted_skill_bodies:
            self.mounted_skill_bodies[name] = body
        self.system.set("active_skills", mounted_skills(self.mounted_skill_bodies))
        return self._activate(toolsets_of(name, self.skills))

    def _run_load_skill(self, arguments: dict) -> tuple[str, bool]:
        """Load a Skill body into the system area; the tool message is only a short receipt.

        The body does not go into the tool message: it lives in the session's `active_skills`
        section, where a second load cannot duplicate it and history folding cannot remove it.
        """
        name = arguments.get("name", "")
        try:
            body = load_skill(name, self.skills)
        except Exception as e:
            return f"Error: {str(e)}", False
        activated, unknown = self._mount_skill(name, body)
        return self._skill_receipt(name, activated, unknown), True

    def _run_enable_toolset(self, arguments: dict) -> tuple[str, bool]:
        """Mount one or more published groups for the rest of the turn."""
        groups = arguments.get("groups") or []
        if isinstance(groups, str):  # a model that sends one name where a list was asked for
            groups = [groups]
        if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
            return "Error: groups must be a list of group names", False
        activated, unknown = self._activate([group.strip() for group in groups if group.strip()])
        if not activated and unknown:
            return (
                f"没有这些工具组：{', '.join(unknown)}。"
                f"可用的组是：{', '.join(self.disclosure.groups())}。",
                False,
            )
        return self._activation_receipt(activated, unknown), True

    def _skill_receipt(self, name: str, activated: list[str], unknown: list[str]) -> str:
        """The tool message a Skill load leaves behind: names what changed, not the whole body."""
        receipt = f"已装载 Skill /{name}（正文已写入系统区，不必再加载）。"
        if activated:
            receipt += f"已同步激活工具组：{', '.join(activated)}。"
        if unknown:
            receipt += f"未发布的工具组（跳过）：{', '.join(unknown)}。"
        return receipt

    def _activation_receipt(self, activated: list[str], unknown: list[str]) -> str:
        """What `ark_enable_toolset` tells the model: the groups are mounted from the next step."""
        counts = ", ".join(
            f"{group}（{len(self.disclosure.tools_in(group))} 个工具）" for group in activated
        )
        receipt = f"已激活工具组：{counts}。这些工具从下一步起可调用。"
        if unknown:
            receipt += f" 未发布的组（跳过）：{', '.join(unknown)}。"
        return receipt

    def _refresh_tool_groups(self) -> None:
        """Re-render the `tool_groups` section from what is currently mounted."""
        self.system.set("tool_groups", tool_group_summary(self.disclosure.summary_rows()))

    async def _call_core_tool(self, session, tool_name: str, arguments: dict, *, meta: dict) -> dict:
        """Call an ark-core tool and return its JSON body; raises on an error result."""
        result = await session.call_tool(tool_name, arguments, meta=meta)
        text = result.content[0].text if getattr(result, "content", None) else ""
        if getattr(result, "isError", False):
            raise RuntimeError(text)
        return json.loads(text) if text.strip() else {}

    def _note_thread_rev(self, tool_name: str, arguments: dict, result_text: str, success: bool) -> None:
        """Keep the cached thread `rev` current after a save inside the turn.

        `checkpoint` answers the new `rev`, so it replaces the cached one directly. An `undo`
        rewrites the thread file (or removes it), so the cached `rev` is only known to be stale:
        drop it and let the next step's `resume` hand back the current one. Ticket 03 owns the
        `checkpoint` contract itself; this only tracks the `rev` it reports.
        """
        if not success:
            return
        if tool_name.endswith("__checkpoint") and arguments.get("thread"):
            try:
                data = json.loads(result_text)
            except json.JSONDecodeError:
                return
            self._standing_dirty = True
            if data.get("status") == "saved" and data.get("rev"):
                self.active_thread = arguments["thread"]
                self.active_thread_rev = data["rev"]
        elif tool_name.endswith("__undo"):
            self._standing_dirty = True
            self.active_thread_rev = None


    def _prepare_messages(self, messages: list[dict]) -> list[dict]:
        """Prepare messages by injecting the system area (standing layer, Skill index, mounted Skills).

        Args:
            messages: User-provided messages

        Returns:
            Messages with system prompt prepended
        """
        conversation = []
        system_prompt = self.system.render()
        if system_prompt:
            conversation.append({"role": "system", "content": system_prompt})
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
                api_key=None,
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
            async with connect_inprocess(self.core_server) as session:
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
        """Execute one agent turn, recording it in the run log. The stream ends early at ark.pending_action."""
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
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        self._current_user = last_user
        self._mount_slash_skill(last_user)
        summary = (last_user.strip().split("\n")[0][:72]) or "agent turn"
        state = TurnState(
            turn_id=turn_id,
            op_id=str(uuid.uuid4()),
            summary=summary,
            # Built from the session's own history, not from the request: a hydrated
            # session (restart, idle timeout) has turns the client never sent again.
            conversation=self._prepare_messages(self.messages),
            totals={"input": 0, "output": 0, "error": None},
        )
        trace = TraceRecorder(self.vault, turn_id, self.session_id, mode=self.trace_mode)
        if trace.enabled:
            state.trace = trace
            trace.begin(
                messages=state.conversation,
                model_name=self.config.chat_model or "",
                max_steps=self.max_steps,
            )
        async for event in self._drive(state):
            yield event

    async def resume(self, pending: PendingAction) -> AsyncIterator[dict]:
        """Continue the turn paused at `pending` (already claimed with a decision)."""
        async for event in self._drive(pending.state):
            yield event

    def claim_action(self, action_id: str, decision: str) -> tuple[PendingAction | None, str | None]:
        """Take a user decision for a pending action: (pending, None) or (None, reason for the 409)."""
        pending = self.pending_actions.get(action_id)
        if pending is None:
            return None, "unknown action"
        reason = pending.claim(decision)
        if reason:
            return None, reason
        pending.state.decided = decision
        self.run_log.record_confirmation(pending.state.turn_id, pending.tool_name, decision)
        if pending.state.trace is not None:
            pending.state.trace.confirmation(tool=pending.tool_name, decision=decision)
        return pending, None

    def watch_expiry(self, pending: PendingAction) -> None:
        """Expire `pending` when its lifetime runs out."""
        delay = max(0.0, (pending.expires_at - datetime.now()).total_seconds())
        pending.timer = asyncio.get_running_loop().call_later(delay, self._expire, pending)

    def _expire(self, pending: PendingAction) -> None:
        """Nobody decided in time: log it and commit the writes made so far in the turn."""
        if pending.status != "pending":
            return
        pending.status = "expired"
        self.run_log.record_confirmation(pending.state.turn_id, pending.tool_name, "expired")
        if pending.state.trace is not None:
            pending.state.trace.confirmation(tool=pending.tool_name, decision="expired")
        self._close(pending.state)

    def _close(self, state: TurnState) -> dict | None:
        """End the turn once: commit its operation as one snapshot and log it. Returns the commit, if any."""
        if state.closed:
            return None
        state.closed = True
        commit = None
        try:
            result = history.finish_operation(self.vault, state.op_id, state.summary)
            if result["commit"]:
                commit = result
        except ToolError:
            pass  # the turn made no writes, so no operation was ever opened
        self.run_log.end_turn(state.turn_id, state.totals["input"], state.totals["output"], state.totals["error"])
        if state.trace is not None:
            state.trace.outcome(
                {
                    "commit": commit["commit"] if commit else None,
                    "files": commit["files"] if commit else 0,
                    "op_id": state.op_id,
                }
            )
            state.trace.end(error=state.totals["error"])
        self._save_session(state, commit)
        return commit

    def _save_session(self, state: TurnState, commit: dict | None) -> None:
        """Append this turn to the session file, so the conversation survives a restart.

        Best-effort: a vault that cannot be written must not fail the turn that just answered.
        """
        turn = {
            "turn_id": state.turn_id,
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "user": self._current_user,
            "assistant": self._last_assistant_text(),
            "tools": state.tools,
            "commit": commit["commit"] if commit else None,
            "files": commit["files"] if commit else 0,
            "usage": {"input": state.totals["input"], "output": state.totals["output"]},
            "error": state.totals["error"],
        }
        try:
            session_store.append_turn(self.vault, self.session_id, turn)
        except (OSError, ValueError):
            pass

    def _last_assistant_text(self) -> str:
        for message in reversed(self.messages):
            if message.get("role") == "assistant" and message.get("content"):
                return str(message["content"])
        return ""

    def resume_from(self, record: dict) -> None:
        """Hydrate this agent from a stored session, so an old conversation can be continued.

        The spend comes along too: a restored session that started counting at zero would hand out
        the whole budget again.
        """
        self.messages = session_store.flatten(record)
        totals = record.get("totals") or {}
        spent = int(totals.get("input") or 0) + int(totals.get("output") or 0)
        if spent > 0:
            self.usage_tracker.add_tokens(self.session_id, spent)

    async def _drive(self, state: TurnState) -> AsyncIterator[dict]:
        """Run (or resume) a turn until it ends or pauses for confirmation."""
        state.paused = False
        try:
            async for event in self._run_steps(state):
                if event["type"] == "ark.error":
                    data = event["data"]
                    state.totals["error"] = data.get("message") or data.get("error")
                yield event
            if not state.paused:
                commit = self._close(state)
                if commit:
                    yield {
                        "type": "ark.snapshot",
                        "data": {
                            "commit": commit["commit"],
                            "files": commit["files"],
                            "totals": {
                                "input": state.totals["input"],
                                "output": state.totals["output"],
                            },
                        },
                    }
        finally:
            if not state.paused:
                self._close(state)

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

    async def _run_steps(self, state: TurnState) -> AsyncIterator[dict]:
        conversation = state.conversation

        # Connect to both inprocess and external MCP servers for this stretch of the turn
        async with AsyncExitStack() as stack:
            # Connect inprocess ark-core tools
            session = await stack.enter_async_context(connect_inprocess(self.core_server))
            await session.initialize()
            inprocess_tools = await session.list_tools()

            # The trusted registry's declaration for every tool it publishes, keyed by the name
            # the model sees. Anything absent from here was declared by an external server, so
            # it is never trusted: see `ark_agent.confirmation`.
            state.contracts = {
                f"mcp__ark-core__{tool.name}": tool.meta for tool in inprocess_tools.tools
            }

            # Connect external MCP servers
            await self.external_mcp.connect_servers_in_stack(stack)

            self._register_published(inprocess_tools.tools)
            # A link or a video id in the first message pre-mounts the group that can open it, so
            # the common "here is a URL" turn does not spend a step asking for the group first.
            self._premount_from_signals()

            # The standing layer is assembled server-side before the first model request, and
            # refreshed before each step so a checkpoint/undo inside the turn cannot leave a rev behind.
            await self._load_standing(state, session)

            while True:
                if state.queue:
                    async for event in self._run_queue(state, session):
                        yield event
                    if state.paused:
                        return
                    conversation.extend(state.results)
                    state.results = []
                    yield {
                        "type": "ark.snapshot",
                        "data": {"session_id": self.session_id, **state.last_step},
                    }

                if state.step >= self.max_steps:
                    break

                budget_error = self._budget_error()
                if budget_error:
                    yield budget_error
                    return

                if self._standing_dirty:
                    await self._refresh_standing(session)
                self._sync_system_message(conversation)
                # Rebuilt every step: `ark_enable_toolset` (or a Skill just loaded) changes the
                # mounted set, and the next request must carry the schemas that now apply.
                tools = self._format_tools_for_litellm(inprocess_tools.tools, self.external_mcp.tools)

                state.step += 1
                call_started = perf_counter()

                try:
                    response = await litellm.acompletion(
                        model=self.config.chat_model,
                        messages=conversation,
                        tools=tools,
                        stream=True,
                        api_base=self.config.chat_api_base,
                        api_key=None,
                        stream_options={"include_usage": True},
                    )

                    assistant_message = {"role": "assistant", "content": ""}
                    tool_calls = []
                    reasoning = ""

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

                        thought = getattr(delta, "reasoning_content", None)
                        if thought:
                            reasoning += thought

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

                    prompt = (step_usage.prompt_tokens or 0) if step_usage else 0
                    completion = (step_usage.completion_tokens or 0) if step_usage else 0
                    step_duration = int((perf_counter() - call_started) * 1000)
                    if step_usage:
                        state.totals["input"] += prompt
                        state.totals["output"] += completion
                        self.usage_tracker.add_tokens(self.session_id, prompt + completion)

                    # The panel shows "4 步 · 5.2s · 23.3k/426" while the turn is still running, so the
                    # numbers have to travel with the step, not only in the closing snapshot.
                    state.last_step = {
                        "step": state.step,
                        "duration_ms": step_duration,
                        "usage": {"prompt": prompt, "completion": completion},
                    }

                    if state.trace is not None:
                        state.trace_step = state.trace.model_call(
                            round=state.step,
                            duration_ms=step_duration,
                            prompt_tokens=prompt,
                            completion_tokens=completion,
                            text=assistant_message["content"],
                            reasoning=reasoning,
                            tool_calls=[
                                {
                                    "id": call["id"] or "",
                                    "name": call["function"]["name"],
                                    "arguments": _parsed_arguments(call["function"]["arguments"]),
                                }
                                for call in tool_calls
                            ],
                        )

                    if tool_calls:
                        assistant_message["tool_calls"] = tool_calls

                    conversation.append(assistant_message)
                    self.messages.append(assistant_message)  # Track in history

                except Exception as e:
                    yield {"type": "ark.error", "data": {"error": f"model error: {str(e)}", "category": "model"}}
                    return

                if not tool_calls:
                    # Final snapshot of a turn that ends here: the step that just answered, plus the
                    # whole turn's spend, so the panel can label the trace without waiting for ark.snapshot
                    # from _drive (which carries the commit).
                    yield {
                        "type": "ark.snapshot",
                        "data": {
                            "session_id": self.session_id,
                            **state.last_step,
                            "totals": {
                                "input": state.totals["input"],
                                "output": state.totals["output"],
                            },
                        },
                    }
                    return

                # Copy: _run_queue pops drained calls off the queue, and `tool_calls` is already
                # the same list object stored on assistant_message["tool_calls"]. Sharing it made
                # the queued run empty the message too, so the next model call saw
                # `tool_calls: []` and the provider rejected it.
                state.queue = list(tool_calls)

            yield {"type": "ark.error", "data": {"error": f"max_steps ({self.max_steps}) reached", "category": "max_steps"}}

    def _register_published(self, inprocess_tools: list[Tool]) -> None:
        """Tell the disclosure which groups the trusted registry and the external servers published.

        Core's own tools carry their authoritative `(side_effect, group)` in `_meta.ark`. An
        external `mcp.json` server declares its own, which is never trusted: those tools are
        `external_write` under `mcp:<server>` (`ark_agent.toolsets.read_published`).

        Whatever was already requested this session is re-applied here: a slash Skill is mounted
        before the tools are listed, and a group activated in an earlier turn must still be mounted
        in this one, or the Skill body in the system area would reference tools that are not offered.
        """
        self.disclosure = ToolDisclosure(self._disclosure_threshold())
        self.disclosure.register(read_published(inprocess_tools, prefix="mcp__ark-core__"))
        for server_name in self.external_mcp.servers:
            self.disclosure.register(
                read_published(
                    self.external_mcp.servers[server_name]["tools"],
                    prefix=f"mcp__{server_name}__",
                    external=True,
                )
            )
        self.disclosure.activate(self.requested_groups)

    def _premount_from_signals(self) -> None:
        """Mount the groups this turn's own message points at, then re-render the summary.

        Runs once the published surface is known: the groups are named by the registry, never by a
        list kept here, so a signal can only mount a group that really exists this turn. Every turn
        gets the same treatment — a link pasted into the second message deserves the same head start
        as one pasted into the first.
        """
        self.disclosure.activate_for(self._current_user)
        self.requested_groups = list(dict.fromkeys([
            *self.requested_groups,
            *(group for group in self.disclosure.mounted_groups() if group != contract.CORE),
        ]))
        self._refresh_tool_groups()

    def _sync_system_message(self, conversation: list[dict]) -> None:
        """Re-render the leading system message from the current sections.

        A Skill mounted mid-turn (or a refreshed standing layer) changes what the model must see
        from the next step on; mutating the one system message keeps a single copy of it.
        """
        rendered = self.system.render()
        if not rendered:
            return
        if conversation and conversation[0].get("role") == "system":
            conversation[0]["content"] = rendered
        else:
            conversation.insert(0, {"role": "system", "content": rendered})

    async def _run_queue(self, state: TurnState, session) -> AsyncIterator[dict]:
        """Run the queued tool calls in order; stop (paused) at the first one needing confirmation."""
        while state.queue:
            tool_call = state.queue[0]
            tool_name = tool_call["function"]["name"]
            try:
                arguments = json.loads(tool_call["function"]["arguments"])
            except json.JSONDecodeError:
                arguments = {}

            decision, state.decided = state.decided, None
            if decision is None:
                yield {"type": "ark.tool_call", "data": {"tool": tool_name, "arguments": arguments, "call_id": tool_call["id"]}}

                if needs_confirmation(
                    tool_name, list(self.config.auto_approve), state.contracts.get(tool_name)
                ):
                    pending = PendingAction(tool_name, arguments, tool_call["id"], state)
                    self.pending_actions[pending.action_id] = pending
                    self.watch_expiry(pending)
                    state.paused = True
                    yield {
                        "type": "ark.pending_action",
                        "data": {
                            "action_id": pending.action_id,
                            "tool": tool_name,
                            "arguments": arguments,
                            # The card leads with this sentence; the raw arguments stay folded.
                            "summary": describe_action(tool_name, arguments),
                        },
                    }
                    return

            state.queue.pop(0)
            call_started = perf_counter()
            if decision == "reject":
                result_text, success = REJECTED_TEXT, False
            else:
                result_text, success = await self._execute_tool(state, session, tool_name, arguments)
            self._note_thread_rev(tool_name, arguments, result_text, success)
            tool_duration = int((perf_counter() - call_started) * 1000)
            self.run_log.record_tool_call(state.turn_id, tool_name, arguments, success)
            state.tools.append({"tool": tool_name, "ok": success})
            if state.trace is not None:
                state.trace.tool_result(
                    state.trace_step,
                    call_id=tool_call["id"],
                    tool=tool_name,
                    arguments=arguments,
                    result=result_text,
                    success=success,
                    duration_ms=tool_duration,
                )

            yield {
                "type": "ark.tool_result",
                "data": {
                    "tool": tool_name,
                    "call_id": tool_call["id"],
                    "result": result_text,
                    "duration_ms": tool_duration,
                },
            }

            tool_result = {"role": "tool", "tool_call_id": tool_call["id"], "content": result_text}
            state.results.append(tool_result)
            self.messages.append(tool_result)  # Track in history for checkpoint

    async def _execute_tool(self, state: TurnState, session, tool_name: str, arguments: dict) -> tuple[str, bool]:
        """Run one tool call; returns (result text, success)."""
        # Handle local tools: the two meta tools this process publishes itself
        if tool_name == "ark_load_skill":
            return self._run_load_skill(arguments)
        if tool_name == "ark_enable_toolset":
            return self._run_enable_toolset(arguments)

        # Checked again here, not only when the schemas were built: a model can call a tool it was
        # not just offered (a stale plan, a name from a Skill body, an earlier step's tool list).
        if not self.disclosure.available(tool_name):
            return self.disclosure.missing_message(tool_name), False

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
            if client:
                result = await client.call_tool(mcp_tool_name, arguments)
            else:
                # ark-core writes of one turn share an operation, committed as one snapshot;
                # the session rides along so plugin model calls count into this session's budget
                result = await session.call_tool(
                    mcp_tool_name, arguments, meta={"ark/operation": state.op_id, "ark/session": self.session_id}
                )
            return self._format_tool_result(result), not getattr(result, "isError", False)
        except Exception as e:
            return f"Error: {str(e)}", False


    def _format_tools_for_litellm(self, mcp_tools: list[Tool], external_tools: list[Tool] = None) -> list[dict]:
        """Convert the tools this step may offer to OpenAI function-calling format.

        When the published surface is over the disclosure threshold, only the mounted groups are
        sent: `core` plus whatever has been activated. The two local meta tools always travel, since
        they are the model's only way to load a Skill body or ask for another group.
        """
        tools = []
        visible = self.disclosure.visible()

        # Add ark_load_skill as a local tool
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "ark_load_skill",
                    "description": (
                        "Load the full body of a Skill by name. Call this before acting on a request "
                        "the Skill applies to; the index in the system prompt only says when a Skill "
                        "is relevant, never how to carry it out."
                    ),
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

        # The other half of progressive disclosure: the model's way to ask for a hidden group.
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "ark_enable_toolset",
                    "description": (
                        "Mount the tools of one or more tool groups listed in the system prompt's "
                        "summary. Use it when the task needs a capability the current tool list does "
                        "not offer; the group's tools appear from your next step on."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "groups": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Group names exactly as the system prompt lists them",
                            },
                        },
                        "required": ["groups"],
                    },
                },
            }
        )

        # Add inprocess MCP tools with ark-core prefix
        for tool in mcp_tools:
            name = f"mcp__ark-core__{tool.name}"
            if visible is not None and name not in visible:
                continue
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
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
                    name = f"mcp__{server_name}__{tool.name}"
                    if visible is not None and name not in visible:
                        continue
                    tools.append(
                        {
                            "type": "function",
                            "function": {
                                "name": name,
                                "description": tool.description or "",
                                "parameters": tool.input_schema,
                            },
                        }
                    )
                    # Also add to self.external_tools for test visibility
                    if {"type": "function", "function": {"name": name, "description": tool.description or "", "parameters": tool.input_schema}} not in self.external_tools:
                        self.external_tools.append(
                            {
                                "type": "function",
                                "function": {
                                    "name": name,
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
