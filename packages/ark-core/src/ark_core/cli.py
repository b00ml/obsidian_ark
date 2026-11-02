"""The `ark` command line."""

import argparse
import sys
from pathlib import Path

from ark_core.config import ConfigError, load_config
from ark_core.init import init_vault
from ark_core.lock import InstanceLockedError
from ark_core.server import serve


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve", help="run the Core in the foreground")
    serve_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    sub.add_parser("init", help="prepare the current directory as a vault")
    args = parser.parse_args(argv)
    if args.command == "init":
        init_vault(Path.cwd())
        return
    try:
        serve(load_config(args.config))
    except (ConfigError, InstanceLockedError) as e:
        sys.exit(f"ark: {e}")
