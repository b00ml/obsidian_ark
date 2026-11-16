"""The `ark` command line."""

import argparse
import sys
from pathlib import Path

from ark_core.config import ConfigError, load_config
from ark_core.init import init_vault
from ark_core.lock import InstanceLockedError
from ark_core.server import serve
from ark_core.trace_view import find_trace, list_lines, load_trace, prune, render_trace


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
    args = parser.parse_args(argv)
    if args.command == "init":
        init_vault(Path.cwd())
        return
    if args.command == "trace":
        _trace(args)
        return
    try:
        serve(load_config(args.config))
    except (ConfigError, InstanceLockedError) as e:
        sys.exit(f"ark: {e}")
