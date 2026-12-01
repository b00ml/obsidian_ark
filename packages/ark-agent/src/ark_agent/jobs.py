"""Background jobs: one plugin's long Agent run, off the request, as one undoable snapshot.

A plugin submits a job through `ctx.jobs` and gets an id back before any model call happens.
The run then lives on the service's own `asyncio` task: it drives the ordinary flat loop with
its **own** `Agent` and its **own** session, so nothing about the foreground conversation -
least of all "a dropped SSE stream ends the turn" - reaches it. This is ADR 0007.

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

Ticket 03 extends this module - the 2-job concurrency cap, submission order, restart
`interrupted`, rerun, budget-exhaustion wording, write-conflict reporting and exactly-once
callbacks. The seams it needs are marked.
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

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
#: `interrupted` is ticket 03's restart state; it is deliberately not produced here.
STATES = (QUEUED, RUNNING, SUCCEEDED, FAILED)
TERMINAL = (SUCCEEDED, FAILED)

#: Exactly the fields a record carries, in the order they are written and returned.
FIELDS = (
    "id",
    "plugin",
    "kind",
    "input",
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
    return data if isinstance(data, dict) else None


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


def job_tool_policy(exclude_tools: tuple[str, ...] = ()) -> Callable[[str, dict | None], bool]:
    """What a job's model may be offered and run: no `external_write` tool, minus the exclusions.

    `side_effect_of` is the one classification the whole agent uses, so a tool an external
    `mcp.json` server published (never trusted, therefore `external_write`) and a plugin's
    declared `external_write` tool both fall out by the same rule - no list of names here.

    An exclusion may be written either the way the model calls the tool
    (`mcp__ark-core__delete`) or by its bare name (`delete`). The bare form is what a plugin
    writes, and it must work without the plugin knowing the host's prefix.
    """
    excluded = tuple(str(name) for name in exclude_tools)

    def allow(tool_name: str, contract_meta: dict | None) -> bool:
        if tool_name in excluded or tool_name.rsplit("__", 1)[-1] in excluded:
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
    on_finish: Callable[[dict], Any] | None


class JobEngine:
    """The service's background job engine: one per `ark serve`, owned by the runtime.

    Submission is synchronous and returns a job id before anything runs; the run itself is an
    `asyncio.Task` this object holds until it settles. Nothing here awaits a run, so a plugin
    handler (an HTTP request) never waits for the work it just queued.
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
        self._tasks: dict[str, asyncio.Task] = {}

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
        on_finish: Callable[[dict], Any] | None = None,
    ) -> str:
        """Queue one job and return its id immediately; the run happens on its own task.

        `input` is stored verbatim on the record and its `prompt` is the instruction the job's
        model reads. `exclude_tools` and `on_finish` are the submitter's own knobs: the first
        narrows the job's tool table, the second is told how the job ended (ticket 03 owns the
        durable, exactly-once dispatch; here it is called once, in this process).
        """
        plugin = _required_text(plugin_name, "plugin")
        what = _required_text(kind, "kind")
        prompt = _prompt_of(input)
        if on_finish is not None and not callable(on_finish):
            raise ValueError("on_finish must be callable")
        excluded = tuple(str(name) for name in exclude_tools)
        job_id = str(uuid.uuid4())
        record = {
            "id": job_id,
            "plugin": plugin,
            "kind": what,
            "input": input,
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
        job = _Job(
            record=record,
            prompt=prompt,
            summary=_summary_of(prompt),
            exclude_tools=excluded,
            on_finish=on_finish,
        )
        # A fresh context, not the submitter's: `create_task` copies the caller's context, and
        # the caller is a plugin request whose operation is finished by the time this runs. The
        # job opens its own operation, so it must not inherit one.
        self._tasks[job_id] = asyncio.create_task(
            self._run(job), context=contextvars.Context(), name=f"ark-job-{job_id}"
        )
        return job_id

    async def drain(self) -> None:
        """Stop the engine with the service: cancel in-flight runs and let their snapshots settle.

        Ticket 03 turns a cancelled run into `interrupted` on the next start; this only makes
        sure no run outlives the tools it holds.
        """
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # -- running -----------------------------------------------------------------------------

    async def _run(self, job: _Job) -> None:
        """Drive one job to a terminal state, as one operation that commits what it wrote."""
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
                    # The service is stopping. Ticket 03 records this as `interrupted`; until
                    # then the record stays `running`, which is the truth a later start reads.
                    self._tasks.pop(record["id"], None)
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
            tool_allow=job_tool_policy(job.exclude_tools),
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
        outcome["text"] = "".join(text)

    async def _finish(self, job: _Job, outcome: dict) -> None:
        """Record the terminal state, then ask the submitter what it made of the result.

        The terminal record is written *before* the callback runs, so a reader never sees a
        finished job with no outcome. A callback that answers with a JSON object fills the
        record's structured `result` slot (ticket 04's gardener report); one that raises leaves
        the slot empty and does not turn a finished job into a failed one.
        """
        record = job.record
        self._tasks.pop(record["id"], None)
        record.update(
            status=FAILED if outcome["error"] else SUCCEEDED,
            ended_at=_now(),
            result_text=outcome["text"],
            commit=outcome["commit"],
            usage=outcome["usage"],
            error=outcome["error"],
        )
        write_record(self.vault, record)
        if job.on_finish is None:
            return
        try:
            structured = job.on_finish(dict(record))
            if inspect.isawaitable(structured):
                structured = await structured
        except Exception as error:
            log.warning("job %s finish callback failed: %s", record["id"], error)
            return
        if structured is None:
            return
        if not isinstance(structured, dict):
            log.warning("job %s finish callback returned %s, not a JSON object", record["id"], type(structured).__name__)
            return
        record["result"] = structured
        write_record(self.vault, record)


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
        on_finish: Callable[[dict], Any] | None = None,
    ) -> str:
        """Queue one job for this plugin and return its id; returns before the run starts."""
        return self._engine.submit(
            self._plugin, kind, input, exclude_tools=exclude_tools, on_finish=on_finish
        )

    def get(self, job_id: str) -> dict:
        """One of this plugin's job records; `ValueError` for anybody else's id."""
        record = self._engine.get(str(job_id))
        if record is None or record.get("plugin") != self._plugin:
            raise ValueError(f"unknown job: {job_id}")
        return record

    def list(self) -> list[dict]:
        """This plugin's jobs, newest first."""
        return [record for record in self._engine.list() if record.get("plugin") == self._plugin]
