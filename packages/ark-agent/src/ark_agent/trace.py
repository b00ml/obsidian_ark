"""Full trajectory traces for agent turns.

The run log (.ark/agent-runs.jsonl) records *that* something happened. A trace
records *what* happened, so a turn can be replayed, attributed and turned into
a regression case.

One file per turn: .ark/traces/<YYYY-MM-DD>/<turn_id>.json

Shape (trace_version 1)::

    {
      "trace_version": 1,
      "turn_id": "...", "session_id": "...", "mode": "full",
      "started_at": "...", "ended_at": "...", "duration_ms": 0,
      "model": {"name": "openai/deepseek-flash", "max_steps": 24},
      "prompt": {"messages": [...]},          # what the turn was asked
      "steps": [                              # one entry per model call
        {"round": 1, "duration_ms": 0,
         "usage": {"prompt": 0, "completion": 0},
         "text": "...", "reasoning": "...",
         "tool_calls": [{"call_id": "...", "tool": "...", "arguments": {},
                         "success": true, "result": "...", "result_chars": 0,
                         "truncated": false, "duration_ms": 0}]}
      ],
      "confirmations": [{"tool": "...", "decision": "approve", "reason": "why, when given"}],
      "steers": [{"message": "a user interjection that joined mid-turn", "at": "..."}],
      "failovers": [{"failed_model": "openai/a", "category": "rate_limit", "detail": "...",
                     "next_model": "openai/b", "at": "..."}],
      "compaction": {"status": "compacted", "replaced_messages": 0, "summary_chars": 0, "at": "..."},
      "outcome": {"commit": "...", "changed_paths": [...], "git_head": "...", "stop_reason": "completed"},
      "totals": {"input_tokens": 0, "output_tokens": 0, "model_calls": 0, "tool_calls": 0},
      "stop_reason": "completed",
      "error": null
    }

`stop_reason` says why the turn ended: `completed`, `cancelled` (the reader went away),
`error`, `tool_indeterminate` (a tool call may or may not have taken effect, so nothing
after it ran), `max_steps_graceful` (the step limit was reached and one tool-less summary was
generated from the evidence) or `budget_exhausted` (the step limit was reached and the budget
could not pay for that summary, so the user got the stage the turn did reach). A tool call's own
`state` is `ok`, `failed`, `not_run` or `indeterminate`.

Modes:
  off      - no trace written
  summary  - arguments and a NUL-free preview of each tool result (default)
  full     - complete tool results, capped per field (MAX_FIELD_CHARS)

Credentials are redacted the same way the run log does it, and file paths
outside the vault are never copied in.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from .run_log import redact

TRACE_VERSION = 1
MODES = ("off", "summary", "full")
DEFAULT_MODE = "summary"
DEFAULT_KEEP_LAST = 500
PREVIEW_CHARS = 400
MAX_FIELD_CHARS = 20000


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TraceRecorder:
    """Collects the trajectory of one turn and writes it to .ark/traces."""

    def __init__(
        self,
        vault: Path,
        turn_id: str,
        session_id: str,
        mode: str = DEFAULT_MODE,
        max_field_chars: int = MAX_FIELD_CHARS,
        keep_last: int = DEFAULT_KEEP_LAST,
    ):
        self.vault = Path(vault)
        self.turn_id = turn_id
        self.mode = mode if mode in MODES else DEFAULT_MODE
        self.max_field_chars = max_field_chars
        self.keep_last = keep_last if keep_last and keep_last > 0 else DEFAULT_KEEP_LAST
        self.started_at = utc_now()
        self._started = perf_counter()
        self._ended_at: str | None = None
        self._doc = {
            "trace_version": TRACE_VERSION,
            "turn_id": turn_id,
            "session_id": session_id,
            "mode": self.mode,
            "started_at": self.started_at,
            "ended_at": None,
            "duration_ms": None,
            "model": {},
            "prompt": {"messages": []},
            "steps": [],
            "confirmations": [],
            "steers": [],
            "failovers": [],
            "outcome": None,
            "compaction": None,
            "totals": {
                "input_tokens": 0,
                "output_tokens": 0,
                "model_calls": 0,
                "tool_calls": 0,
            },
            "stop_reason": None,
            "error": None,
        }

    # ------------------------------------------------------------------ paths

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    def path(self) -> Path:
        day = self.started_at[:10]
        return self.vault / ".ark" / "traces" / day / f"{self.turn_id}.json"

    # ----------------------------------------------------------------- fields

    def _cap(self, text: str) -> tuple[str, bool]:
        """Trim one text field according to the mode and the per-field cap."""
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False, default=str)
        if self.mode == "summary":
            if len(text) <= PREVIEW_CHARS:
                return text, False
            return text[:PREVIEW_CHARS], True
        if len(text) > self.max_field_chars:
            return text[: self.max_field_chars], True
        return text, False

    def _clean(self, value):
        """Redact and cap any free-form value."""
        value = redact(value)
        if isinstance(value, str):
            cleaned, _ = self._cap(value)
            return cleaned
        if isinstance(value, list):
            return [self._clean(item) for item in value]
        if isinstance(value, dict):
            return {key: self._clean(item) for key, item in value.items()}
        return value

    # ----------------------------------------------------------------- events

    def begin(
        self,
        *,
        messages: list[dict],
        model_name: str,
        max_steps: int,
        requested_tier: str | None = None,
        fallback: bool | None = None,
    ) -> None:
        """Record the turn's input.

        The model block names what actually served, not only what is configured:
        `requested_tier` is what the client asked for and `fallback` whether the
        requested tier had no model and chat stepped in (ticket 01's tier routing).
        """
        model = {"name": model_name, "max_steps": max_steps}
        if requested_tier is not None:
            model["requested_tier"] = requested_tier
        if fallback is not None:
            model["fallback"] = fallback
        self._doc["model"] = model
        self._doc["prompt"] = {"messages": self._clean(messages)}
        self.flush()

    def model_call(
        self,
        *,
        round: int,
        duration_ms: int,
        prompt_tokens: int,
        completion_tokens: int,
        text: str = "",
        reasoning: str = "",
        tool_calls: list[dict] | None = None,
        view: list[dict] | None = None,
        projection: dict | None = None,
        model: str | None = None,
    ) -> dict:
        """Append one model call and return its step record for tool results.

        `view` is the projection this request actually carried (design §6.1 — the trace's job is
        to show what the model saw, not what the buffer held). `projection` is the account of what
        changed on the way: folded stubs, navigation headers, per-message sizes. `model` names
        the candidate that actually served the step, which pre-first-delta failover may have
        moved off the route the turn began on (spec §6).
        """
        step = {
            "round": round,
            "started_at": utc_now(),
            "duration_ms": duration_ms,
            "usage": {"prompt": prompt_tokens, "completion": completion_tokens},
            "text": self._clean(text or ""),
            "reasoning": self._clean(reasoning or ""),
            "tool_calls": [
                {
                    "call_id": call.get("id", ""),
                    "tool": call.get("name", ""),
                    "arguments": self._clean(call.get("arguments", {})),
                    "success": None,
                    "state": None,
                    "result": None,
                    "result_chars": None,
                    "truncated": None,
                    "duration_ms": None,
                }
                for call in (tool_calls or [])
            ],
        }
        if model:
            step["model"] = model
        if view is not None:
            step["view"] = self._clean(view)
        if projection is not None:
            step["projection"] = self._clean(
                {
                    "system_chars": projection.get("system_chars", 0),
                    "workbench": projection.get("workbench", False),
                    "messages": projection.get("messages", []),
                    "folded": projection.get("folded", []),
                    "navigated": projection.get("navigated", []),
                }
            )
        self._doc["steps"].append(step)
        self._doc["totals"]["model_calls"] += 1
        self._doc["totals"]["input_tokens"] += prompt_tokens
        self._doc["totals"]["output_tokens"] += completion_tokens
        return step

    def tool_result(
        self,
        step: dict | None,
        *,
        call_id: str,
        tool: str,
        arguments: dict | None = None,
        result: str = "",
        success: bool = True,
        duration_ms: int = 0,
        state: str | None = None,
    ) -> None:
        """Attach the result of one tool call to its step record.

        `state` is how the call ended (`ok`, `failed`, `not_run`, `indeterminate`); it defaults
        from `success` for callers that only know the boolean.
        """
        record = None
        if step is not None:
            for candidate in step.get("tool_calls", []):
                if candidate.get("call_id") == call_id:
                    record = candidate
                    break
        if record is None:
            # A call whose step is unknown still gets recorded rather than lost.
            record = {
                "call_id": call_id,
                "tool": tool,
                "arguments": self._clean(arguments or {}),
            }
            self._doc["steps"].append({"round": None, "tool_calls": [record]})
        if arguments is not None and record.get("arguments") in (None, {}):
            record["arguments"] = self._clean(arguments)
        body, truncated = self._cap(result if isinstance(result, str) else str(result))
        record["success"] = bool(success)
        record["state"] = state or ("ok" if success else "failed")
        record["result"] = self._clean(body) if body else ""
        record["result_chars"] = len(result) if isinstance(result, str) else None
        record["truncated"] = truncated
        record["duration_ms"] = duration_ms
        self._doc["totals"]["tool_calls"] += 1
        self.flush()

    def confirmation(self, *, tool: str, decision: str, reason: str | None = None) -> None:
        entry = {"tool": tool, "decision": decision, "at": utc_now()}
        if reason is not None:
            entry["reason"] = reason
        self._doc["confirmations"].append(entry)
        self.flush()

    def steer(self, message: str) -> None:
        """Record one user interjection that joined the conversation mid-turn."""
        self._doc["steers"].append({"message": self._clean(message), "at": utc_now()})
        self.flush()

    def failover(self, record: dict) -> None:
        """Record one pre-first-delta failover switch: the failed candidate, its category, the successor.

        The record comes from `ark_agent.failover` and is already redacted; it is cleaned
        again here so the trace stays redacted even if a future caller passes raw text.
        """
        self._doc["failovers"].append(self._clean(record))
        self.flush()

    def compaction(
        self,
        status: str,
        *,
        reason: str | None = None,
        model: str | None = None,
        replaced_messages: int = 0,
        summary_chars: int = 0,
    ) -> None:
        """One watermark-compaction outcome: `compacted`, `skipped`, `rejected_validation` or `failed`.

        A `skipped` or failed attempt names why it did not run; a success names the model that
        compressed and how much of the buffer it replaced. The original messages are evidence
        either way — the record never carries the summary in place of them.
        """
        entry: dict = {"status": status, "replaced_messages": replaced_messages, "summary_chars": summary_chars}
        if reason is not None:
            entry["reason"] = self._clean(reason)
        if model is not None:
            entry["model"] = model
        entry["at"] = utc_now()
        self._doc["compaction"] = entry
        self.flush()

    def outcome(self, data: dict) -> None:
        """Record the environment as the turn leaves it (git commit, files)."""
        self._doc["outcome"] = self._clean(data)
        self.flush()

    def end(self, *, error: str | None = None, stop_reason: str | None = None) -> Path | None:
        """Finish the turn, persist the trace, and rotate the directory to its retention limit."""
        if not self.enabled:
            return None
        self._ended_at = utc_now()
        self._doc["ended_at"] = self._ended_at
        self._doc["duration_ms"] = int((perf_counter() - self._started) * 1000)
        self._doc["stop_reason"] = stop_reason or "completed"
        self._doc["error"] = self._clean(error) if error else None
        path = self.flush()
        self._rotate()
        return path

    def _rotate(self) -> int:
        """Keep only the newest `keep_last` traces (`core.trace_keep_last`), newest kept.

        Rotation runs after the trace is written, on the whole `.ark/traces` tree rather than one
        day's directory, so a long `full` run cannot fill the disk. A promoted case is a copy under
        `evals/cases/`, not a reference to a trace, so pruning never invalidates one.
        """
        from ark_core.trace_view import prune

        try:
            return prune(self.vault, self.keep_last)
        except OSError:
            return 0  # cleanup is best-effort: it must never fail the turn that just answered

    def flush(self) -> Path | None:
        """Write the document to disk (atomic replace)."""
        if not self.enabled:
            return None
        target = self.path()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(self._doc, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp.replace(target)
        except OSError:
            # Tracing must never break a turn.
            return None
        return target
