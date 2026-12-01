"""Background jobs: one plugin's long Agent run, off the request, as one undoable snapshot.

A plugin submits a job through `ctx.jobs` and gets an id back before any model call happens.
The run then lives on the service's own worker tasks: it drives the ordinary flat loop with its
**own** `Agent` and its **own** session, so nothing about the foreground conversation - least of
all "a dropped SSE stream ends the turn" - reaches it. This is ADR 0007.

Four things define a job, and each is a decision rather than a detail:

- **One snapshot.** The whole run happens inside `history.operation_scope(..., host=
  f"plugin:{name}")` and the turn's own operation id is that scope's id, so every note the job
  writes commits as a single `ark(plugin:<name>): ...` commit that one `undo` reverts. The
  settle is also called on the crash path, exactly like `PluginContext._scoped`: a run that is
  cancelled or raises still keeps what it wrote, undoable, instead of leaving the writes in
  `.ark/operations/` for the next start to recover under another name.
- **No external write, minus the submitter's exclusions.** `job_tool_policy` is handed to the
  `Agent`, which applies it where the per-step schema list is built - not in a prompt. An
  unattended run must never reach a confirmation card nobody will answer, and a tool the
  submitter excluded (`delete`, for the gardener) must not exist as far as the model can tell.
- **Its own budget scope.** `session_id = job-<id>`: the job's spend accumulates against the
  shared daily budget, but never against the foreground conversation's session limit.
- **A record on disk.** `<vault>/.ark/jobs/<id>.json`, atomically replaced, is the single
  source of truth: `/v1/jobs` reads the files, so the HTTP view and the engine can never
  disagree. `.ark/` is Git-ignored and invisible to the note index (ADR 0006's boundary).

Three more things are decided here because the alternative is a promise nobody can keep:

- **Two at a time, in submission order.** `submit` writes the record and puts it on an
  `asyncio.Queue`; exactly `MAX_RUNNING` worker tasks take from that queue. The cap is a
  constant, not a setting (ADR 0007), and the queue is what makes the order the submitter's
  rather than the event loop's.
- **A job cannot survive the process.** A record still `queued` or `running` when a service
  starts belongs to a process that no longer exists: it becomes `interrupted`, which is the
  fifth state and a terminal one. Its partial writes are not this module's problem - Core's
  `recover_incomplete_operations` commits them as an "Incomplete turn" snapshot, and it must
  run *first* (it does: `create_server` runs it while `_assemble` is still building this
  engine), so a killed job leaves a clean worktree, never a dirty one.
- **The finish callback is durable.** `on_finish` is called exactly once per terminal job,
  across restarts, because the claim to deliver it is a file created with an exclusive open
  (`<id>.delivered` beside the record) *before* the handler runs. A plugin re-registers its
  handler at startup (`ctx.jobs.on_finish`) and `start()` replays whatever a dead process
  owed; the handler's returned object lands in the record's `result` slot either way.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver.exceptions import ToolError

from ark_agent.confirmation import side_effect_of
from ark_core import contract, history

log = logging.getLogger("ark_agent.jobs")

#: How many model calls one job may make. The foreground default is 20
#: (`ark_agent.agent.DEFAULT_MAX_STEPS`); a job is a bulk task, so it gets the spec's 60.
JOB_MAX_STEPS = 60

#: The model tier a job asks for. `resolve_tier` falls back to the conversation model when the
#: vault has no `[model] deep`, and records the substitution in the trace.
JOB_TIER = "deep"

#: Directory under the Git-ignored `.ark/` runtime tree (ADR 0006 / ADR 0007).
JOBS_DIR = ".ark/jobs"

#: How many jobs may be `running` at one time. A constant, per ADR 0007: the cap exists so two
#: long runs cannot starve the foreground's model budget at once, not so a user can tune it.
MAX_RUNNING = 2

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
#: What a job left unfinished by a dead process becomes on the next start. Terminal: the run is
#: gone for good, and the record says so rather than pretending it is still on its way.
INTERRUPTED = "interrupted"
STATES = (QUEUED, RUNNING, SUCCEEDED, FAILED, INTERRUPTED)
TERMINAL = (SUCCEEDED, FAILED, INTERRUPTED)
#: The terminal states a rerun accepts: the run never produced its answer.
RERUNNABLE = (FAILED, INTERRUPTED)

#: The job record's `error` when the daily budget refused the next model call. Written in the
#: user's language on purpose - it is what the panel shows, next to the tracker's own English
#: measurement of how far over the limit the day is.
BUDGET_EXHAUSTED = "预算用尽，作业以失败结束：当天的模型预算已用完，明天再跑或调高 [budget.agent] daily_tokens"

#: Suffix of the delivered-callback claim next to a record: `<id>.delivered`. Created with an
#: exclusive open, so the claim is atomic and a restart mid-delivery cannot fire twice.
DELIVERED_SUFFIX = ".delivered"

#: Exactly the fields a record carries, in the order they are written and returned.
FIELDS = (
    "id",
    "plugin",
    "kind",
    "input",
    #: The submitter's tool exclusions. Persisted because `rerun` rebuilds the job from the
    #: record alone: without this, a rerun would run the same input with a *wider* tool table,
    #: and the gardener's `delete` exclusion would quietly vanish on the second run.
    "exclude_tools",
    #: The submitter's tool allow-list, or null. The same durable reason as `exclude_tools`, and
    #: then one more: a plan's metadata-only guarantee is this list, so a rerun that lost it would
    #: be a second, unattended run of the same job with every body-reading tool attached.
    "allow_tools",
    "status",
    "created_at",
    "started_at",
    "ended_at",
    "result_text",
    "result",
    "error",
    "commit",
    "usage",
    "session_id",
)

#: A job id becomes a file name, so it is validated before it ever is one (path-guard rule).
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def jobs_root(vault: Path) -> Path:
    """Where job records live: `<vault>/.ark/jobs`."""
    return vault.joinpath(*JOBS_DIR.split("/"))


def record_path(vault: Path, job_id: str) -> Path:
    """The record file of one job; an id that is not a plain token is refused, not resolved."""
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise ValueError(f"invalid job id: {job_id!r}")
    return jobs_root(vault) / f"{job_id}.json"


def write_record(vault: Path, record: dict) -> Path:
    """Atomically replace one job record with exactly `FIELDS`, and nothing else.

    Same-directory temp file plus `os.replace`, with the content fsynced first: a reader
    (`/v1/jobs`) either sees the previous record or the whole new one, never a half-written
    state machine. `plugins._ScheduleProgress.save` is the same recipe for a scheduler cursor.
    """
    path = record_path(vault, str(record["id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(
                {field: record.get(field) for field in FIELDS},
                stream,
                ensure_ascii=False,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def read_record(vault: Path, job_id: str) -> dict | None:
    """One record, or None when the id is not one of ours or the file is unreadable."""
    try:
        path = record_path(vault, job_id)
    except ValueError:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    # A record written before `exclude_tools` existed has no such key. Fill the empty default
    # here, at the one place every reader and writer goes through: `recover()` rewrites the
    # records it reads, and writing `null` back would both misstate the record and fail the
    # `list[str]` contract field on the next `/v1/jobs`.
    data.setdefault("exclude_tools", [])
    # `allow_tools` is null for an ordinary job by design, so only a *missing* key needs a
    # default - and its default is null too: a record from before this field existed ran with no
    # allow-list, and pretending it had one would be a lie about what that run was offered.
    data.setdefault("allow_tools", None)
    return data


def read_records(vault: Path) -> list[dict]:
    """Every record in the vault, newest first; a damaged file is skipped, not fatal."""
    root = jobs_root(vault)
    if not root.is_dir():
        return []
    records = [record for record in (read_record(vault, path.stem) for path in root.glob("*.json")) if record]
    return sorted(
        records,
        key=lambda record: (str(record.get("created_at") or ""), str(record.get("id") or "")),
        reverse=True,
    )


def job_tool_policy(
    exclude_tools: tuple[str, ...] = (), allow_tools: tuple[str, ...] | None = None
) -> Callable[[str, dict | None], bool]:
    """What a job's model may be offered and run: no `external_write` tool, narrowed by the submitter.

    `side_effect_of` is the one classification the whole agent uses, so a tool an external
    `mcp.json` server published (never trusted, therefore `external_write`) and a plugin's
    declared `external_write` tool both fall out by the same rule - no list of names here.

    A name may be written either the way the model calls the tool (`mcp__ark-core__delete`) or by
    its bare name (`delete`). The bare form is what a plugin writes, and it must work without the
    plugin knowing the host's prefix.

    Two shapes of narrowing, and the difference is not stylistic:

    - `exclude_tools` is a **deny-list**: everything published is offered except these names. It
      cannot anticipate a tool nobody listed, and it is the wrong shape for "this run may not
      touch note bodies" - a group that a *keyword* or a Skill mounts mounts as a unit, and the
      deny-list never named its members (`annotations` was the live case: `批注` in a plan
      prompt's note title mounted it, and its `list` tool quotes note text back as 原文).
    - `allow_tools` is an **allow-list**: nothing is offered but these names. A tool added to Core
      later, a group a Skill declares, a keyword that fires - none of them can widen it, because
      the predicate is asked about the name that arrived, not about a list of names to subtract.
      It can only ever *narrow*: the `external_write` rule above still applies unconditionally, so
      naming one in `allow_tools` grants nothing.

    Both may be given; the result is their intersection (and `None` for `allow_tools` means "no
    allow-list", not "allow nothing" - an empty tuple is the one that allows nothing).
    """
    excluded = tuple(str(name) for name in exclude_tools)
    allowed = None if allow_tools is None else tuple(str(name) for name in allow_tools)

    def named(tool_name: str, names: tuple[str, ...]) -> bool:
        return tool_name in names or tool_name.rsplit("__", 1)[-1] in names

    def allow(tool_name: str, contract_meta: dict | None) -> bool:
        if named(tool_name, excluded):
            return False
        if allowed is not None and not named(tool_name, allowed):
            return False
        return side_effect_of(tool_name, contract_meta) != contract.EXTERNAL_WRITE

    return allow


def _required_text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be nonempty text")
    return value.strip()


def _prompt_of(value: Any) -> str:
    """The instruction the job's model reads: `input.prompt`, and nothing is guessed from it."""
    if not isinstance(value, dict):
        raise ValueError("input must be a JSON object carrying a `prompt` string")
    prompt = value.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("input.prompt must be nonempty text: it is the instruction the job's model reads")
    try:
        json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        raise ValueError("input must be JSON-serialisable") from None
    return prompt


def _summary_of(prompt: str) -> str:
    """The commit subject, derived exactly as `Agent.run_turn` derives a turn's summary."""
    return (prompt.strip().split("\n")[0][:72]) or "background job"


def _settle_operation(vault: Path, op_id: str, summary: str) -> str | None:
    """Commit whatever the operation recorded; None when the run already committed it.

    The normal path finishes the operation inside `Agent._close`; this is the crash path, and
    the reason it exists is the same one `PluginContext._scoped` documents: a run cut short
    must still keep its writes undoable rather than leaving them uncommitted on disk.
    """
    try:
        finished = history.finish_operation(vault, op_id, summary)
    except ToolError:
        return None
    return finished["commit"] or None


def _delta_text(data: dict) -> str:
    """One streamed chunk's answer text, or "" when the chunk carries none."""
    choices = data.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    return content if isinstance(content, str) else ""


@dataclass
class _Job:
    """One submitted run: the record it owns, what it was asked to do, and how to tell the caller."""

    record: dict
    prompt: str
    summary: str
    exclude_tools: tuple[str, ...]
    #: The submitter's allow-list, or None for "every published tool the policy permits".
    allow_tools: tuple[str, ...] | None
    on_finish: Callable[[dict], Any] | None


class JobEngine:
    """The service's background job engine: one per `ark serve`, owned by the runtime.

    Submission is synchronous and returns a job id before anything runs. The run happens on one
    of `MAX_RUNNING` worker tasks this object owns: `submit` writes the record and hands the id
    to a FIFO queue, a free worker takes it from there. Nothing here awaits a run, so a plugin
    handler (an HTTP request) never waits for the work it just queued, and the third job of a
    batch stays `queued` on disk - truthfully - until a slot frees.
    """

    def __init__(
        self,
        config,
        *,
        core_server,
        usage_tracker=None,
        run_log=None,
        external_mcp=None,
    ):
        self.config = config
        self.vault = config.vault
        self.core_server = core_server
        self.usage_tracker = usage_tracker
        self.run_log = run_log
        self.external_mcp = external_mcp
        # Created inside the serving loop (first `submit` or `start`), never in `_assemble`'s
        # thread: an `asyncio.Queue` binds to the loop that first awaits it.
        self._queue: asyncio.Queue[str] | None = None
        self._workers: list[asyncio.Task] = []
        # Submitted runs that have not started yet, keyed by job id. A restart loses this map -
        # which is the point: what a dead process queued is `interrupted`, not resumed.
        self._pending: dict[str, _Job] = {}
        # Each plugin's durable finish handler, registered from `ctx.jobs.on_finish`.
        self._handlers: dict[str, Callable[[dict], Any]] = {}

    # -- the plugin-facing and HTTP-facing reads ---------------------------------------------

    def get(self, job_id: str) -> dict | None:
        """One record as it is on disk - the same bytes `/v1/jobs/<id>` answers with."""
        return read_record(self.vault, job_id)

    def list(self) -> list[dict]:
        """Every record in this vault, newest first."""
        return read_records(self.vault)

    # -- submission --------------------------------------------------------------------------

    def submit(
        self,
        plugin_name: str,
        kind: str,
        input: Any,
        *,
        exclude_tools: tuple[str, ...] = (),
        allow_tools: tuple[str, ...] | None = None,
        on_finish: Callable[[dict], Any] | None = None,
    ) -> str:
        """Queue one job and return its id immediately; a worker picks it up in submit order.

        `input` is stored verbatim on the record and its `prompt` is the instruction the job's
        model reads. `exclude_tools` / `allow_tools` and `on_finish` are the submitter's own knobs:
        the first two narrow the job's tool table (a deny-list and an allow-list respectively, see
        `job_tool_policy`), the third is told how the job ended.

        `submit` never starts the run itself. A job that began inside this call would be in
        the request's context (and the request's operation), and the cap would be whatever the
        caller happened to do; putting the id on the engine's queue is what makes "at most two
        running, the rest in submission order" a property of the engine rather than of luck.
        There is deliberately no `on_finish` guarantee in this call alone: the callback is
        durable, delivered by whichever process reaches the terminal record first.
        """
        plugin = _required_text(plugin_name, "plugin")
        what = _required_text(kind, "kind")
        prompt = _prompt_of(input)
        if on_finish is not None and not callable(on_finish):
            raise ValueError("on_finish must be callable")
        excluded = tuple(str(name) for name in exclude_tools)
        allowed = None if allow_tools is None else tuple(str(name) for name in allow_tools)
        job_id = str(uuid.uuid4())
        record = {
            "id": job_id,
            "plugin": plugin,
            "kind": what,
            "input": input,
            "exclude_tools": list(excluded),
            # `None` (the ordinary job: every published tool minus the exclusions) has to survive
            # the round trip through the record, because `rerun` rebuilds the job from it alone.
            # JSON has null; the contract field is `list[str] | None` for exactly that reason.
            "allow_tools": None if allowed is None else list(allowed),
            "status": QUEUED,
            "created_at": _now(),
            "started_at": None,
            "ended_at": None,
            "result_text": "",
            "result": None,
            "error": None,
            "commit": None,
            "usage": {"input": 0, "output": 0},
            "session_id": f"job-{job_id}",
        }
        write_record(self.vault, record)
        # The record is on disk before the queue knows about it, so a worker can never read a
        # job whose `queued` state a reader has not been able to see.
        self._pending[job_id] = _Job(
            record=record,
            prompt=prompt,
            summary=_summary_of(prompt),
            exclude_tools=excluded,
            allow_tools=allowed,
            on_finish=on_finish,
        )
        self._ensure_workers()
        self._queue.put_nowait(job_id)
        return job_id

    def on_finish(self, plugin_name: str, callback: Callable[[dict], Any]) -> None:
        """Register the plugin's durable finish handler, replacing any previous one.

        This is what makes `on_finish` survive a restart: the callback itself cannot cross a
        process boundary, so the plugin registers it again at every start
        (`await ctx.startup(...)` is the natural place, right after `setup`), and `start()`
        replays the terminal jobs a dead process still owed it.
        """
        plugin = _required_text(plugin_name, "plugin")
        if not callable(callback):
            raise ValueError("on_finish handler must be callable")
        self._handlers[plugin] = callback

    def _ensure_workers(self) -> None:
        """Start the `MAX_RUNNING` workers on first use, inside the running loop.

        Each worker gets a fresh context, not the caller's: `submit` is called from a plugin
        HTTP request whose `plugin:<name>` operation is finished by the time a worker runs, and
        a worker that inherited that context would report the request's operation as its own.
        """
        if self._queue is None:
            self._queue = asyncio.Queue()
        while len(self._workers) < MAX_RUNNING:
            index = len(self._workers)
            self._workers.append(
                asyncio.create_task(
                    self._work(index),
                    context=contextvars.Context(),
                    name=f"ark-jobs-worker-{index}",
                )
            )

    async def _work(self, index: int) -> None:
        """One worker: take the next queued id and drive it, forever."""
        assert self._queue is not None
        while True:
            job_id = await self._queue.get()
            job = self._pending.pop(job_id, None)
            try:
                if job is None:
                    # Queued by this process, but no longer ours to run: a restart, or a
                    # discard. The record already says `interrupted`; there is nothing to do.
                    continue
                await self._run(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # a worker must never die and take the queue's tail with it
                log.exception("job worker %s failed on %s", index, job_id)

    def recover(self) -> list[str]:
        """Turn every leftover `queued`/`running` record into `interrupted`; return their ids.

        A record in either state when a service starts belongs to a process that is gone: this
        engine has queued nothing yet, and no run of this service is driving it. Saying so once,
        before any new submission is accepted, is what keeps `/v1/jobs` honest instead of
        showing a `running` job that will never end.

        This is called from `_assemble`, i.e. *after* Core's `create_server` ran
        `recover_incomplete_operations`. That order is load-bearing: the killed run's partial
        writes must already be an "Incomplete turn" commit when the record turns `interrupted`,
        so a reader of the record and a reader of the snapshot agree, and the worktree the job
        left behind is clean.
        """
        marked = []
        for record in read_records(self.vault):
            status = record.get("status")
            if status not in (QUEUED, RUNNING):
                continue
            record.update(
                status=INTERRUPTED,
                ended_at=_now(),
                error=f"服务重启，作业被中断（原状态 {status}）",
            )
            write_record(self.vault, record)
            marked.append(str(record["id"]))
        return marked

    async def start(self) -> None:
        """Bring the engine up after the plugins are loaded: replay the callbacks still owed.

        Deliberately separate from `recover()`: recovery is a fact about disk and belongs in
        `_assemble`, while a replay needs a plugin's finish handler, and a plugin registers that
        in its `setup`. By the time the service reaches here, every plugin that wants terminal
        jobs has registered (`ctx.jobs.on_finish`), so an interrupted job from the previous
        process is delivered in this one - which is the whole point of the durable claim.
        """
        self._ensure_workers()
        await self._replay_unfinished()

    async def _replay_unfinished(self) -> None:
        """Deliver the finish callbacks a previous process owed but never fired.

        Only terminal records with a registered handler and no delivery claim are replayed: a
        record whose callback already ran is not re-run, and a record whose plugin is not loaded
        has nobody to tell (it stays unclaimed for the start that does load it).
        """
        for record in read_records(self.vault):
            if record.get("status") not in TERMINAL:
                continue
            handler = self._handlers.get(str(record.get("plugin") or ""))
            if handler is None:
                continue
            await self._deliver(record, handler)

    def rerun(self, job_id: str) -> str:
        """Submit a fresh job with the same `input`, and leave the original record untouched.

        A rerun is a new run, not a continuation (ADR 0007): new id, new session, new operation,
        so the failed run's own history and snapshot stay a fact about that run. Only a terminal
        job whose work never landed can be rerun - `succeeded` already did its job, `queued` and
        `running` are still somebody's, and re-running them would run the same work twice.
        """
        record = self.get(_required_text(job_id, "job id"))
        if record is None:
            raise ValueError(f"unknown job: {job_id}")
        status = record.get("status")
        if status in RERUNNABLE:
            return self.submit(
                str(record.get("plugin") or ""),
                str(record.get("kind") or ""),
                record.get("input"),
                # The original run's own narrowing, carried over verbatim: a rerun repeats the
                # same job, so it must offer the same tools - otherwise the gardener's excluded
                # `delete` would reappear on the retry, unattended, and a plan's allow-list would
                # widen back to everything published.
                exclude_tools=tuple(str(name) for name in (record.get("exclude_tools") or ())),
                allow_tools=(
                    None
                    if record.get("allow_tools") is None
                    else tuple(str(name) for name in record["allow_tools"])
                ),
            )
        if status == SUCCEEDED:
            raise ValueError(
                f"job {job_id} already succeeded: its writes are one committed snapshot, so "
                "there is nothing to rerun - submit a new job instead"
            )
        raise ValueError(
            f"job {job_id} is still {status}: only a failed or interrupted job can be rerun, "
            "and a running one must finish (or be interrupted) first"
        )

    async def drain(self) -> None:
        """Stop the engine with the service: stop queuing, cancel in-flight runs, settle them.

        Cancelling a run does not write a terminal record here - the process is going away and
        the record it leaves (`running`) is exactly what the next start's `recover()` reads.
        What this does guarantee is that no run outlives the tools it holds, and that each
        cancelled run's snapshot is settled (`_run`'s `finally`) before the plugin host disposes
        the tools it was calling.
        """
        workers, self._workers = self._workers, []
        self._pending.clear()
        for task in workers:
            task.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)

    # -- running -----------------------------------------------------------------------------

    async def _run(self, job: _Job) -> None:
        """Drive one job to a terminal state, as one operation that commits what it wrote.

        A run cancelled at shutdown leaves its `running` record behind on purpose: this process
        is dying, and the truth a later start reads is "it was running", which `recover()` turns
        into `interrupted`.
        """
        record = job.record
        op_id = str(uuid.uuid4())
        outcome: dict[str, Any] = {
            "text": "",
            "commit": None,
            "usage": {"input": 0, "output": 0},
            "error": None,
        }
        record.update(status=RUNNING, started_at=_now())
        write_record(self.vault, record)
        try:
            with history.operation_scope(self.vault, op_id, host=f"plugin:{record['plugin']}"):
                try:
                    await self._drive(job, op_id, outcome)
                except asyncio.CancelledError:
                    raise
                except Exception as error:  # a job must never fail silently into the task log
                    log.warning("job %s raised: %s", record["id"], error)
                    outcome["error"] = f"server: {error}"
                finally:
                    # The normal path already committed inside the turn's `_close`; on the
                    # crash/cancel path this is what keeps the writes undoable.
                    committed = _settle_operation(self.vault, op_id, job.summary)
                    outcome["commit"] = outcome["commit"] or committed
        except asyncio.CancelledError:
            raise
        await self._finish(job, outcome)

    async def _drive(self, job: _Job, op_id: str, outcome: dict) -> None:
        """Consume the turn's generator to exhaustion inside this task, recording what it said.

        There is no consumer to disconnect: the only reader of these events is this loop. The
        `finally` closes the generator anyway, because that is what runs `Agent.run_turn`'s own
        `finally` - and with it the snapshot, the run log and the session file - on every way
        out of the run, including this task being cancelled at shutdown.
        """
        from ark_agent.agent import Agent

        agent = Agent(
            config=self.config,
            session_id=job.record["session_id"],
            vault=self.vault,
            max_steps=JOB_MAX_STEPS,
            usage_tracker=self.usage_tracker,
            run_log=self.run_log,
            external_mcp=self.external_mcp,
            core_server=self.core_server,
            tool_allow=job_tool_policy(job.exclude_tools, job.allow_tools),
        )
        text: list[str] = []
        events = agent.run_turn(
            [{"role": "user", "content": job.prompt}], op_id=op_id, tier=JOB_TIER
        )
        try:
            async for event in events:
                kind = event["type"]
                if kind == "chat.completion.chunk":
                    text.append(_delta_text(event["data"]))
                elif kind == "ark.tool_call":
                    # The text so far answered a step that went on to call a tool; only the
                    # last step's text is the job's answer.
                    text.clear()
                elif kind == "ark.snapshot":
                    data = event["data"]
                    if data.get("commit"):
                        outcome["commit"] = data["commit"]
                    totals = data.get("totals")
                    if totals:
                        outcome["usage"] = {
                            "input": int(totals.get("input") or 0),
                            "output": int(totals.get("output") or 0),
                        }
                elif kind == "ark.error":
                    data = event["data"]
                    outcome["error"] = f"{data.get('code') or 'error'}: {data.get('message') or ''}"
        finally:
            await events.aclose()
            # The snapshot is not the record of the spend: `_drive` emits its final one only when
            # the turn committed something, and the budget-refused and server-error paths return
            # without any. The turn's settled totals are the one counter that exists however the
            # run ended (`Agent.totals`), so this takes them - not as a second count, but as the
            # same one read from where it actually lives. A run that did produce a snapshot shows
            # the same numbers, so this can only ever fill in zeros.
            settled = agent.totals
            outcome["usage"] = {"input": settled["input"], "output": settled["output"]}
        outcome["text"] = "".join(text)

    async def _finish(self, job: _Job, outcome: dict) -> None:
        """Record the terminal state, then deliver the finish callback exactly once.

        The terminal record is written *before* the callback is even looked up, so a reader
        never sees a finished job with no outcome, and a process that dies between the two
        leaves a record the next start's replay can still deliver from.
        """
        record = job.record
        error = _terminal_error(outcome)
        record.update(
            status=FAILED if error else SUCCEEDED,
            ended_at=_now(),
            result_text=outcome["text"],
            commit=outcome["commit"],
            usage=outcome["usage"],
            error=error,
        )
        write_record(self.vault, record)
        handler = job.on_finish or self._handlers.get(str(record["plugin"]))
        if handler is not None:
            await self._deliver(record, handler)

    async def _deliver(self, record: dict, handler: Callable[[dict], Any]) -> None:
        """Run one `on_finish` at most once for this record, across processes.

        The claim is a file created with `open(..., "x")`: the create either wins or raises
        `FileExistsError`, and that is the whole synchronisation - no lock, no lease, no second
        store to keep consistent with the record. It is taken *before* the handler runs, so a
        crash mid-delivery loses that one delivery rather than firing it twice; the ticket's
        requirement is the other direction (never twice), and a lost delivery is what a
        callback that does not return is anyway.

        The handler's returned JSON object lands in the record's `result` slot. A handler that
        raises, or answers with something that is not an object, leaves the slot empty and does
        not turn a finished job into a failed one.
        """
        job_id = str(record["id"])
        if not self._claim_delivery(job_id):
            return
        try:
            structured = handler(dict(record))
            if inspect.isawaitable(structured):
                structured = await structured
        except Exception as error:
            log.warning("job %s finish callback failed: %s", job_id, error)
            return
        if structured is None:
            return
        if not isinstance(structured, dict):
            log.warning(
                "job %s finish callback returned %s, not a JSON object", job_id, type(structured).__name__
            )
            return
        record["result"] = structured
        write_record(self.vault, record)

    def _claim_delivery(self, job_id: str) -> bool:
        """Take this job's one delivery claim; False when somebody already did (or has it)."""
        path = record_path(self.vault, job_id).with_suffix(DELIVERED_SUFFIX)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.open("x", encoding="utf-8").close()
        except FileExistsError:
            return False
        return True


def _terminal_error(outcome: dict) -> str | None:
    """The record's `error` for a finished run, or None when it succeeded.

    `_drive` records an `ark.error` as `<code>: <message>`; a `budget` refusal is the one code
    the user reads as a reason rather than as a fault, so it is replaced with the stated
    "预算用尽" sentence (the tracker's own message stays appended: how far over the limit the
    day is, which is a measurement, not a reason). Every other code passes through verbatim -
    the foreground turn's own wording is untouched, because this only ever runs for a job.
    """
    error = outcome["error"]
    if not error:
        return None
    code, _, message = str(error).partition(": ")
    if code == "budget":
        return f"{BUDGET_EXHAUSTED}（{message}）" if message else BUDGET_EXHAUSTED
    return str(error)


class JobClient:
    """One plugin's view of the engine: its own jobs, and only its own (ADR 0007).

    The plugin name is stamped here, by the host, never passed in by the plugin - so a plugin
    cannot submit or read a job as somebody else. A job id that belongs to another plugin reads
    as "not found", which is the only answer that does not leak whether the id exists.
    """

    def __init__(self, engine: JobEngine, plugin_name: str):
        self._engine = engine
        self._plugin = plugin_name

    def submit(
        self,
        kind: str,
        input: Any,
        *,
        exclude_tools: tuple[str, ...] = (),
        allow_tools: tuple[str, ...] | None = None,
        on_finish: Callable[[dict], Any] | None = None,
    ) -> str:
        """Queue one job for this plugin and return its id; returns before the run starts.

        `allow_tools` is the one to reach for when the guarantee is "only these tools, ever":
        `exclude_tools` subtracts names it knows, while an allow-list is what makes a group a
        keyword or a Skill mounts unable to widen the run. Either may be given; a job with
        neither is an ordinary job.
        """
        return self._engine.submit(
            self._plugin,
            kind,
            input,
            exclude_tools=exclude_tools,
            allow_tools=allow_tools,
            on_finish=on_finish,
        )

    def on_finish(self, callback: Callable[[dict], Any]) -> None:
        """Register this plugin's durable finish handler, called once per terminal job.

        A submit-time `on_finish` only exists in the process that submitted it, so it cannot be
        the mechanism for a job that ends after a restart. This is: register here at every
        start, and the engine replays whatever a dead process owed - and delivers every job
        this one finishes. It also delivers jobs submitted without a callback of their own,
        which is the only way the gardener's interrupted runs are ever reported.
        """
        self._engine.on_finish(self._plugin, callback)

    def rerun(self, job_id: str) -> str:
        """Submit a new job with the same `input` as a failed or interrupted one; return its id.

        `ValueError` for an unknown/other plugin's id, for a `succeeded` job and for a job that
        has not ended yet - each with the reason, because "refused" alone tells the caller
        nothing.
        """
        record = self.get(job_id)
        return self._engine.rerun(str(record["id"]))

    def get(self, job_id: str) -> dict:
        """One of this plugin's job records; `ValueError` for anybody else's id."""
        record = self._engine.get(str(job_id))
        if record is None or record.get("plugin") != self._plugin:
            raise ValueError(f"unknown job: {job_id}")
        return record

    def list(self) -> list[dict]:
        """This plugin's jobs, newest first."""
        return [record for record in self._engine.list() if record.get("plugin") == self._plugin]
