"""The `ark` command line."""

import argparse
import sys
from pathlib import Path

from ark_core.config import load_config
from ark_core.lock import InstanceLockedError
from ark_core.server import serve


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve", help="run the Core in the foreground")
    serve_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    args = parser.parse_args(argv)
    try:
        serve(load_config(args.config))
    except InstanceLockedError as e:
        sys.exit(f"ark: {e}")
