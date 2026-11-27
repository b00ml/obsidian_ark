"""The `ark` command line."""

import argparse
import sys
from pathlib import Path

from ark_core.config import ConfigError, load_config
from ark_core.init import init_vault
from ark_core.lock import InstanceLockedError
from ark_core.server import serve
from ark_core.session_store import delete as delete_session
from ark_core.session_store import list_sessions, load
from ark_core.session_store import prune as prune_sessions
from ark_core.trace_view import find_trace, list_lines, load_trace, prune, render_trace


def _sessions(args) -> None:
    """`ark sessions list | show | rm | prune` against the vault's .ark/sessions."""
    if args.session_command == "list":
        rows = list_sessions(args.vault, args.limit)
        if not rows:
            print("no sessions yet")
            return
        for row in rows:
            print(f"{row['session_id'][:8]}  {row['updated_at'][:16]}  {row['turns']:>2} 轮  "
                  f"{row['tokens']:>7} tok  {row['title'] or '（未命名）'}")
        return
    if args.session_command == "show":
        record = load(args.vault, args.session_id)
        if record is None:
            sys.exit(f"ark sessions: no session {args.session_id!r} in {args.vault}")
        for turn in record.get("turns") or []:
            print(f"── {turn.get('at', '')}  {turn.get('turn_id', '')[:8]}")
            print(f"用户：{turn.get('user', '')}")
            answer = turn.get("assistant") or "（没有回答）"
            print(f"回答：{answer}")
        return
    if args.session_command == "rm":
        if not delete_session(args.vault, args.session_id):
            sys.exit(f"ark sessions: no session {args.session_id!r} in {args.vault}")
        print(f"removed session {args.session_id}")
        return
    removed = prune_sessions(args.vault, args.keep)
    print(f"pruned {removed} session(s), kept {args.keep}")


def _trace(args) -> None:
    """`ark trace list | show | prune` against the vault's .ark/traces."""
    if args.trace_command == "list":
        lines = list_lines(args.vault, args.limit)
        print("\n".join(lines) if lines else "no traces yet")
        return
    if args.trace_command == "show":
        path = find_trace(args.vault, args.turn_id)
        if path is None:
            sys.exit(f"ark trace: no trace for turn {args.turn_id!r} in {args.vault}")
        print(render_trace(load_trace(path)))
        return
    removed = prune(args.vault, args.keep)
    print(f"pruned {removed} trace(s), kept {args.keep}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve", help="run the Core in the foreground")
    serve_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    plugins_parser = sub.add_parser("plugins", help="list discovered trusted Ark plugins")
    plugins_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    sub.add_parser("init", help="prepare the current directory as a vault")
    trace_parser = sub.add_parser("trace", help="inspect the traces an agent turn left behind")
    trace_sub = trace_parser.add_subparsers(dest="trace_command", required=True)
    list_parser = trace_sub.add_parser("list", help="recent turns, newest first")
    list_parser.add_argument("--vault", type=Path, default=Path("."))
    list_parser.add_argument("--limit", type=int, default=20)
    show_parser = trace_sub.add_parser("show", help="one turn's timeline")
    show_parser.add_argument("turn_id", help="turn id, or a unique prefix")
    show_parser.add_argument("--vault", type=Path, default=Path("."))
    prune_parser = trace_sub.add_parser("prune", help="delete all but the newest traces")
    prune_parser.add_argument("--keep", type=int, default=200)
    prune_parser.add_argument("--vault", type=Path, default=Path("."))
    sessions_parser = sub.add_parser("sessions", help="inspect the conversations saved in this vault")
    sessions_sub = sessions_parser.add_subparsers(dest="session_command", required=True)
    sessions_list = sessions_sub.add_parser("list", help="recent sessions, newest first")
    sessions_list.add_argument("--vault", type=Path, default=Path("."))
    sessions_list.add_argument("--limit", type=int, default=20)
    sessions_show = sessions_sub.add_parser("show", help="what was said in one session")
    sessions_show.add_argument("session_id")
    sessions_show.add_argument("--vault", type=Path, default=Path("."))
    sessions_rm = sessions_sub.add_parser("rm", help="delete a session file, keeping its traces")
    sessions_rm.add_argument("session_id")
    sessions_rm.add_argument("--vault", type=Path, default=Path("."))
    sessions_prune = sessions_sub.add_parser("prune", help="delete all but the newest sessions")
    sessions_prune.add_argument("--keep", type=int, default=200)
    sessions_prune.add_argument("--vault", type=Path, default=Path("."))
    inspect_parser = sub.add_parser(
        "inspect", help="probe a running service the way a host does: tools, one call, the SSE stream")
    inspect_sub = inspect_parser.add_subparsers(dest="inspect_command", required=True)
    inspect_tools = inspect_sub.add_parser("tools", help="published tools with their trusted contract")
    inspect_tools.add_argument("--vault", type=Path, default=Path("."))
    inspect_call = inspect_sub.add_parser("call", help="call one tool; prints the result and _meta")
    inspect_call.add_argument("tool", help="tool name as the service publishes it, e.g. read")
    inspect_call.add_argument("arguments", nargs="*", help="key=value pairs; values read as JSON")
    inspect_call.add_argument("--vault", type=Path, default=Path("."))
    inspect_stream = inspect_sub.add_parser("stream", help="one turn's SSE skeleton")
    inspect_stream.add_argument("prompt", help="what to say to the agent")
    inspect_stream.add_argument("--session", default=None, help="reuse a session id")
    inspect_stream.add_argument("--vault", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    if args.command == "init":
        init_vault(Path.cwd())
        return
    if args.command == "inspect":
        from ark_core import inspect_cli

        if args.inspect_command == "tools":
            inspect_cli.show_tools(args.vault)
        elif args.inspect_command == "call":
            inspect_cli.call_tool(args.vault, args.tool, args.arguments)
        else:
            inspect_cli.show_stream(args.vault, args.prompt, args.session)
        return
    if args.command == "trace":
        _trace(args)
        return
    if args.command == "sessions":
        _sessions(args)
        return
    try:
        if args.command == "plugins":
            try:
                from ark_agent.plugins import TRUST_NOTICE, discover
            except ImportError:
                # ark-agent not installed (same combination as serve's /v1/*): say so
                sys.exit("ark plugins: the ark-agent package is not installed: install ark-agent to list plugins")
            config = load_config(args.config)
            print(TRUST_NOTICE)
            for plugin in discover(config):
                state = plugin.state if plugin.error else ("configured (restart required)" if plugin.name in config.plugins_enabled else "disabled")
                print(f"{plugin.name}\t{plugin.version}\t{state}\t{plugin.error or ''}")
            return
        serve(load_config(args.config))
    except (ConfigError, InstanceLockedError) as e:
        sys.exit(f"ark: {e}")
