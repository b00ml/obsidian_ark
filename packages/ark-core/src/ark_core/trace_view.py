"""Reading and rendering the traces written by the agent.

A trace is one file per turn: `.ark/traces/<YYYY-MM-DD>/<turn_id>.json`. The agent writes it
(see `ark_agent.trace`); this module lists, renders and prunes them, so `ark trace show` works
from the vault without depending on the agent.
"""

import json
from datetime import datetime
from pathlib import Path

TRACE_GLOB = "*.json"


def trace_root(vault: Path) -> Path:
    return Path(vault) / ".ark" / "traces"


def iter_trace_paths(vault: Path) -> list[Path]:
    """Every trace file, newest first."""
    root = trace_root(vault)
    if not root.is_dir():
        return []
    paths = [p for p in root.rglob(TRACE_GLOB) if p.is_file()]
    return sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)


def load_trace(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def find_trace(vault: Path, turn_id: str) -> Path | None:
    """Resolve a turn id, accepting a unique prefix (ids are uuids)."""
    matches = [p for p in iter_trace_paths(vault) if p.stem == turn_id]
    if matches:
        return matches[0]
    prefixed = [p for p in iter_trace_paths(vault) if p.stem.startswith(turn_id)]
    return prefixed[0] if len(prefixed) == 1 else None


def _first_user_message(doc: dict) -> str:
    for message in reversed(doc.get("prompt", {}).get("messages", [])):
        if message.get("role") == "user":
            return str(message.get("content", ""))
    return ""


def summarize(doc: dict) -> dict:
    """The fields a `trace list` line needs."""
    totals = doc.get("totals", {})
    outcome = doc.get("outcome") or {}
    started = doc.get("started_at") or ""
    return {
        "turn_id": doc.get("turn_id", ""),
        "started_at": started,
        "duration_ms": doc.get("duration_ms") or 0,
        "model": (doc.get("model") or {}).get("name", ""),
        "prompt": _first_user_message(doc).strip().split("\n")[0][:60],
        "steps": totals.get("model_calls", 0),
        "tools": totals.get("tool_calls", 0),
        "input_tokens": totals.get("input_tokens", 0),
        "output_tokens": totals.get("output_tokens", 0),
        "commit": outcome.get("commit"),
        "files": outcome.get("files", 0),
        "stop_reason": doc.get("stop_reason") or "completed",
        "error": doc.get("error"),
        "mode": doc.get("mode", ""),
    }


def list_lines(vault: Path, limit: int = 20) -> list[str]:
    """One line per turn, newest first."""
    lines = []
    for path in iter_traces(vault, limit):
        row = summarize(load_trace(path))
        started = row["started_at"][:19].replace("T", " ")
        mark = "!" if row["error"] else " "
        commit = row["commit"][:8] if row["commit"] else "-"
        # A turn that stopped early is worth seeing before opening it.
        stopped = "" if row["stop_reason"] == "completed" else f"  stop={row['stop_reason']}"
        lines.append(
            f"{mark}{row['turn_id'][:8]}  {started}  {row['duration_ms'] / 1000:5.1f}s  "
            f"steps={row['steps']:<2} tools={row['tools']:<2} "
            f"tok={row['input_tokens']}/{row['output_tokens']}  commit={commit}{stopped}  {row['prompt']}"
        )
    return lines


def iter_traces(vault: Path, limit: int | None = None) -> list[Path]:
    paths = iter_trace_paths(vault)
    return paths[:limit] if limit else paths


def _clip(text: str, width: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def render_trace(doc: dict) -> str:
    """A readable timeline of one turn: what was asked, each round, each tool, the outcome."""
    row = summarize(doc)
    out: list[str] = []
    out.append(f"turn {row['turn_id']}")
    out.append(
        f"  model={row['model'] or '-'}  mode={row['mode'] or '-'}  "
        f"started={row['started_at']}  duration={row['duration_ms'] / 1000:.1f}s"
    )
    out.append(f"  tokens in/out = {row['input_tokens']}/{row['output_tokens']}")
    if row["stop_reason"] != "completed":
        out.append(f"  stop: {row['stop_reason']}")
    if row["error"]:
        out.append(f"  error: {row['error']}")
    out.append("")
    asked = _first_user_message(doc)
    if asked:
        out.append("  user:")
        for line in asked.strip().splitlines():
            out.append(f"    {line}")

    for step in doc.get("steps", []):
        usage = step.get("usage") or {}
        round_no = step.get("round")
        header = f"  ── round {round_no if round_no is not None else '?'}"
        if step.get("duration_ms") is not None:
            header += f"  {step['duration_ms'] / 1000:.1f}s"
        if usage:
            header += f"  in={usage.get('prompt', 0)} out={usage.get('completion', 0)}"
        out.append(header)

        thought = (step.get("reasoning") or "").strip()
        if thought:
            for line in thought.splitlines()[:6]:
                out.append(f"     ~ {_clip(line, 110)}")

        for call in step.get("tool_calls") or []:
            # `state` is the honest marker: a call whose effect is unknown is neither ok nor a
            # plain failure, and a call that never ran must not read as an error it did not have.
            state = call.get("state")
            if state == "indeterminate":
                ok = "unknown"
            elif state == "not_run":
                ok = "not-run"
            else:
                ok = "ok " if call.get("success") else "ERR"
            took = call.get("duration_ms")
            took_text = f"{took}ms" if isinstance(took, int) else "?"
            size = call.get("result_chars")
            size_text = f"{size}B" if isinstance(size, int) else ""
            args = json.dumps(call.get("arguments") or {}, ensure_ascii=False)
            out.append(f"     {ok} {call.get('tool', '?')}({_clip(args, 90)})  {took_text}  {size_text}")
            preview = (call.get("result") or "").strip()
            if preview:
                out.append(f"        → {_clip(preview, 120)}")
                if call.get("truncated"):
                    out.append("        → (truncated in this trace)")

        text = (step.get("text") or "").strip()
        if text:
            out.append("     assistant:")
            for line in text.splitlines()[:12]:
                out.append(f"        {line}")

    for note in doc.get("confirmations") or []:
        out.append(f"  confirmation: {note.get('tool', '?')} → {note.get('decision', '?')}")

    outcome = doc.get("outcome") or {}
    if outcome:
        commit = outcome.get("commit") or "-"
        out.append(f"  outcome: commit={commit} files={outcome.get('files', 0)}")
    return "\n".join(out)


def prune(vault: Path, keep: int) -> int:
    """Delete the oldest traces, keeping `keep` of them. Returns how many were removed."""
    paths = iter_trace_paths(vault)
    removed = 0
    for path in paths[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    root = trace_root(vault)
    if root.is_dir():
        for day in root.iterdir():
            if day.is_dir() and not any(day.iterdir()):
                day.rmdir()
    return removed


def export_trace(path: Path, target: Path) -> Path:
    """Copy one trace to `target` verbatim."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(Path(path).read_text(encoding="utf-8"), encoding="utf-8")
    return target


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")
