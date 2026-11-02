"""The `ark-bili` command: an MCP stdio server started by the host."""

import argparse
import os
import sys
from pathlib import Path

from ark_bili.config import ConfigError, load_settings
from ark_bili.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark-bili")
    parser.add_argument(
        "--env-file",
        type=Path,
        help="read BILI_SESSDATA, BILI_JCT and BILI_BUVID3 from this file instead of the process environment",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.env_file, os.environ)
    except ConfigError as e:
        sys.exit(f"ark-bili: {e}")
    create_server(settings).run("stdio")
