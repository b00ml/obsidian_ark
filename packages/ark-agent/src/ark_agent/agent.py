"""Agent loop: runs LLM turns with tool calls via in-process MCP."""

import asyncio
import json
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any, AsyncIterator, Callable

import litellm
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import Tool

from ark_agent.checkpoint import (
    OrganiseError,
    Organised,
    OrganiseSkipped,
    excerpt_of,
    organising_prompt,
    organising_target,
    parse_organised,
    parse_receipt,
    tidy_input,
    written_paths,
)
from ark_agent import compaction
from ark_agent import annotations_tools
from ark_agent.confirmation import (
    LOCAL_TOOLS,
    needs_confirmation,
    PendingAction,
    side_effect_of,
)
from ark_agent.failover import StepExhausted, StepFailover, candidates_for
from ark_agent.guard import DEFAULT_EMPTY_SEARCH_THRESHOLD, LoopGuard, reuse_message
from ark_agent.history_repair import repair as repair_history
from ark_agent.plan import MAX_STEPS, STATUS_VALUES, PlanError, normalize_steps
from ark_agent.plan import render as render_working_plan
from ark_agent.projection import (
    DEFAULT_FOLD_CHAR_THRESHOLD,
    DEFAULT_KEEP_RECENT_STEPS,
    DEFAULT_MAX_TOOL_RESULT_CHARS,
    Origins,
    Policy,
    envelope,
    fold,
    sanitize_workbench,
)
from ark_agent.references import REFERENCE_TOOLS, extract_references, reference_tool_of
from ark_agent.routing import RouteDecision, resolve_tier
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
from ark_core.extract import call_metered
from ark_core.context import estimate_tokens
from ark_core.inprocess import connect_inprocess
from ark_core.server import ArkServer

from .external_mcp import ExternalMCPManager
from .run_log import RunLog
from ark_agent.trace import DEFAULT_KEEP_LAST as DEFAULT_TRACE_KEEP_LAST
from ark_agent.trace import TraceRecorder
from .usage import UsageTracker


REJECTED_TEXT = "用户拒绝执行"
# The host name every agent save carries: it is what `updated_by` and the commit source record.
HOST = "ark-agent"


def reject_receipt(reason: str | None) -> str:
    """The tool receipt a rejected call leaves behind.

    With the user's note, the receipt carries the note itself and what the model may do about it
    (fix the arguments and resubmit, or stop); without one it is the bare refusal the loop has
    always sent. The note is the user's words, passed through verbatim - the loop adds no
    interpretation of what the user meant.
    """
    if not reason:
        return REJECTED_TEXT
    return (
        f"{REJECTED_TEXT}。用户给出了拒绝理由：{reason}\n"
        "请根据该理由修正参数后重新提交；若理由表明此事不应继续，请直接向用户说明并停止。"
    )


def approval_note(reason: str) -> str:
    """The suffix appended to an approved call's receipt when the user attached a note."""
    return f"\n\n[用户批准附言]：{reason}"


class _LocalRef:
    """One of this process's own tools, shaped like an MCP `Tool` so `read_published` reads it.

    `read_published` takes `name`/`input_schema`/`meta` off whatever it is handed, and Core's
    `Tool` is that shape. Declaring the three members here keeps the local publisher on exactly
    the same code path as every other registry — no second interpretation of `_meta.ark`.
    """

    __slots__ = ("name", "description", "input_schema", "meta")

    def __init__(self, published: dict) -> None:
        self.name = published["name"]
        self.description = published["description"]
        self.input_schema = published["input_schema"]
        self.meta = published["meta"]


def _local_refs(published: list[dict]) -> list[Any]:
    """This process's own published tools as `read_published` inputs (see `_LocalRef`)."""
    return [_LocalRef(item) for item in published]


def pending_groups_of(workbench: dict | None) -> list[str]:
    """Groups a workbench focus says are worth mounting before the first model request.

    Today one fact: an open-note count above zero means there are review remarks waiting on the
    note in front, so the turn is a revision and its toolset must be there from step 1. The count
    is checked for `> 0` rather than "present": a note with no remarks is the ordinary turn this
    toolset must cost nothing on. Any other group may declare its own signal here later.
    """
    if not isinstance(workbench, dict):
        return []
    note = workbench.get("active_note")
    if not isinstance(note, dict):
        return []
    count = note.get("open_annotations_count")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        return [annotations_tools.GROUP]
    return []


# How a tool call ended. "ok" and "failed" are proved; "not_run" means no call was made at all;
# "indeterminate" means the call was made and nobody knows whether it took effect.
OK = "ok"
FAILED = "failed"
NOT_RUN = "not_run"
INDETERMINATE = "indeterminate"


def _is_error(result) -> bool:
    """Whether a tool result reports a failure.

    The client-side result type exposes `is_error`; the alias spelling is read too so a
    differently-versioned client cannot make every failure look like a success.
    """
    return bool(getattr(result, "is_error", None) or getattr(result, "isError", False))


@dataclass
class ToolOutcome:
    """One tool call's result text and whether it is known to have happened.

    `meta` is the `_meta` the tool published alongside its text (Core's `read` puts its line
    navigation there), which the projection renders for the model. `event` is an `ark.*` event
    the call also produced and the panel should see before the receipt (`ark_plan` rewrites the
    working plan); a call that touches no panel state leaves it None.
    """

    text: str
    state: str = OK
    meta: dict | None = None
    event: dict | None = None

    @property
    def success(self) -> bool:
        return self.state == OK



def _parsed_arguments(raw: str) -> dict:
    """Tool-call arguments as a dict; a malformed argument string becomes {}."""
    try:
        parsed = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


#: Measured on a real vault's traces (42 turns, 74 tool calls): p50 21ms, p90 173ms, max 3.8s.
#: 120s therefore sits two orders of magnitude above the slowest observed call, which is what a
#: timeout for *unknown outcomes* should be: it must not fire on a merely slow tool, because the
#: cost of firing is a call whose effect nobody knows.
DEFAULT_TOOL_TIMEOUT_SECONDS = 120.0
#: How many model calls one turn may make (`[agent] max_steps`) when the caller names no limit.
#: Same vault: p50 2 steps, p90 5, max 8 - and the longest turn was a full read/patch/verify
#: cycle. 20 leaves room for a task several times larger than anything observed without letting a
#: runaway loop spend a whole budget before the graceful stop.
DEFAULT_MAX_STEPS = 20


def tool_timeout_seconds(config: Config) -> float:
    """How long one tool call may take (`[agent] tool_timeout_seconds`).

    Not a failure threshold for the calling code: exceeding it means the call's outcome is
    unknown, which is a different thing from an error the tool reported itself.
    """
    configured = getattr(config, "agent_tool_timeout_seconds", None)
    return float(configured) if configured else DEFAULT_TOOL_TIMEOUT_SECONDS


def _vault_write_unknown(tool: str, arguments: dict, written: list[str]) -> str:
    """What the model is told when a vault write may or may not have happened."""
    lines = [f"工具 {tool} 调用超时，结果未知：这次写入可能已经发生，也可能没有，不得自动重放。"]
    located = sorted({*written, *([str(arguments["path"])] if isinstance(arguments.get("path"), str) else [])})
    if located:
        lines.append("本次操作已记录到写入路径：" + "、".join(located) + "。")
    else:
        lines.append("本次操作没有记录到任何已写入路径，但这不是没有写入的证据。")
    lines.append(
        "请先调用 read 或查看快照核实这些文件的真实内容，再决定下一步。"
        "已记录到路径只证明观测到这些路径被写过，不证明整项操作已完整完成，"
        "也不证明取消后在途工作已停止。"
    )
    return "\n".join(lines)


def _external_write_unknown(tool: str) -> str:
    """What the user is told when an outside write may or may not have happened."""
    return (
        f"外部写工具 {tool} 调用超时，结果未知：该动作可能已在目标系统生效，也可能没有。"
        "本轮已立即停止，不会自动重发。请到目标系统人工核实实际结果，再决定是否重新发起。"
    )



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
    decision_reason: str | None = None  # the note the user attached to that decision, if any
    # User interjections waiting to join the conversation, oldest first. Drained after the
    # current tool batch settles and before the next model request; see `_drain_steer`.
    steer_queue: list[str] = field(default_factory=list)
    paused: bool = False
    closed: bool = False
    trace: "TraceRecorder | None" = None  # full trajectory of this turn, if tracing is on
    trace_step: dict | None = None  # the step record the queued tool calls belong to
    last_step: dict = field(default_factory=dict)  # {step, duration_ms, usage} of the model call just made
    tools: list[dict] = field(default_factory=list)  # {tool, ok} of the calls this turn ran, for the session file
    # Why the turn ended: `completed`, `cancelled`, `error` or `tool_indeterminate`. Recorded in
    # both the session file and the trace, so a reconnecting client can tell what it missed.
    stop_reason: str = "completed"
    # Tools whose call may or may not have taken effect, in call order. Not a stop reason by
    # itself: a repeatable read leaves nothing behind, and a vault write whose result is unknown
    # lets the turn go on. Recorded so the evidence shows the doubt even on a finished turn.
    indeterminate: list[str] = field(default_factory=list)
    # Set when an outside write may or may not have happened: the turn stops before any further
    # model or tool call, and nothing is retried.
    halted: bool = False
    # The snapshot this turn's writes were committed as, once it is closed; 0 files means none.
    commit: dict | None = None
    # The trusted registry's `_meta` per tool name (only `mcp__ark-core__*`), so a queued call
    # is confirmed by what its publisher declared, not by a prefix in its name.
    contracts: dict[str, dict | None] = field(default_factory=dict)
    # What the last projection replaced, by call id. A receipt the model no longer holds is
    # evidence the model does not have, so a repeat read of it must be allowed to run again.
    folded: set[str] = field(default_factory=set)
    # The request's workbench focus, kept on the turn only. It rides every model request of this
    # turn as a view-side block above the latest user message and is dropped with the turn: it
    # never enters `self.messages`, the session file, or a later turn's context.
    workbench: dict | None = None
    # Note references this turn has touched so far (`{path, title?, section?}`), deduped by
    # path. `reference_paths` mirrors the paths so a settled receipt adds only what is new.
    references: list[dict] = field(default_factory=list)
    reference_paths: set[str] = field(default_factory=set)
    # Where this turn's model calls go: the resolved `tier` route. Set once at `run_turn`, so a
    # paused-and-resumed turn keeps serving from the same model it started on.
    route: "RouteDecision | None" = None
    # One compaction attempt per turn: a failed or skipped attempt is recorded and not retried
    # at every step, so an unusable summarizer cannot burn the budget on every request.
    compaction_attempted: bool = False


class Agent:
    """Executes agent turns with LLM streaming and MCP tool calls."""

    def __init__(
        self,
        config: Config,
        session_id: str,
        vault: Path,
        max_steps: int | None = None,
        install_dir: Path | None = None,
        usage_tracker: UsageTracker | None = None,
        run_log: RunLog | None = None,
        external_mcp: ExternalMCPManager | None = None,
        trace_mode: str | None = None,
        tool_allow: Callable[[str, dict | None], bool] | None = None,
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
        # What this run may be offered, decided per tool name with the trusted `_meta` when the
        # schema list is built (`_format_tools_for_litellm`) and again when a call is dispatched.
        # `None` is the ordinary agent: every published tool, exactly as before. A background job
        # passes `jobs.job_tool_policy`, so an unattended run is never handed an `external_write`
        # tool - the check that would otherwise pause for a confirmation nobody can answer - and
        # never sees a tool its submitter excluded. Deliberately a policy over the tool's own
        # declaration, not a prompt instruction and not a list of names in this module.
        self.tool_allow = tool_allow
        # An explicit argument wins; otherwise `[agent] max_steps`, then the module default. The
        # ceiling is a calibrated parameter, not a constant buried in the loop.
        self.max_steps = int(
            max_steps or getattr(config, "agent_max_steps", None) or DEFAULT_MAX_STEPS
        )
        self.messages: list[dict] = []  # Conversation history for checkpoint
        self._current_user = ""  # the user message this turn answers, for the session file
        # The projection's knobs (`[agent] keep_recent_steps / fold_char_threshold /
        # max_tool_result_chars`); a missing setting means the module's default.
        self.policy = Policy(
            keep_recent_steps=int(getattr(config, "agent_keep_recent_steps", None) or DEFAULT_KEEP_RECENT_STEPS),
            fold_char_threshold=int(
                getattr(config, "agent_fold_char_threshold", None) or DEFAULT_FOLD_CHAR_THRESHOLD
            ),
            max_tool_result_chars=int(
                getattr(config, "agent_max_tool_result_chars", None) or DEFAULT_MAX_TOOL_RESULT_CHARS
            ),
        )
        # The compaction watermark's scale (`[agent] compact_threshold_ratio`, default 0.75) over
        # `[model] context_window`. Without a window there is no watermark and no compression:
        # existing small sessions keep running with zero extra model calls.
        self.compact_ratio = float(
            getattr(config, "agent_compact_threshold_ratio", None) or compaction.DEFAULT_THRESHOLD_RATIO
        )
        self.origins = Origins()  # call_id -> where that tool message came from, for folding
        self._turn_ordinal = 0  # how many turns this agent has run, so `past turn` is answerable
        # Same-turn loop guard: which read calls already ran, and how many retrievals in a row
        # came back empty (`[agent] empty_search_threshold`).
        self.guard = LoopGuard(
            empty_threshold=int(
                getattr(config, "agent_empty_search_threshold", None) or DEFAULT_EMPTY_SEARCH_THRESHOLD
            )
        )
        # The arguments of the write calls this session made, so a checkpoint can name the paths
        # that changed instead of describing the conversation from memory.
        self._written_arguments: list[dict] = []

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
        # The turn this session is currently running or has paused for confirmation, if any. A
        # steer is queued on it while it lives; `_close` clears the reference when it ends.
        self.active_state: TurnState | None = None
        # The last turn that reached `_close`, kept so its settled totals stay readable after the
        # turn is over (`Agent.totals`). Deliberately not `active_state`: that one is cleared on
        # close, and a job finishing at that moment still needs the numbers.
        self._settled_state: TurnState | None = None

        # The system area, assembled from named sections so a part can be replaced, not appended.
        self.system = SystemPrompt()
        self.system.set("behavior", DEFAULT_PLANNING_CONVENTION)
        self.system.set("skills", skill_index(self.skills))
        # The current turn's working plan, as the model last wrote it with `ark_plan`. It lives in
        # the `working_plan` system section (never folded), and `_close` clears both on every way
        # out of a turn, so a finished task's checklist never leaks into the next turn.
        self._plan: list[dict] = []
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
                self._trace_begin(state.trace, state.conversation, state.route)

    def _mount_slash_skill(self, text: str) -> None:
        """Mount the body of `/<skill_name>` into the system area before the first model request."""
        found = slash_skill(text, self.skills)
        if found is None:
            return
        name, body = found
        self._mount_skill(name, body)

    def _withheld(self, group: str) -> bool:
        """Whether this run's policy withholds *every* tool of `group`, so mounting it offers nothing.

        A group is the unit progressive disclosure mounts, and the unit `tool_allow` cannot see: a
        job's deny-list names tools, so a run that withheld `read` by name still has a `core` group
        that "mounts" - the schemas are filtered out one by one at the tool table's exit, which
        already works. What does *not* work by name alone is the reverse move: `ark_enable_toolset`
        or a Skill's `ark_toolsets` declaring a group the run never listed, whose tools the deny-list
        therefore never named (`annotations` is the live case - it quotes note text back as 原文).
        Mounting it would put a withheld-capable tool in front of the model, so a group whose tools
        are all refused is not activated at all and reads as unknown to the caller.

        `core` is never treated this way: it is always mounted, and its withheld members are
        already dropped one by one by `_filtered_by_policy`.

        This is asked from exactly one place - `_mount_groups`, which *every* activation path
        calls - so a new activation path cannot forget it. It used to be consulted only on
        `_activate`'s route, which let `_premount_from_signals` walk past it.
        """
        if self.tool_allow is None or group == contract.CORE:
            return False
        tools = self.disclosure.tools_in(group)
        return bool(tools) and not any(
            self._allowed(ref.name, self._contract_meta(ref.name)) for ref in tools
        )

    def _mount_groups(self, groups: list[str]) -> tuple[list[str], list[str]]:
        """The one place a group is ever mounted: policy-filtered, then activated.

        Every activation path goes through here - a slash Skill, `ark_load_skill`,
        `ark_enable_toolset`, the pre-mount signals, and the replay of what an earlier turn
        requested - because the filter is only as good as its least careful caller. When
        `_withheld` was consulted on `_activate` alone, `_premount_from_signals` called
        `disclosure.activate_for` / `disclosure.activate` directly and a group no policy named
        (the annotations pair, mounted by the keyword 批注 in a note's title) reached the model.
        """
        mounted = [group for group in groups if not self._withheld(group)]
        activated, unknown = self.disclosure.activate(mounted)
        return activated, unknown

    def _activate(self, groups: list[str]) -> tuple[list[str], list[str]]:
        """Mount `groups` for this session and remember the request, so a later turn mounts them too.

        The request is recorded even when the group is not published (yet): a slash Skill is mounted
        before the tools are listed, and its declared groups can only be resolved afterwards.
        """
        activated, unknown = self._mount_groups(groups)
        requested = [group for group in groups if not self._withheld(group)]
        self.requested_groups += [group for group in requested if group not in self.requested_groups]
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

    def _run_load_skill(self, arguments: dict) -> ToolOutcome:
        """Load a Skill body into the system area; the tool message is only a short receipt.

        The body does not go into the tool message: it lives in the session's `active_skills`
        section, where a second load cannot duplicate it and history folding cannot remove it.
        """
        name = arguments.get("name", "")
        try:
            body = load_skill(name, self.skills)
        except Exception as e:
            return ToolOutcome(f"Error: {str(e)}", FAILED)
        activated, unknown = self._mount_skill(name, body)
        return ToolOutcome(self._skill_receipt(name, activated, unknown), OK)

    def _run_enable_toolset(self, arguments: dict) -> ToolOutcome:
        """Mount one or more published groups for the rest of the turn."""
        groups = arguments.get("groups") or []
        if isinstance(groups, str):  # a model that sends one name where a list was asked for
            groups = [groups]
        if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
            return ToolOutcome("Error: groups must be a list of group names", FAILED)
        activated, unknown = self._activate([group.strip() for group in groups if group.strip()])
        if not activated and unknown:
            return ToolOutcome(
                f"没有这些工具组：{', '.join(unknown)}。"
                f"可用的组是：{', '.join(self.disclosure.groups())}。",
                FAILED,
            )
        return ToolOutcome(self._activation_receipt(activated, unknown), OK)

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

    def _run_plan(self, arguments: dict) -> ToolOutcome:
        """Update the turn's working plan from the model's `ark_plan` call.

        The checklist is written to the system area's `working_plan` section, where history
        folding cannot reach it and `_close` will clear it; an empty list clears it now. The
        update is announced to the panel as an `ark.plan` event, and the tool message stays a
        short receipt so the conversation buffer never holds a second copy of the plan.
        """
        try:
            steps = normalize_steps(arguments.get("steps"))
        except PlanError as e:
            return ToolOutcome(f"Error: {e}", FAILED)
        self._plan = steps
        self.system.set("working_plan", render_working_plan(steps))
        event = {"type": "ark.plan", "data": {"steps": [dict(step) for step in steps]}}
        if steps:
            receipt = f"已更新当前任务计划：共 {len(steps)} 步，已写入系统区（本轮内不会被折叠）。"
        else:
            receipt = "已清空当前任务计划。"
        return ToolOutcome(receipt, OK, event=event)

    async def _run_annotations_tool(
        self, state: TurnState, tool_name: str, arguments: dict
    ) -> ToolOutcome:
        """Run one of this process's annotation tools; both settle synchronously.

        Neither goes through MCP: `ark_core` publishes no annotation tool at all (ADR 0005), so a
        call is answered here, in this process. The read is a plain vault read; the write goes
        through `history.commit_paths`.

        The write is wrapped in `history.operation_scope` by hand, and that is the whole point of
        this method being `async def` with the turn's state: Core's server binds the scope around
        every in-process MCP call, and a local tool has no such dispatch. Without it the resolve
        would commit on its own, and one `undo` would restore the note's text while leaving the
        remarks settled — the exact half-done state the feature exists to prevent. Inside the
        scope, the note's new text and the annotation file's new statuses become one snapshot.
        """
        if tool_name == annotations_tools.LIST_TOOL:
            text, ok = annotations_tools.read(self.vault, arguments)
        else:
            with history.operation_scope(self.vault, state.op_id, host=HOST, session=self.session_id):
                text, ok = annotations_tools.resolve(
                    self.vault,
                    str(arguments.get("path") or ""),
                    arguments.get("resolutions"),
                    config=self.config,
                    host=HOST,
                )
        return ToolOutcome(text, OK if ok else FAILED)

    def _refresh_tool_groups(self) -> None:
        """Re-render the `tool_groups` section from what is currently mounted."""
        self.system.set("tool_groups", tool_group_summary(self.disclosure.summary_rows()))

    async def _call_core_tool(self, session, tool_name: str, arguments: dict, *, meta: dict) -> dict:
        """Call an ark-core tool and return its JSON body; raises on an error result."""
        result = await session.call_tool(tool_name, arguments, meta=meta)
        text = result.content[0].text if getattr(result, "content", None) else ""
        if _is_error(result):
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


    def _note_written(self, state: "TurnState", tool_name: str, arguments: dict, success: bool) -> None:
        """Remember a successful write's paths: a checkpoint summarises what changed on disk.

        Only a tool whose trusted contract says it writes the vault is recorded. A read call that
        carries a `path` argument names something it looked at, and listing that as a change would
        tell the organising model the session edited notes it only read.
        """
        if not success:
            return
        declared = contract.parse(state.contracts.get(tool_name))
        if declared is None or declared["side_effect"] != contract.VAULT_WRITE:
            return
        if written_paths(arguments):
            self._written_arguments.append(arguments)

    def _prepare_messages(self, messages: list[dict]) -> list[dict]:
        """Prepare messages by injecting the system area (standing layer, Skill index, mounted Skills).

        The result is the *buffer* view of this turn: it is what `state.conversation` starts from
        and what the trace records as the turn's input. Each model request is projected from it
        separately (see `projection.fold`), so what the model reads and what the turn keeps are
        two different objects.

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

    def _projection(
        self, conversation: list[dict], *, step: int, workbench: dict | None = None
    ) -> tuple[list[dict], dict]:
        """The messages for one model request, plus an account of what the projection changed."""
        return fold(
            conversation,
            current_turn=self._turn_ordinal,
            current_step=step,
            origins=self.origins,
            policy=self.policy,
            side_effect_of=lambda tool: side_effect_of(tool, self._contract_meta(tool)),
            workbench=workbench,
        )

    def _contract_meta(self, tool_name: str) -> dict | None:
        """The trusted `_meta` last listed for a tool, for `side_effect_of`."""
        return getattr(self, "_live_contracts", {}).get(tool_name)

    def _tool_side_effect(self, tool_name: str) -> str | None:
        """The side effect a tool's trusted contract declares, for the repair receipts' wording."""
        return side_effect_of(tool_name, self._contract_meta(tool_name))

    def _repair_history(self, conversation: list[dict]) -> None:
        """Pair every tool call with its receipt in both buffers, in place.

        Run before every model request and when a cancelled turn settles back into the buffer:
        an unanswered call or an orphan receipt would make the next request a protocol
        violation the upstream rejects with HTTP 400. The repair is idempotent — a history
        that is already paired is scanned and left byte for byte alone.
        """
        for buffer in (self.messages, conversation):
            repaired = repair_history(buffer, side_effect_of=self._tool_side_effect)
            if repaired is not buffer:
                buffer[:] = repaired

    def _watermark_exceeded(self, view: list[dict]) -> bool:
        """Whether the projection's estimated tokens pass `[model] context_window` at the ratio."""
        window = getattr(self.config, "model_context_window", None)
        return bool(window) and compaction.estimate_view_tokens(view) > compaction.watermark(window, self.compact_ratio)

    async def _maybe_compact(self, state: TurnState, view: list[dict]) -> bool:
        """Compress the early completed turns into one validated summary when the watermark passes.

        One attempt per turn. A summary is accepted only through the three validation levels
        (`ark_agent.compaction.validate`); a validation failure, an exhausted budget or a model
        error leaves the conversation exactly as it was, with the outcome recorded in the trace
        (`skipped` / `rejected_validation` / `failed`). A success replaces the early messages
        in the in-memory buffer only — the session file and traces on disk keep their evidence.
        """
        if not self._watermark_exceeded(view):
            return False
        if state.compaction_attempted:
            return False
        state.compaction_attempted = True

        plan = compaction.plan(self.messages)
        if plan is None:
            self._record_compaction(state, "skipped", reason="not enough early completed turns to compress")
            return False
        start, end = plan
        early = self.messages[start:end]
        replaced_tokens = sum(estimate_tokens(str(message.get("content") or "")) for message in early)
        model, api_base = compaction.resolve_model(self.config)
        if not model:
            self._record_compaction(state, "skipped", reason="no model configured for compression")
            return False
        allowed, reason = self.usage_tracker.check_budget(
            self.session_id, self.config.agent_session_tokens, self.config.agent_daily_tokens
        )
        if not allowed:
            self._record_compaction(state, "skipped", reason=f"budget: {reason}")
            return False

        try:
            reply = await self._chat_completion(model, api_base, compaction.build_prompt(early))
        except Exception as error:
            self._record_compaction(state, "failed", reason=f"model error: {error}", model=model)
            return False
        summary, validation_error = compaction.validate(reply, replaced_tokens)
        if summary is None:
            self._record_compaction(state, "rejected_validation", reason=validation_error, model=model)
            return False
        # In-memory only: the spliced summary lives in the conversation buffer, never on disk.
        self.messages[:] = compaction.splice(self.messages, start, end, compaction.summary_message(summary))
        self._record_compaction(
            state,
            "compacted",
            model=model,
            replaced_messages=end - start,
            summary_chars=len(summary),
        )
        return True

    def _record_compaction(
        self,
        state: TurnState,
        status: str,
        *,
        reason: str | None = None,
        model: str | None = None,
        replaced_messages: int = 0,
        summary_chars: int = 0,
    ) -> None:
        """One compaction outcome into the running trace, when a trace is being written."""
        if state.trace is not None:
            state.trace.compaction(
                status,
                reason=reason,
                model=model,
                replaced_messages=replaced_messages,
                summary_chars=summary_chars,
            )

    async def checkpoint(self) -> dict:
        """Save the session's progress as a thinking breakpoint on its topic thread.

        Three separate things happen, and the reply keeps them separate:

        1. One model call organises the session into the five saved sections. Its input is the
           cleaned user words, each turn's conclusion, the paths this session wrote and the thread's
           saved baseline — never the conversation wholesale, and never a tool result body.
        2. Core's `checkpoint` writes it, given the thread this session is bound to, `host="ark-agent"`
           and the cached `base_rev`. What comes back is reported as it is: `saved`, or `pending`
           when another host saved first, in which case the thread was not touched.
        3. Core's memory extraction reports `done` / `skipped` / `failed` on its own.

        Returns:
            dict with keys:
                - status: "saved" | "pending" | "skipped"  (skipped = nothing was saved)
                - reason: why it was skipped or is pending
                - thread, rev, pending_id, commit: what Core reported, when it saved something
                - extract_result: the memory extraction's own result
        """
        if not any(message.get("role") == "user" for message in self.messages):
            return {"status": "skipped", "reason": "no user messages"}

        organised = await self._organise()
        if isinstance(organised, OrganiseSkipped):
            return {"status": "skipped", "reason": organised.reason}

        try:
            async with connect_inprocess(self.core_server) as session:
                await session.initialize()
                arguments: dict = {
                    "thread": organised.thread,
                    "state_patch": organised.state_patch,
                    "host": HOST,
                    "excerpt": organised.excerpt,
                }
                if self.active_thread_rev:
                    arguments["base_rev"] = self.active_thread_rev
                if organised.thread_given and organised.title:
                    arguments["title"] = organised.title
                result = await session.call_tool("checkpoint", arguments)
                text = result.content[0].text if getattr(result, "content", None) else ""
                if getattr(result, "isError", False):
                    return {"status": "skipped", "reason": f"checkpoint refused: {text.strip()}"}
                return self._report(text)
        except Exception as e:
            return {"status": "skipped", "reason": f"checkpoint error: {e}"}

    async def _organise(self) -> "Organised | OrganiseSkipped":
        """Ask a model for the session's five sections, from the tidied input only."""
        written = [path for arguments in self._written_arguments for path in written_paths(arguments)]
        data = tidy_input(self.messages, self.standing, written)
        if not data["用户原话"]:
            return OrganiseSkipped("no user messages")
        model, api_base, pooled = organising_target(self.config)
        if not model:
            return OrganiseSkipped("no [model] chat is configured in ark.toml")
        budget_error = None if pooled else self._budget_error()
        if budget_error:
            # Say which kind of refusal it was: the panel distinguishes a spent budget from a bad reply.
            return OrganiseSkipped(f"budget: {budget_error['data'].get('message') or 'insufficient'}")

        prompt = organising_prompt(data)
        try:
            if pooled:
                # One pool with Core's memory extraction, so the day's real spend is one number.
                call = await asyncio.to_thread(call_metered, self.config, model, api_base, prompt)
                if call.failed:
                    return OrganiseSkipped(f"model error: {call.reason}")
                content = call.text or ""
            else:
                content = await self._chat_completion(model, api_base, prompt)
        except Exception as e:
            return OrganiseSkipped(f"model error: {e}")

        try:
            parsed = parse_organised(content)
        except OrganiseError as e:
            return OrganiseSkipped(f"the organising reply could not be used: {e}")
        thread = parsed.thread or self.active_thread
        if not thread:
            return OrganiseSkipped(
                "no thread to save: this session is not bound to a topic thread and the reply named none"
            )
        return Organised(
            thread=thread,
            title=parsed.title,
            state_patch=parsed.state_patch.changes(),
            excerpt=excerpt_of(self.messages),
            thread_given=parsed.thread is not None,
        )

    async def _chat_completion(self, model: str, api_base: str | None, prompt: str) -> str:
        """One non-streaming model call on the conversation model, charged to the session's budget."""
        response = await self._complete(model, api_base, prompt)
        usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
        if usage:
            if isinstance(usage, dict):
                tokens = int(usage.get("total_tokens") or 0) or int(usage.get("prompt_tokens") or 0) + int(
                    usage.get("completion_tokens") or 0
                )
            else:
                tokens = int(getattr(usage, "total_tokens", 0) or 0)
            self.usage_tracker.add_tokens(self.session_id, tokens)
        return response.choices[0].message.content or ""

    async def _complete(self, model: str, api_base: str | None, prompt: str):
        return await litellm.acompletion(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            stream=False,
            api_base=api_base,
            api_key=None,
        )

    def _report(self, text: str) -> dict:
        """Core's receipt, reported as it is: a save is only what Core called a save."""
        try:
            receipt = parse_receipt(text)
        except OrganiseError as e:
            return {"status": "skipped", "reason": f"the checkpoint reply could not be used: {e}"}
        self._standing_dirty = True
        if receipt["status"] == "saved" and receipt["rev"]:
            self.active_thread = receipt["thread"]
            self.active_thread_rev = receipt["rev"]
        return {
            "status": receipt["status"],
            "reason": None if receipt["status"] == "saved" else receipt["message"],
            "thread": receipt["thread"],
            "rev": receipt["rev"],
            "pending_id": receipt["pending_id"],
            "commit": receipt["commit"],
            "extract_result": receipt["extraction"],
        }

    @property
    def totals(self) -> dict:
        """The last finished turn's totals: `{input, output, error}`, however that turn ended.

        The authoritative spend of one turn lives on its `TurnState`, and `_close` settles it on
        every way out - answered, failed, out of steps, budget refused, server error, dropped
        stream. The `ark.snapshot` event is *not* that record: `_drive` emits its final snapshot
        only `if not state.paused and state.commit`, and the budget-refused and server-error
        branches of `_run_steps` return without one, so a consumer that read usage from snapshots
        alone saw zeros for exactly the runs that failed.

        This is a read of that one counter, never a second one, so nothing can drift: a background
        job (`ark_agent.jobs._drive`) falls back to it when the turn produced no snapshot, and the
        numbers it records are the numbers the run actually accrued.
        """
        state = self._settled_state
        if state is None:
            return {"input": 0, "output": 0, "error": None}
        return {
            "input": int(state.totals.get("input") or 0),
            "output": int(state.totals.get("output") or 0),
            "error": state.totals.get("error"),
        }

    async def run_turn(
        self,
        messages: list[dict],
        turn_id: str | None = None,
        tier: str = "auto",
        workbench: dict | None = None,
        op_id: str | None = None,
    ) -> AsyncIterator[dict]:
        """Execute one agent turn, recording it in the run log. The stream ends early at ark.pending_action.

        `turn_id` is a pre-generated id the HTTP layer already announced on `ark.session`;
        logging the turn under the same id is what keeps the announced id and the trace
        file name one and the same.

        `workbench` is the request's optional workbench focus. It is sanitized to plain text
        fields and kept on this turn's state only — never on the session's message history —
        so switching notes between turns cannot leave the old page behind.

        `op_id` is the operation the turn's writes commit as. It is normally generated here,
        one per turn; a background job passes its own, because the job's whole run - not one
        turn of it - is the snapshot the user undoes as one thing (`ark_agent.jobs`).

        `tier` picks the model for every model call of this turn (`ark_agent.routing`): `auto`
        and `chat` are the conversation model with nothing in front of them, `fast` / `deep`
        name their tier when it is configured and fall back to chat when it is not. The decision
        is made once here, so a resumed turn keeps serving from the model it started on.
        """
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

        route = resolve_tier(tier, self.config)
        turn_id = self.run_log.start_turn(self.session_id, messages, turn_id)
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        self._current_user = last_user
        self._mount_slash_skill(last_user)
        self._turn_ordinal += 1  # every tool message this turn produces is younger than the last turn's
        self.guard.begin_turn(self._turn_ordinal)  # a repeat in an earlier turn is not a loop
        summary = (last_user.strip().split("\n")[0][:72]) or "agent turn"
        state = TurnState(
            turn_id=turn_id,
            op_id=op_id or str(uuid.uuid4()),
            summary=summary,
            # Built from the session's own history, not from the request: a hydrated
            # session (restart, idle timeout) has turns the client never sent again.
            conversation=self._prepare_messages(self.messages),
            totals={"input": 0, "output": 0, "error": None},
            # Burn-after-read: the focus lives on this turn object and dies with it.
            workbench=sanitize_workbench(workbench),
            route=route,
        )
        trace = TraceRecorder(
            self.vault,
            turn_id,
            self.session_id,
            mode=self.trace_mode,
            keep_last=int(getattr(self.config, "core_trace_keep_last", None) or DEFAULT_TRACE_KEEP_LAST),
        )
        if trace.enabled:
            state.trace = trace
            self._trace_begin(trace, state.conversation, route)
        self.active_state = state
        drive = self._drive(state)
        try:
            async for event in drive:
                yield event
        finally:
            # The consumer went away (panel closed, SSE stream dropped): closing the drive runs
            # its finally, which settles the turn - snapshot, run log, session file, and the
            # working plan's clear. A drive that finished normally closes as a no-op; leaving it
            # to the garbage collector would make every one of those settlements a maybe.
            await drive.aclose()

    def _trace_begin(self, trace: TraceRecorder, messages: list[dict], route: RouteDecision | None) -> None:
        """Open (or reopen) the trace with the route this turn actually serves on.

        Every reopen must carry the same model block: the trajectory answers
        "which model served this turn, and did the requested tier fall back?"
        wherever it is read from.
        """
        trace.begin(
            messages=messages,
            model_name=(route.model if route else None) or self.config.chat_model or "",
            max_steps=self.max_steps,
            requested_tier=route.requested_tier if route else None,
            fallback=route.fallback if route else None,
        )

    async def resume(self, pending: PendingAction) -> AsyncIterator[dict]:
        """Continue the turn paused at `pending` (already claimed with a decision)."""
        self.active_state = pending.state
        drive = self._drive(pending.state)
        try:
            async for event in drive:
                yield event
        finally:
            await drive.aclose()

    def claim_action(
        self, action_id: str, decision: str, reason: str | None = None
    ) -> tuple[PendingAction | None, str | None]:
        """Take a user decision for a pending action: (pending, None) or (None, why the 409).

        `reason` is the optional note the user attached to the decision. It is stored on both the
        pending action and the paused turn (which consumes it when the call is settled), and
        recorded in the run log and the trace. It never reaches the tool's arguments.
        """
        pending = self.pending_actions.get(action_id)
        if pending is None:
            return None, "unknown action"
        error = pending.claim(decision)
        if error:
            return None, error
        pending.decision_reason = reason
        pending.state.decided = decision
        pending.state.decision_reason = reason
        self.run_log.record_confirmation(pending.state.turn_id, pending.tool_name, decision, reason=reason)
        if pending.state.trace is not None:
            pending.state.trace.confirmation(tool=pending.tool_name, decision=decision, reason=reason)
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
        """End the turn once: commit its operation as one snapshot and log it. Returns the commit, if any.

        Called on every way out of a turn - answered, failed, cancelled by the user, or cut off by
        a dropped stream - so the writes that did happen always collapse into one reversible
        snapshot and the records say why the turn stopped. Nothing here pretends to be a rollback.
        """
        if state.closed:
            return None
        state.closed = True
        # The working plan was this turn's scratchpad: answered, cancelled, errored, out of steps
        # or halted on an unknown write - whatever ended it, the next turn's system area starts
        # without the previous task's checklist.
        self._plan = []
        self.system.clear("working_plan")
        if self.active_state is state:
            self.active_state = None
        # The settled totals outlive the turn: `ark.snapshot` is not emitted on every ending
        # (a budget refusal or a server error returns before it), so a consumer that needs the
        # run's real spend reads it here rather than inferring it from the events it saw.
        self._settled_state = state
        commit = None
        try:
            result = history.finish_operation(self.vault, state.op_id, state.summary)
            if result["commit"]:
                commit = result
        except ToolError:
            pass  # the turn made no writes, so no operation was ever opened
        state.commit = commit
        self.run_log.end_turn(state.turn_id, state.totals["input"], state.totals["output"], state.totals["error"])
        if state.trace is not None:
            state.trace.outcome(
                {
                    "commit": commit["commit"] if commit else None,
                    "files": commit["files"] if commit else 0,
                    "op_id": state.op_id,
                    "stop_reason": state.stop_reason,
                    "indeterminate": state.indeterminate,
                }
            )
            state.trace.end(stop_reason=state.stop_reason, error=state.totals["error"])
        # The turn may have been cut off mid-tool-batch: the surviving buffer must not carry an
        # unanswered call into the next turn (or into a checkpoint), or the session gets stuck.
        self._repair_history(state.conversation)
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
            "stop_reason": state.stop_reason,
            "indeterminate": state.indeterminate,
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
        finished = False
        try:
            async for event in self._run_steps(state):
                if event["type"] == "ark.error":
                    data = event["data"]
                    state.totals["error"] = data.get("message") or data.get("error")
                    # An unknown result names the stop itself, and so does a reason the loop has
                    # already decided on (out of steps, spent budget): a generic error must not
                    # overwrite the more precise account of why the turn ended.
                    if not state.halted and state.stop_reason == "completed":
                        state.stop_reason = "error"
                yield event
            finished = True
        except (GeneratorExit, asyncio.CancelledError):
            raise  # the reader went away: a closed panel or a dropped SSE stream
        except Exception as error:
            state.stop_reason = "error"
            state.totals["error"] = f"server error: {error}"
            yield {"type": "ark.error", "data": {"turn_id": state.turn_id, "code": "server", "message": str(error), "category": "server"}}
            finished = True
        finally:
            # Not finished and not paused means the turn was cut short, and nobody is left to
            # send anything to - but the writes it already made must still land as one snapshot.
            if not finished and not state.paused:
                state.stop_reason = "cancelled"
            if not state.paused:
                self._close(state)
        if not state.paused and state.commit:
            yield {
                "type": "ark.snapshot",
                "data": {
                    "turn_id": state.turn_id,
                    "commit": state.commit["commit"],
                    "files": state.commit["files"],
                    "totals": {
                        "input": state.totals["input"],
                        "output": state.totals["output"],
                    },
                },
            }

    def _budget_error(self) -> dict | None:
        """Return an ark.error event if the next model call is not allowed.

        No [budget.agent] means unlimited - the tracker still records the spend; only an
        explicitly configured limit that the spend has reached refuses the call.
        """
        allowed, reason = self.usage_tracker.check_budget(
            self.session_id, self.config.agent_session_tokens, self.config.agent_daily_tokens
        )
        if allowed:
            return None
        return {"type": "ark.error", "data": {"code": "budget", "message": reason}}

    def _external_status_section(self) -> str:
        """What the model must know about external MCP servers that are not serving.

        A missing tool used to be indistinguishable from a tool that does not exist, so the model
        improvised around an outage. Naming the server, the category and the next step lets it say
        "this is unavailable" instead of quietly answering without the evidence.
        """
        status = self.external_mcp.status()
        failed = status["failed"]
        if not failed:
            return ""
        lines = [
            "## 外部 MCP 状态",
            "",
            "以下外部 MCP 服务当前不可用，其工具不存在于可用工具列表中。不要假装调用它们，",
            "也不要凭空推测它们本应返回的内容；如实告知用户，并给出下面的下一步。",
            "",
        ]
        for name, failure in failed.items():
            lines.append(f"- {name}（{failure['category'] or 'error'}）：{failure['message']}")
        return "\n".join(lines)

    async def _run_steps(self, state: TurnState) -> AsyncIterator[dict]:
        conversation = state.conversation

        # The in-process Core connection is per turn (its task group must live and die with the
        # request); external servers are held by the service and merely reported here.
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
            # The same table, reachable from the projection: a fold is only allowed for a tool the
            # registry declared `read`, never for a name that merely looks like a read.
            self._live_contracts = state.contracts

            # External servers are already connected, for the life of the service: a turn that
            # pauses on a confirmation card resumes in another request and must reach the child
            # that answered before. `connect` is a no-op when nothing has to change.
            await self.external_mcp.connect()

            self._register_published(inprocess_tools.tools)
            # A link or a video id in the first message pre-mounts the group that can open it, so
            # the common "here is a URL" turn does not spend a step asking for the group first.
            # The workbench focus is the second signal (review remarks waiting on the open note).
            self._premount_from_signals(state)

            # The standing layer is assembled server-side before the first model request, and
            # refreshed before each step so a checkpoint/undo inside the turn cannot leave a rev behind.
            await self._load_standing(state, session)
            self.system.set("external_mcp", self._external_status_section())

            while True:
                if state.queue:
                    async for event in self._run_queue(state, session):
                        yield event
                    if state.paused or state.halted:
                        return
                    conversation.extend(state.results)
                    state.results = []
                    yield {
                        "type": "ark.snapshot",
                        "data": {"session_id": self.session_id, "turn_id": state.turn_id, **state.last_step},
                    }

                # The tool batch has settled and nothing else has been decided yet: this is the
                # gap user interjections wait for. Drained here, they are part of the conversation
                # the next model request is built from - and of the step-limit and budget checks
                # below, which still apply.
                if state.steer_queue:
                    async for event in self._drain_steer(state, conversation):
                        yield event

                if state.step >= self.max_steps:
                    # Out of steps. The turn does not throw away what it found: it either spends
                    # one tool-less model call on a summary of the evidence, or reports the stage
                    # it reached when the budget cannot pay for that call.
                    async for event in self._finish_at_step_limit(state, conversation):
                        yield event
                    return

                budget_error = self._budget_error()
                if budget_error:
                    yield {"type": "ark.error", "data": {"turn_id": state.turn_id, **budget_error["data"]}}
                    return

                if self._standing_dirty:
                    await self._refresh_standing(session)
                self._sync_system_message(conversation)
                # A cancelled or failed earlier stretch may have left the buffers unpaired; the
                # request must never carry an unanswered call or an orphan receipt.
                self._repair_history(conversation)
                # Rebuilt every step: `ark_enable_toolset` (or a Skill just loaded) changes the
                # mounted set, and the next request must carry the schemas that now apply.
                tools = self._format_tools_for_litellm(inprocess_tools.tools, self.external_mcp.tools)

                state.step += 1
                # What this request actually carries: the buffer, projected. The buffer itself
                # (`conversation`, and `self.messages` behind it) keeps every raw receipt.
                request_messages, projected = self._projection(
                    conversation, step=state.step, workbench=state.workbench
                )
                if await self._maybe_compact(state, request_messages):
                    # The early turns are gone from the buffer; both the view and the buffer's
                    # conversation rebuild before this step's request is served.
                    conversation = state.conversation = self._prepare_messages(self.messages)
                    request_messages, projected = self._projection(
                        conversation, step=state.step, workbench=state.workbench
                    )
                # What the model no longer holds as a body: a repeat read of one of these must be
                # allowed to run, because a stub is an anchor, not evidence.
                state.folded = {entry["call_id"] for entry in projected.get("folded", [])}
                if state.trace is not None and state.step == 1:
                    # The trace's `prompt` is the view, not the buffer: a reader must see the same
                    # system area and folded stubs the model saw on this turn's first request.
                    self._trace_begin(state.trace, request_messages, state.route)

                step_call = StepFailover(candidates_for(self.config, state.route))
                tool_calls = []
                try:
                    async for kind, payload in step_call.stream(request_messages, tools=tools):
                        if kind == "chunk":
                            yield {"type": "chat.completion.chunk", "data": payload}
                        else:
                            # A pre-first-delta switch: evidence for the panel and the trace
                            # alike, before the serving candidate's first byte goes out.
                            if state.trace is not None:
                                state.trace.failover(payload)
                            yield {"type": "ark.failover", "data": payload}
                    outcome = step_call.outcome
                except StepExhausted as e:
                    yield {"type": "ark.error", "data": {"turn_id": state.turn_id, "code": "model", "message": f"model error: {e}", "category": "model"}}
                    return
                except Exception as e:
                    # A break after the first business delta reached the client: the failover
                    # gate is locked, so this is the loop's ordinary error path, not a replay.
                    yield {"type": "ark.error", "data": {"turn_id": state.turn_id, "code": "model", "message": f"model error: {str(e)}", "category": "model"}}
                    return

                prompt = outcome.prompt_tokens
                completion = outcome.completion_tokens
                if prompt or completion:
                    state.totals["input"] += prompt
                    state.totals["output"] += completion
                    self.usage_tracker.add_tokens(self.session_id, prompt + completion)

                # The panel shows "4 步 · 5.2s · 23.3k/426" while the turn is still running, so the
                # numbers have to travel with the step, not only in the closing snapshot.
                state.last_step = {
                    "step": state.step,
                    "duration_ms": outcome.duration_ms,
                    "usage": {"prompt": prompt, "completion": completion},
                }

                if state.trace is not None:
                    state.trace_step = state.trace.model_call(
                        round=state.step,
                        duration_ms=outcome.duration_ms,
                        prompt_tokens=prompt,
                        completion_tokens=completion,
                        text=outcome.text,
                        reasoning=outcome.reasoning,
                        tool_calls=[
                            {
                                "id": call["id"] or "",
                                "name": call["function"]["name"],
                                "arguments": _parsed_arguments(call["function"]["arguments"]),
                            }
                            for call in outcome.tool_calls
                        ],
                        view=request_messages,
                        projection=projected,
                        model=outcome.model,
                    )

                assistant_message = {"role": "assistant", "content": outcome.text}
                tool_calls = outcome.tool_calls
                if tool_calls:
                    assistant_message["tool_calls"] = tool_calls

                conversation.append(assistant_message)
                self.messages.append(assistant_message)  # Track in history

                if not tool_calls:
                    if state.steer_queue:
                        # The model answered without tools, but an interjection arrived before the
                        # stream closed: loop back so it is drained into the conversation and the
                        # turn continues, within the same step and budget guards as every step.
                        continue
                    # Final snapshot of a turn that ends here: the step that just answered, plus the
                    # whole turn's spend, so the panel can label the trace without waiting for ark.snapshot
                    # from _drive (which carries the commit).
                    yield {
                        "type": "ark.snapshot",
                        "data": {
                            "session_id": self.session_id,
                            "turn_id": state.turn_id,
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

    #: What the model is told when the step limit is reached: answer from the evidence, do not gather
    #: more. It is an instruction, not a tool-less prompt, because the schemas are withheld.
    WRAP_UP = (
        "步数已经用完了，不能再调用任何工具。请只根据上面已经拿到的结果，给出一份阶段性的收尾答复："
        "1) 已经查到、可以确认的事实；2) 每条结论的出处（笔记路径、行号或外部来源）；"
        "3) 还没有核实、或因为步数用尽没能完成的部分，以及下一步建议。"
        "不要编造没有依据的内容；证据不足时明确说缺什么。"
    )

    async def _finish_at_step_limit(self, state: TurnState, conversation: list[dict]) -> AsyncIterator[dict]:
        """End a turn that used every step: one tool-less summary, or an honest stage report.

        The wrap-up call is checked against the same budget as every other call. When it is
        allowed, the model answers from the evidence already in the conversation with no tool
        schemas offered, so it cannot start another round of work; when it is not, the user is told
        what the turn did reach rather than the work being discarded as an error.
        """
        budget_error = self._budget_error()
        if budget_error:
            state.stop_reason = "budget_exhausted"
            yield {"type": "ark.error", "data": {"turn_id": state.turn_id, **budget_error["data"]}}
            # The user is told what the turn did reach, in the same place an answer would appear:
            # the work is not discarded as a bare error.
            async for event in self._stream_text(state, self._stage_report(state)):
                yield event
            return
        state.stop_reason = "max_steps_graceful"
        self._sync_system_message(conversation)
        conversation.append({"role": "user", "content": self.WRAP_UP})
        request_messages, projected = self._projection(
            conversation, step=state.step, workbench=state.workbench
        )
        state.folded = {entry["call_id"] for entry in projected.get("folded", [])}
        step_call = StepFailover(candidates_for(self.config, state.route))
        try:
            async for kind, payload in step_call.stream(request_messages, tools=None):
                if kind == "chunk":
                    yield {
                        "type": "chat.completion.chunk",
                        "data": payload,
                    }
                else:
                    if state.trace is not None:
                        state.trace.failover(payload)
                    yield {"type": "ark.failover", "data": payload}
            outcome = step_call.outcome
        except StepExhausted as e:
            state.stop_reason = "error"
            yield {"type": "ark.error", "data": {"turn_id": state.turn_id, "code": "model", "message": f"model error: {e}", "category": "model"}}
            return
        except Exception as e:
            state.stop_reason = "error"
            yield {"type": "ark.error", "data": {"turn_id": state.turn_id, "code": "model", "message": f"model error: {str(e)}", "category": "model"}}
            return
        prompt = outcome.prompt_tokens
        completion = outcome.completion_tokens
        if prompt or completion:
            state.totals["input"] += prompt
            state.totals["output"] += completion
            self.usage_tracker.add_tokens(self.session_id, prompt + completion)
        state.last_step = {
            "step": state.step,
            "duration_ms": outcome.duration_ms,
            "usage": {"prompt": prompt, "completion": completion},
        }
        if state.trace is not None:
            state.trace.model_call(
                round=state.step,
                duration_ms=outcome.duration_ms,
                prompt_tokens=prompt,
                completion_tokens=completion,
                text=outcome.text,
                view=request_messages,
                projection=projected,
                model=outcome.model,
            )
        message = {"role": "assistant", "content": outcome.text}
        conversation.append(message)
        self.messages.append(message)
        yield {
            "type": "ark.snapshot",
            "data": {
                "session_id": self.session_id,
                "turn_id": state.turn_id,
                **state.last_step,
                "totals": {"input": state.totals["input"], "output": state.totals["output"]},
            },
        }

    def _stage_report(self, state: TurnState) -> str:
        """What the turn actually reached, when the budget cannot pay for a summary call.

        Every fact here comes from this turn's own records: the tools it ran, the writes it
        attempted, and whether anything ended in doubt. The turn is not discarded as an error.
        """
        ran = [entry["tool"] for entry in state.tools if entry["ok"]]
        failed = [entry["tool"] for entry in state.tools if not entry["ok"]]
        lines = [f"步数上限（{self.max_steps} 步）已到，预算也不足，无法再调用模型做收尾总结。"]
        if ran:
            lines.append("这一步之前已经完成的只读查询与写入：" + "、".join(dict.fromkeys(ran)) + "。")
        if failed:
            lines.append("没有成功的调用：" + "、".join(dict.fromkeys(failed)) + "。")
        if state.indeterminate:
            lines.append("结果未知、需要核实的调用：" + "、".join(dict.fromkeys(state.indeterminate)) + "。")
        if state.commit:
            lines.append(f"本次已写入的文件已收束为快照 {state.commit['commit']}，可以一键撤销。")
        lines.append("上面已完成的查询结果仍保存在会话缓冲与运行轨迹里，可以下一轮接着处理，或直接查看轨迹。")
        return "\n".join(lines)

    async def _stream_text(self, state: TurnState, text: str) -> AsyncIterator[dict]:
        """Send text to the client as ordinary answer chunks, so it lands in the reply bubble.

        A budget refusal is still reported as `ark.error`; what the turn reached is appended to the
        answer itself, because that is where a reader looks for what the agent managed to do.
        """
        message = {"role": "assistant", "content": text}
        state.conversation.append(message)
        self.messages.append(message)
        yield {
            "type": "chat.completion.chunk",
            "data": {
                "id": f"chatcmpl-{state.turn_id}",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": self.config.chat_model or "",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}],
            },
        }
        yield {
            "type": "chat.completion.chunk",
            "data": {
                "id": f"chatcmpl-{state.turn_id}",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": self.config.chat_model or "",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            },
        }

    def _register_published(self, inprocess_tools: list[Tool]) -> None:
        """Tell the disclosure which groups the trusted registry and the external servers published.

        Core's own tools carry their authoritative `(side_effect, group)` in `_meta.ark`. An
        external `mcp.json` server declares its own, which is never trusted: those tools are
        `external_write` under `mcp:<server>` (`ark_agent.toolsets.read_published`).

        This process's own annotation tools are registered the same way, from their own
        declaration: they are a *publisher* like any other, so membership, side effect, the group's
        one summary line and its pre-mount keywords all come from `_meta.ark` rather than from a
        table kept here. Their group declares `on_demand` in its own disclosure, so this costs no
        schema on an ordinary turn.

        Whatever was already requested this session is re-applied here: a slash Skill is mounted
        before the tools are listed, and a group activated in an earlier turn must still be mounted
        in this one, or the Skill body in the system area would reference tools that are not offered.
        """
        self.disclosure = ToolDisclosure(self._disclosure_threshold())
        self.disclosure.register(read_published(inprocess_tools, prefix="mcp__ark-core__"))
        # No prefix: these are this process's own names, the ones the model calls and the ones
        # `confirmation.AGENT_TOOLS` declares. Only Core's tools carry `mcp__ark-core__`.
        self.disclosure.register(read_published(_local_refs(annotations_tools.published()), prefix=""))
        for server_name in self.external_mcp.servers:
            self.disclosure.register(
                read_published(
                    self.external_mcp.servers[server_name]["tools"],
                    prefix=f"mcp__{server_name}__",
                    external=True,
                )
            )
        # Through the choke point, not `disclosure.activate`: a session that asked for a group
        # before the policy could see it must not get it back on the rebuild.
        self._mount_groups(self.requested_groups)

    def _premount_from_signals(self, state: TurnState) -> None:
        """Mount the groups this turn's own message or workbench focus points at.

        Two signals, both deterministic and neither a model call: what the user wrote (a URL, a
        declared feature word, a declared regex) and what the host reported about the workbench
        (`active_note.open_annotations_count > 0` — there are review remarks waiting on the note in
        front, so a revision is what this turn is probably about). The workbench signal is a count
        the host already keeps for its own badge, so asking for the toolset costs nothing extra.

        Runs once the published surface is known: the groups are named by the registry, never by a
        list kept here, so a signal can only mount a group that really exists this turn. Every turn
        gets the same treatment — a link pasted into the second message deserves the same head start
        as one pasted into the first.

        The two signals differ in lifetime on purpose. A message signal is remembered for the
        session (`requested_groups`), like a Skill's declared groups: the user's words stay in the
        conversation, so a later turn may still be about them. The workbench signal is remembered
        for this turn only — the focus itself is burn-after-read (`TurnState.workbench`), and a
        session that once revised a note must not keep paying for that toolset on every ordinary
        turn afterwards.

        Both go through `_mount_groups`, i.e. through `_withheld`: a signal is derived from *text*,
        and in a job that text includes note titles. That is how a plan prompt carrying
        `笔记/批注写法整理.md` once mounted the annotations group - a body-reading tool and a vault
        write, in a run whose policy allowed neither by name.
        """
        message_groups = self._mount_groups(self.disclosure.groups_for(self._current_user))[0]
        # The workbench focus is burn-after-read, and so is the group it mounts: deliberately *not*
        # added to `requested_groups`, which outlives the turn. A session that revised a note once
        # must not keep paying for that toolset on every ordinary turn afterwards; the next revise
        # turn re-mounts it from the same two signals.
        self._mount_groups(pending_groups_of(state.workbench))
        self.requested_groups = list(dict.fromkeys([*self.requested_groups, *message_groups]))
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

    async def _drain_steer(self, state: TurnState, conversation: list[dict]) -> AsyncIterator[dict]:
        """Empty the steer queue into the conversation, oldest first.

        Each interjection becomes a `role: "user"` message in both the turn's conversation buffer
        and the session's history, gets its own `ark.steer` event on the wire, and is recorded in
        the trace. The next model request is built from the same buffer, so nothing is re-asked or
        re-interpreted: the model simply reads the user's words.
        """
        while state.steer_queue:
            message = state.steer_queue.pop(0)
            entry = {"role": "user", "content": message}
            conversation.append(entry)
            self.messages.append(entry)
            if state.trace is not None:
                state.trace.steer(message)
            yield {"type": "ark.steer", "data": {"message": message, "turn_id": state.turn_id}}

    async def _run_queue(self, state: TurnState, session) -> AsyncIterator[dict]:
        """Run the queued tool calls; stop (paused) at the first one needing confirmation.

        A step whose calls are all trusted, confirmation-free reads that are safe to run together
        is dispatched as one concurrent batch; every other step runs its calls one at a time, in
        order. Both paths settle their calls - events, receipts and records - in the original
        `tool_calls` index order, so a client and the model see the same order either way.
        """
        if self._parallel_batch(state) is not None:
            async for event in self._run_parallel(state, session):
                yield event
            return
        while state.queue:
            async for event in self._run_one(state, session):
                yield event
                if state.paused or state.halted:
                    return

    def _parallel_batch(self, state: TurnState) -> list[tuple[dict, dict]] | None:
        """The step's calls, when the whole batch may run at once; None means strictly serial.

        Concurrency is a property of the whole batch, never of one call inside it: a batch that
        contains any write, any call that would need a confirmation card, any tool the trusted
        registry did not declare `read`, or one of this process's own meta tools keeps every call
        in it strictly ordered. A resumed call (`state.decided`) is serial for the same reason:
        the user's decision is about that one call, and the write it approves must land first.

        A call this run's `tool_allow` refuses also makes the batch serial, so the refusal happens
        where every other refusal happens (`_run_one`) instead of the batch dispatching it: this
        path calls `_execute_tool` directly and would otherwise run a withheld tool the model was
        never offered.
        """
        if state.decided is not None or len(state.queue) < 2:
            return None
        batch: list[tuple[dict, dict]] = []
        for tool_call in state.queue:
            tool_name = tool_call["function"]["name"]
            if not self.disclosure.available(tool_name):
                return None
            if not self._allowed(tool_name, state.contracts.get(tool_name)):
                return None
            if tool_name in LOCAL_TOOLS:  # a Skill load, a group activation or a plan update answers *this* step
                return None
            if needs_confirmation(tool_name, list(self.config.auto_approve), state.contracts.get(tool_name)):
                return None
            if side_effect_of(tool_name, state.contracts.get(tool_name)) != contract.READ:
                return None
            batch.append((tool_call, _parsed_arguments(tool_call["function"]["arguments"])))
        return batch

    async def _run_parallel(self, state: TurnState, session) -> AsyncIterator[dict]:
        """Dispatch one all-read batch together, then settle it in the order it was asked for."""
        batch = self._parallel_batch(state) or []
        state.queue = []
        for tool_call, arguments in batch:
            yield {
                "type": "ark.tool_call",
                "data": {"tool": tool_call["function"]["name"], "arguments": arguments, "call_id": tool_call["id"]},
            }
        # A repeated read that may reuse an earlier receipt is decided before anything runs: the
        # batch cannot see its own results, and the ones it can see are fixed at dispatch time.
        reusable = [
            self.guard.reusable(
                tool_call["function"]["name"],
                arguments,
                step=state.step,
                side_effect=contract.READ,
                folded=state.folded,
            )
            for tool_call, arguments in batch
        ]
        running = [
            self._timed_tool(state, session, tool_call["function"]["name"], arguments)
            for (tool_call, arguments), attempt in zip(batch, reusable)
            if attempt is None
        ]
        settled = iter(await asyncio.gather(*running) if running else [])
        for (tool_call, arguments), attempt in zip(batch, reusable):
            if attempt is not None:
                outcome, duration_ms = ToolOutcome(reuse_message(attempt), NOT_RUN), 0
            else:
                outcome, duration_ms = next(settled)
            event = self._settle(state, tool_call, arguments, outcome, duration_ms)
            yield event
            reference = self._reference_event(state, tool_call["function"]["name"], arguments, outcome)
            if reference is not None:
                yield reference
            if outcome.state == INDETERMINATE:
                # A read changes nothing, so the batch goes on; the doubt stays on record.
                state.indeterminate.append(tool_call["function"]["name"])

    async def _timed_tool(
        self, state: TurnState, session, tool_name: str, arguments: dict
    ) -> tuple[ToolOutcome, int]:
        """Run one tool call and time it, so a concurrent batch can record the same numbers."""
        started = perf_counter()
        outcome = await self._execute_tool(state, session, tool_name, arguments)
        return outcome, int((perf_counter() - started) * 1000)

    async def _run_one(self, state: TurnState, session) -> AsyncIterator[dict]:
        """Run (or resume) the head of the queue as one call, then settle it.

        A call whose group is not mounted is refused before the user is asked to approve it: the
        call can never run, so a confirmation card would ask for a decision that changes nothing -
        and for an outside write, would spend the user's attention on a function that is not even
        loaded. The same refusal happens before a repeated read is answered from the earlier
        receipt, because a tool the model cannot call must not look like it ran.
        """
        tool_call = state.queue[0]
        tool_name = tool_call["function"]["name"]
        arguments = _parsed_arguments(tool_call["function"]["arguments"])

        decision, state.decided = state.decided, None
        decision_reason, state.decision_reason = state.decision_reason, None
        refused = None
        if decision is None:
            yield {"type": "ark.tool_call", "data": {"tool": tool_name, "arguments": arguments, "call_id": tool_call["id"]}}

            if not self.disclosure.available(tool_name):
                refused = ToolOutcome(self.disclosure.missing_message(tool_name), FAILED)
            elif not self._allowed(tool_name, state.contracts.get(tool_name)):
                # The run's policy refused this tool's schema, so a call to it is not a call the
                # model was invited to make: answer with a plain "not available in this run"
                # rather than running something the tool table never offered.
                refused = ToolOutcome(self._refused_message(tool_name), FAILED)
            elif needs_confirmation(
                tool_name, list(self.config.auto_approve), state.contracts.get(tool_name)
            ):
                pending = PendingAction(tool_name, arguments, tool_call["id"], state)
                self.pending_actions[pending.action_id] = pending
                self.watch_expiry(pending)
                state.paused = True
                yield {
                    "type": "ark.pending_action",
                    "data": {
                        "turn_id": state.turn_id,
                        "action_id": pending.action_id,
                        "tool": tool_name,
                        "arguments": arguments,
                        # The card leads with this sentence; the raw arguments stay folded.
                        "summary": describe_action(tool_name, arguments),
                    },
                }
                return

        state.queue.pop(0)
        started = perf_counter()
        if refused is not None:
            outcome = refused
        elif decision == "reject":
            outcome = ToolOutcome(reject_receipt(decision_reason), NOT_RUN)
        else:
            side_effect = side_effect_of(tool_name, state.contracts.get(tool_name))
            reuse = self.guard.reusable(
                tool_name, arguments, step=state.step, side_effect=side_effect, folded=state.folded
            )
            outcome = (
                ToolOutcome(reuse_message(reuse), NOT_RUN)
                if reuse is not None
                else await self._execute_tool(state, session, tool_name, arguments)
            )
        if decision == "approve" and decision_reason:
            # The note rides on the receipt, never on the arguments: the tool ran exactly as it
            # was approved, and the note is context for the steps that follow.
            outcome.text = f"{outcome.text}{approval_note(decision_reason)}"
        # A call that also produced a panel event (`ark_plan` rewrites the working plan) announces
        # it before its receipt, so the panel shows the new state together with the result.
        if outcome.event is not None:
            yield outcome.event
        yield self._settle(state, tool_call, arguments, outcome, int((perf_counter() - started) * 1000))
        reference = self._reference_event(state, tool_name, arguments, outcome)
        if reference is not None:
            yield reference
        if outcome.state == INDETERMINATE:
            # Nobody knows whether this call took effect, so the call itself is never resent.
            # An outside write ends the turn: the user has to verify the target system before
            # anything else happens. A vault write lets the model go on with what the
            # operation observed, which is why it was asked to read the real file first. A
            # read changes nothing, so only the tool's own text records the doubt.
            state.indeterminate.append(tool_name)
            state.queue.clear()
            if side_effect_of(tool_name, state.contracts.get(tool_name)) == contract.EXTERNAL_WRITE:
                state.stop_reason = "tool_indeterminate"
                state.halted = True
                # The one canonical ark.error shape: the tool is already named by the
                # ark.tool_call frame that preceded it, and the trace keeps the call.
                yield {
                    "type": "ark.error",
                    "data": {
                        "turn_id": state.turn_id,
                        "code": "tool_indeterminate",
                        "category": "tool",
                        "message": outcome.text,
                    },
                }

    def _settle(
        self, state: TurnState, tool_call: dict, arguments: dict, outcome: ToolOutcome, duration_ms: int
    ) -> dict:
        """Record one finished call everywhere it belongs, and return its `ark.tool_result` event.

        The receipt the model reads is the receipt the buffer keeps, plus - after enough empty
        retrievals in a row - the guidance to shorten or re-tag the query. The emptiness is judged
        on the tool's own answer, before that guidance is attached.
        """
        tool_name = tool_call["function"]["name"]
        side_effect = side_effect_of(tool_name, state.contracts.get(tool_name))
        self.guard.record(
            tool_name,
            arguments,
            call_id=tool_call["id"],
            step=state.step,
            succeeded=outcome.success,
            text=outcome.text,
            side_effect=side_effect,
        )
        hint = self.guard.empty_hint()
        result_text = f"{outcome.text}\n\n{hint}" if hint else outcome.text
        self._note_thread_rev(tool_name, arguments, result_text, outcome.success)
        self._note_written(state, tool_name, arguments, outcome.success)
        self.guard.note_write(side_effect in (contract.VAULT_WRITE, contract.EXTERNAL_WRITE) and outcome.success)
        self.run_log.record_tool_call(state.turn_id, tool_name, arguments, outcome.success)
        record = {"tool": tool_name, "ok": outcome.success}
        target = session_store.tool_target(arguments)
        if target:
            # One short identifier for the session file's operation micro-summary; never a body.
            record["target"] = target
        state.tools.append(record)
        # Where this receipt came from: the projection needs the age, the arguments and Core's
        # `_meta` to decide between a stub, a navigation header and the raw body. It is kept on
        # the agent, not on the turn, because a later turn still has to tell how old it is.
        self.origins.record(
            tool_call["id"],
            turn=self._turn_ordinal,
            step=state.step,
            tool=tool_name,
            arguments=arguments,
            meta=outcome.meta,
        )
        if state.trace is not None:
            state.trace.tool_result(
                state.trace_step,
                call_id=tool_call["id"],
                tool=tool_name,
                arguments=arguments,
                result=result_text,
                success=outcome.success,
                duration_ms=duration_ms,
                state=outcome.state,
            )
        tool_result = {"role": "tool", "tool_call_id": tool_call["id"], "content": result_text}
        state.results.append(tool_result)
        self.messages.append(tool_result)  # Track in history for checkpoint
        return {
            "type": "ark.tool_result",
            "data": {
                "tool": tool_name,
                "call_id": tool_call["id"],
                # `ok` is what the panel colours and counts; `state` is the finer distinction
                # (an unknown result is neither a success nor a proved failure).
                "ok": outcome.success,
                "state": outcome.state,
                "result": result_text,
                "duration_ms": duration_ms,
            },
        }

    def _reference_event(
        self, state: TurnState, tool_name: str, arguments: dict, outcome: ToolOutcome
    ) -> dict | None:
        """The `ark.references` event a settled read-only receipt produces, or None.

        Only a trusted, `read`-declared tool among the reference set contributes, only a
        successful settlement contributes (a failed call named no notes), and only paths this
        turn has not touched before produce an event - the client accumulates the rest. The
        event leaves before the answer body streams, because every settlement happens before
        the next model step.
        """
        if not outcome.success or reference_tool_of(tool_name) not in REFERENCE_TOOLS:
            return None
        if side_effect_of(tool_name, state.contracts.get(tool_name)) != contract.READ:
            return None
        found = extract_references(tool_name, arguments, outcome.text)
        fresh = [ref for ref in found if ref["path"] not in state.reference_paths]
        if not fresh:
            return None
        state.reference_paths.update(ref["path"] for ref in fresh)
        state.references.extend(fresh)
        return {"type": "ark.references", "data": {"references": fresh}}

    async def _execute_tool(
        self, state: TurnState, session, tool_name: str, arguments: dict
    ) -> ToolOutcome:
        """Run one tool call under `agent.tool_timeout_seconds`; returns its text and outcome.

        A timeout (or a drop of the connection it was riding) does not mean the tool failed: the
        request was sent, so the effect may or may not have happened. Which of the two it is
        decides what may follow, so the outcome travels with the text instead of becoming a
        generic error string.
        """
        # Handle local tools: the meta tools this process publishes itself. They settle
        # synchronously and touch no data, so they need neither a timeout nor an unknown outcome.
        if tool_name == "ark_load_skill":
            return self._run_load_skill(arguments)
        if tool_name == "ark_enable_toolset":
            return self._run_enable_toolset(arguments)
        if tool_name == "ark_plan":
            return self._run_plan(arguments)
        # The annotation toolset: also this process's own, but *not* meta tools — they read and
        # write the vault, so their side effect decides what a timeout would mean. `resolve` runs
        # through Core's `commit_paths`, which is what puts it in the turn's operation; a read has
        # nothing to time out over, and is answered here rather than over MCP (ADR 0005).
        if tool_name in annotations_tools.NAMES:
            return await self._run_annotations_tool(state, tool_name, arguments)

        side_effect = side_effect_of(tool_name, state.contracts.get(tool_name))
        try:
            async with asyncio.timeout(tool_timeout_seconds(self.config)):
                return await self._call_tool(state, session, tool_name, arguments)
        except TimeoutError:
            pass  # the call was made; only its result is missing
        if side_effect == contract.EXTERNAL_WRITE:
            return ToolOutcome(_external_write_unknown(tool_name), INDETERMINATE)
        if side_effect == contract.VAULT_WRITE:
            written = history.operation_writes_of(self.vault, state.op_id)
            return ToolOutcome(_vault_write_unknown(tool_name, arguments, written), INDETERMINATE)
        return ToolOutcome(
            f"工具 {tool_name} 调用超时（结果未知）：这是只读工具，不会改变任何数据，"
            f"需要时可以用同样的参数重新调用。",
            INDETERMINATE,
        )

    async def _call_tool(self, state: TurnState, session, tool_name: str, arguments: dict) -> ToolOutcome:
        """Send one tool call and classify what came back."""
        mcp_tool_name = tool_name.replace("mcp__ark-core__", "")
        external_server = None
        if not tool_name.startswith("mcp__ark-core__"):
            # mcp__<server>__<tool> from an external server held for the life of the service
            _, _, rest = tool_name.partition("mcp__")
            server_name, _, ext_tool = rest.partition("__")
            if self.external_mcp.client_for(server_name) is not None:
                external_server, mcp_tool_name = server_name, ext_tool
        try:
            if external_server is not None:
                # Through the manager, so a broken connection is restored once and the call is
                # never replayed: an external tool's effect is outside the vault and unknown.
                result = await self.external_mcp.call(external_server, mcp_tool_name, arguments)
            else:
                # ark-core writes of one turn share an operation, committed as one snapshot;
                # the session rides along so plugin model calls count into this session's budget
                result = await session.call_tool(
                    mcp_tool_name, arguments, meta={"ark/operation": state.op_id, "ark/session": self.session_id}
                )
            return ToolOutcome(
                self._format_tool_result(result),
                FAILED if _is_error(result) else OK,
                # Core's `read` puts its line navigation in `_meta`; the projection renders it.
                getattr(result, "meta", None),
            )
        except Exception as e:
            return ToolOutcome(f"Error: {str(e)}", FAILED)


    def _allowed(self, tool_name: str, contract_meta: dict | None) -> bool:
        """Whether this run may be offered, and may call, `tool_name` (`tool_allow`).

        The same one predicate answers both halves of the question, because a job's tool table
        and a job's execution must not be able to disagree: what the model cannot see it also
        cannot call, and a name it was never offered is refused at dispatch. The ordinary agent
        has no policy, so nothing about it changes.
        """
        return self.tool_allow is None or self.tool_allow(tool_name, contract_meta)

    def _format_tools_for_litellm(self, mcp_tools: list[Tool], external_tools: list[Tool] = None) -> list[dict]:
        """Convert the tools this step may offer to OpenAI function-calling format.

        When the published surface is over the disclosure threshold, only the mounted groups are
        sent: `core` plus whatever has been activated. The local meta tools always travel, since
        they are the model's only way to load a Skill body, ask for another group, or maintain the
        working plan.

        `self.tool_allow` narrows that further, at the exit (`_filtered_by_policy`): this function
        is the one place the per-step schema list is assembled, so a filtered tool is absent from
        the array the model reads — not described away in the prompt. The registry's own `_meta`
        is what the predicate answers about, never a name pattern, so a tool that declared nothing
        (an external server's) is filtered by the same conservative rule that would otherwise have
        made it a confirmation card nobody is there to answer.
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

        # The turn's working-plan draft: always offered, never folded away, cleared when the
        # turn ends. The whole checklist travels on every call - the schema says so, so the
        # model sends the full updated list rather than a delta.
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "ark_plan",
                    "description": (
                        "Maintain this turn's task checklist in the system area (never folded "
                        "away). Use it when a task spans more than a handful of steps: send the "
                        "whole updated list in order, mark each step's status, and attach an "
                        "anchor (note path, line range) where evidence was already read. Send an "
                        "empty steps list to clear the plan."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "steps": {
                                "type": "array",
                                "maxItems": MAX_STEPS,
                                "description": (
                                    "The whole checklist, in order. An empty list clears the plan."
                                ),
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "title": {
                                            "type": "string",
                                            "description": "One step in one short sentence",
                                        },
                                        "status": {
                                            "type": "string",
                                            "enum": list(STATUS_VALUES),
                                            "description": "Where this step stands right now",
                                        },
                                        "anchor": {
                                            "type": "string",
                                            "description": (
                                                "Where the evidence lives, e.g. 笔记/A.md 第 12-30 行"
                                            ),
                                        },
                                    },
                                    "required": ["title", "status"],
                                },
                            },
                        },
                        "required": ["steps"],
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

        # This process's own annotation tools. They are published like any registry's tool and
        # filtered by the same `visible` set, so an ordinary turn (their group is on-demand and
        # nothing activated it) spends zero schemas on them; a revision turn carries both.
        for local in _local_refs(annotations_tools.published()):
            name = local.name
            if visible is not None and name not in visible:
                continue
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": local.description,
                        "parameters": local.input_schema,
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

        return self._filtered_by_policy(tools)

    def _filtered_by_policy(self, tools: list[dict]) -> list[dict]:
        """Drop the schemas this run's `tool_allow` refuses, at the exit of the assembly above.

        Applied here rather than inside the assembly because the local meta tools are
        hand-written entries that never pass through a `visible` set: this is the one point every
        offered schema — Core's, this process's, an external server's, and the meta tools' —
        actually goes through. The predicate is asked with the same trusted `_meta` the registry
        published, so nothing is decided by a tool's name.
        """
        if self.tool_allow is None:
            return tools
        return [
            entry
            for entry in tools
            if self._allowed(entry["function"]["name"], self._contract_meta(entry["function"]["name"]))
        ]

    def _refused_message(self, tool_name: str) -> str:
        """What the model is told when it calls a tool this run's policy withheld.

        No group hint here: the tool is not hidden because its group is not mounted - asking
        `ark_enable_toolset` for the group would mount nothing new and the call would fail the
        same way. The answer says the one true thing: this run cannot use it.
        """
        return (
            f"{tool_name} 在本次运行中不可用（本次运行的工具表里没有它）。"
            f"不要改用其他名字重试；用当前已提供的工具继续，或如实说明这一步做不到。"
        )

    def _format_tool_result(self, result) -> str:
        """Format one MCP result as the text the buffer holds, cut through the structure-aware envelope.

        A hard character slice used to break JSON and silently drop a note's closing conclusion, so
        an over-cap receipt is trimmed by shape instead: JSON loses whole trailing items and says
        how many, plain text keeps its head and its closing tail with the omitted middle counted.
        """
        if hasattr(result, "content"):
            parts = []
            for item in result.content:
                if hasattr(item, "text"):
                    parts.append(item.text)
            text = "\n".join(parts)
        else:
            text = str(result)

        capped, _ = envelope(text, self.policy.max_tool_result_chars)
        return capped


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
